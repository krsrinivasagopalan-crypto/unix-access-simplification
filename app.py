#!/usr/bin/env python3
"""Permission Sets explainer: serves index.html and a small API.

Run:  python app.py            (opens http://localhost:8000)
      python app.py 9000       (custom port)

No third-party packages needed. The scene script and the Permission Set
matching logic live here; index.html fetches them and animates them.
"""
import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))

# ---- Narration script (edit freely; "seconds" controls scene length) --------
SCENES = [
    {"id": "intro", "seconds": 8, "title": "Automating access to thousands of servers",
     "narration": "This is a walkthrough of a system I built that gives people the right access to company servers, automatically."},
    {"id": "basics", "seconds": 11, "title": "First, the basics",
     "narration": "A company runs applications. Each application runs on servers, which are computers in a data center. To use a server, a person needs an account on it."},
    {"id": "story1", "seconds": 15, "title": "Meet Asha and Ravi",
     "narration": "Asha is a developer who needs server access. Ravi is the Unix administrator who sets it up by hand."},
    {"id": "story2", "seconds": 14, "title": "Requests keep piling up",
     "narration": "New access, new servers, retired servers: the requests never stop, and Ravi is buried in manual work."},
    {"id": "story3", "seconds": 14, "title": "Ravi asks the IAM team for help",
     "narration": "Ravi reaches out to the IAM team and asks for a way to automate all of this."},
    {"id": "request", "seconds": 10, "title": "The IAM team's idea: four parts",
     "narration": "Every request boils down to four things: which application, which environment, which operating system, and which commands the person may run."},
    {"id": "concepts", "seconds": 12, "title": "Four terms you will see",
     "narration": "These are the building blocks the solution connects together."},
    {"id": "permset", "seconds": 10, "title": "The Permission Set",
     "narration": "The four parts become one reusable item called a Permission Set. In SailPoint, a person can request it in one click."},
    {"id": "automation", "seconds": 13, "title": "Automation behind the scenes",
     "narration": "A scheduled job finds every server that matches the Permission Set. It creates the LDAP Netgroup and serverPrivileges, and writes the group into each server's access.conf file."},
    {"id": "provision", "seconds": 10, "title": "Giving the user access",
     "narration": "After approval, a custom connector creates the person's LDAP account if needed, then assigns the matching Netgroup and serverPrivileges."},
    {"id": "login", "seconds": 10, "title": "Logging in to a server",
     "narration": "A plugin on the server asks for the LDAP password, then checks the person's Netgroups against access.conf. A match means access is granted."},
    {"id": "commands", "seconds": 10, "title": "Running commands",
     "narration": "When the person runs a command, the sudo plugin checks serverPrivileges in LDAP. Approved commands run. Anything else is denied."},
    {"id": "newserver", "seconds": 12, "title": "Servers change, access follows",
     "narration": "When a new server joins, a job matches it to the right Permission Sets and extends access automatically. When a server retires, access is removed."},
    {"id": "arch", "seconds": 18, "title": "Low-level architecture",
     "narration": "Here is the system end to end. People request access in SailPoint. A connector and scheduled jobs write users, Netgroups, and serverPrivileges into LDAP, and add Netgroups to each server's access.conf. The login and sudo plugins on the server then check LDAP."},
    {"id": "role", "seconds": 10, "title": "Bundle into a Role",
     "narration": "Permission Sets from many applications can be bundled into one Role, so a new joiner requests a single item and gets everything."},
    {"id": "story4", "seconds": 15, "title": "The result",
     "narration": "Later, Asha requests a single role and everything just works, with nothing left for Ravi to do."},
    {"id": "impact", "seconds": 10, "title": "What I delivered",
     "narration": "Access is granted, extended, and revoked automatically, with no manual account setup on individual servers."},
]

