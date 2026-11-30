#!/usr/bin/env python3
"""Put keel-knowledge.json into a project's keel memory (keel's own database; nothing is written into the project folder).

  KEEL2_HOME=<home> KEEL_NAME=<name> python3 apply-keel-knowledge.py <project id>

Same computer as keel (it reads keel's run folder for the port and the internal token). A fact with the same title is
updated, so running it twice is safe. Agents read the facts with keel's MCP tool keel_knowledge."""
import json, os, sys, urllib.request

if len(sys.argv) != 2:
    sys.exit("usage: KEEL2_HOME=<home> KEEL_NAME=<name> python3 apply-keel-knowledge.py <project id>")
pid = sys.argv[1]
home = os.path.join(os.environ["KEEL2_HOME"], os.environ.get("KEEL_NAME", "keel"))
port = next(l.split("=")[1].strip() for l in open(f"{home}/run/ports") if l.startswith("api="))
token = open(f"{home}/data/run/internal-token").read().strip()


def call(method, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/projects/{pid}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"content-type": "application/json", "X-Keel-Token": token})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or "null")


have = {f["title"]: f["id"] for f in call("GET", "/memory").get("facts", [])}
for f in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "keel-knowledge.json"))):
    if f["title"] in have:
        call("PUT", f"/memory/{have[f['title']]}", f)
        print("updated", f["title"])
    else:
        call("POST", "/memory", {**f, "source": "#279"})
        print("added  ", f["title"])
