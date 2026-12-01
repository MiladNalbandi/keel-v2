"""A stand-in for keel's Inbox as keel2 mcp sees it over the api (docs/plans/mcp-fewer-oks.md part A): the api's
approvals rows and the engine's waiting questions in one.

    POST /api/projects/{pid}/plugins/ask    one card per (project, key) while it waits (`reused`); a no of the last 10
                                            minutes or an allow nobody used comes back as `answered`
    GET  /api/plugins/asks/{qid}            {waiting: true} or the answer with its status (read as often as asked)
    POST /api/plugins/asks/{qid}/take       {taken: true} once for an allow
    POST /api/plugins/asks/{qid}/close      the asker ended; the card closes when none is left

`asks[qid]` is None while it waits, else the person's answer ({"decision": "allow" | "deny", "why"}): a test answers a
card by setting it, as the person would in the Inbox.
"""

from __future__ import annotations

import json
import re

import httpx


class FakeInbox:
    def __init__(self):
        self.asks: dict[str, dict | None] = {}
        self.cards: dict[str, dict] = {}          # qid -> the body it was asked with, plus clients, askers, key
        self.used: dict[str, str] = {}            # qid -> who took it
        self.closed: set[str] = set()
        self.asked = 0
        self.inbox = True
        self.posts: list[tuple[str, dict]] = []

    def status(self, qid: str) -> str:
        if qid in self.closed:
            return "closed"
        got = self.asks.get(qid)
        if got is None:
            return "waiting"
        return "approved" if got.get("decision") == "allow" else "denied"

    def new_cards(self) -> int:
        return len(self.cards)

    def handle(self, req: httpx.Request) -> httpx.Response | None:
        path = req.url.path
        body = json.loads(req.content) if req.content else {}
        m = re.fullmatch(r"/api/projects/([^/]+)/plugins/ask", path)
        if req.method == "POST" and m:
            if not self.inbox:
                return httpx.Response(403, json={"error": "This needs the MCP write level: run keel2 mcp --write"})
            self.posts.append((path, body))
            pid, key = m.group(1), body.get("key")
            if key:
                for qid, c in reversed(list(self.cards.items())):
                    if c["project"] != pid or c.get("key") != key:
                        continue
                    st = self.status(qid)
                    if st == "denied" or (st == "approved" and qid not in self.used):
                        got = self.asks[qid]
                        return httpx.Response(200, json={"id": qid, "answered": True, "status": st, **got})
                    if st == "waiting":
                        if body.get("client") and body["client"] not in c["clients"]:
                            c["clients"].append(body["client"])
                        if body.get("asker"):
                            c["askers"].add(body["asker"])
                        return httpx.Response(200, json={"id": qid, "reused": True, "title": c["title"]})
            self.asked += 1
            qid = f"p_{self.asked:012x}"
            self.asks[qid] = None
            self.cards[qid] = {**body, "project": pid, "clients": [body["client"]] if body.get("client") else [],
                               "askers": {body["asker"]} if body.get("asker") else set()}
            return httpx.Response(200, json={"id": qid, "title": body.get("title", "t")})
        m = re.fullmatch(r"/api/plugins/asks/(p_[0-9a-f]{12})(/take|/close)?", path)
        if not m:
            return None
        qid, verb = m.group(1), m.group(2)
        if qid not in self.asks:
            return httpx.Response(404, json={"error": "keel knows no such question."})
        st = self.status(qid)
        if verb == "/take":
            self.posts.append((path, body))
            if st != "approved" or qid in self.used:
                return httpx.Response(200, json={"id": qid, "taken": False, "status": st,
                                                 "used_at": "2026-11-29T14:02:00Z" if qid in self.used else None,
                                                 "used_by": self.used.get(qid)})
            self.used[qid] = body.get("client") or "an MCP client"
            return httpx.Response(200, json={"id": qid, "taken": True})
        if verb == "/close":
            self.posts.append((path, body))
            c = self.cards.get(qid, {})
            c.get("askers", set()).discard(body.get("asker"))
            if st == "waiting" and not c.get("askers"):
                self.closed.add(qid)
                return httpx.Response(200, json={"closed": True})
            return httpx.Response(200, json={"closed": False})
        if st == "waiting":
            return httpx.Response(200, json={"id": qid, "waiting": True})
        if st == "closed":
            return httpx.Response(200, json={"id": qid, "decision": "deny", "status": "closed", "why": "closed"})
        return httpx.Response(200, json={"id": qid, "status": st, **self.asks[qid],
                                         **({"used_at": "2026-11-29T14:02:00Z", "used_by": self.used[qid]}
                                            if qid in self.used else {})})


def load():
    """This module, for a plugin's tests (they run with their own tests folder on the path, not engine/tests)."""
    import sys

    return sys.modules[__name__]


async def call(srv, tool: str, args: dict, project: str = "shop") -> str:
    """One MCP tool call through a real client session (no forms: the token way)."""
    from mcp.shared.memory import create_connected_server_and_client_session

    async with create_connected_server_and_client_session(srv._mcp_server) as client:
        r = await client.call_tool(tool, {**args, "project": project})
        return r.content[0].text


def token_of(text: str) -> str:
    return re.search(r'confirm: "(ok-[^"]+)"', text).group(1)