# ---- Sample data ------------------------------------------------------------
SERVERS = [
    {"host": "appa-dev-lnx-01", "app": "Application A", "env": "Development", "os": "Linux"},
    {"host": "appa-dev-lnx-02", "app": "Application A", "env": "Development", "os": "Linux"},
    {"host": "appa-dev-lnx-03", "app": "Application A", "env": "Development", "os": "Linux"},
    {"host": "appa-prd-lnx-01", "app": "Application A", "env": "Production", "os": "Linux"},
    {"host": "appb-dev-lnx-01", "app": "Application B", "env": "Development", "os": "Linux"},
    {"host": "appa-dev-aix-01", "app": "Application A", "env": "Development", "os": "AIX"},
    # Newly onboarded server, used by the "new server" scene
    {"host": "appa-dev-lnx-09", "app": "Application A", "env": "Development", "os": "Linux"},
]

PERMISSION_SETS = [
    {"name": "PS-AppA-Dev-Linux", "app": "Application A", "env": "Development", "os": "Linux",
     "commands": ["su - serviceuser1", "/usr/appservers/tomcat9/scripts/testscript1.sh"]},
    {"name": "PS-AppA-Prod-Linux", "app": "Application A", "env": "Production", "os": "Linux",
     "commands": ["/usr/appservers/tomcat9/scripts/status.sh"]},
    {"name": "PS-AppB-Dev-Linux", "app": "Application B", "env": "Development", "os": "Linux",
     "commands": ["/opt/appb/bin/restart.sh"]},
]


def _same(a, b):
    return a.strip().lower() == b.strip().lower()


def netgroup_for(ps):
    return "ng_" + ps["name"].lower().replace("-", "_")


def servers_matching(ps):
    return [s["host"] for s in SERVERS
            if _same(s["app"], ps["app"]) and _same(s["env"], ps["env"]) and _same(s["os"], ps["os"])]


def permission_sets_for(server):
    return [ps for ps in PERMISSION_SETS
            if _same(server["app"], ps["app"]) and _same(server["env"], ps["env"]) and _same(server["os"], ps["os"])]


def match(app, env, os_):
    """What the periodic SailPoint job would create for one Permission Set."""
    ps = next((p for p in PERMISSION_SETS
               if _same(p["app"], app) and _same(p["env"], env) and _same(p["os"], os_)), None)
    if not ps:
        return {"error": "No Permission Set matches those attributes"}
    hosts = [h for h in servers_matching(ps) if h != "appa-dev-lnx-09"]  # 09 is "new"
    ng = netgroup_for(ps)
    return {
        "permissionSet": ps["name"],
        "netgroup": ng,
        "serverPrivileges": {"commands": ps["commands"], "hosts": hosts},
        "accessConf": {h: "+ : @" + ng + " : ALL" for h in hosts},
    }


def onboard(host):
    """What happens when a brand-new server is discovered."""
    srv = next((s for s in SERVERS if s["host"] == host), None)
    if not srv:
        return {"error": "Unknown host"}
    sets = permission_sets_for(srv)
    return {"host": host, "matched": [{"permissionSet": p["name"], "netgroup": netgroup_for(p)} for p in sets]}


# ---- HTTP -------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj), "application/json; charset=utf-8")

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path in ("/", "/index.html"):
            with open(os.path.join(ROOT, "index.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif url.path == "/api/scenes":
            self._json(SCENES)
        elif url.path == "/api/match":
            self._json(match(q.get("app", "Application A"), q.get("env", "Development"), q.get("os", "Linux")))
        elif url.path == "/api/onboard":
            self._json(onboard(q.get("host", "appa-dev-lnx-09")))
        else:
            self._json({"error": "Not found"}, 404)

    def log_message(self, *args):
        pass


def main():
    start = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    server = None
    for port in range(start, start + 50):  # try the next free port if one is busy
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            print(f"Port {port} is busy, trying {port + 1}...")
    if server is None:
        sys.exit("No free port found. Try: python3 app.py 9000")
    url = f"http://localhost:{port}"
    print(f"Serving the explainer at {url}  (Ctrl+C to stop)")
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
