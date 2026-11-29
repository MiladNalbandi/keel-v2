"""#266 keel for a client that draws keel itself (keel's Claude Code mod, clients/claude-code): two read tools that
answer JSON for the mod's code, not prose for a model.

    view(api, project)                      keel_client_view: the project the client works in, its rules mode, its
                                            flows, what waits for the person, the web page's link, and a short brief
                                            the mod adds to the session's system prompt (no tool call for the model)
    gate_check(api, tool, input, ...)       keel_gate_check: keel-gate's verdict on one tool call (the engine's read
                                            action gate_check, safety/client_gate.py), which also writes a History line

A view of a folder in none of keel's projects says so ({"project": null, "why": ...}): the mod then shows nothing
and judges nothing.
"""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import quote

from .mcp_api import ApiError, KeelApi, _project
from .mcp_more import ACTION_TIMEOUT

FLOWS = 8           # the newest flows the view lists
WAITING = 10        # the waiting items it lists


def _mode(api: KeelApi, pid: str) -> str:
    try:
        s = api.get(f"/projects/{pid}/settings") or {}
    except ApiError:
        return "normal"
    eff = s.get("effective") if isinstance(s.get("effective"), dict) else s
    return "safety-only" if str((eff or {}).get("rules_mode") or "") == "safety-only" else "normal"


def _flow_row(r: dict) -> dict:
    return {"id": r.get("thread_id"), "workflow": r.get("workflow_id"), "title": r.get("title"),
            "status": r.get("status"), "at": r.get("current"), "branch": r.get("branch"),
            "criteria": [r.get("acs_done", 0), r.get("acs_total", 0)]}


def _waiting_row(i: dict) -> dict:
    from .mcp_ask import info_of

    simple = not i.get("questions") and not i.get("choices")
    return {"thread_id": i.get("thread_id"), "id": i.get("id"), "item_id": i.get("item_id"), "kind": i.get("kind"),
            "title": i.get("title"), "ac": i.get("ac"), "options": list(i.get("options") or []),
            "choices": [{"name": c.get("name"), "label": c.get("label") or c.get("name")} for c in info_of(i)]
            if i.get("choices") else [],
            # a plain gate the mod's pane may approve with one press; the rest is answered in keel's web page
            "simple": bool(simple and "approve" in (i.get("options") or ["approve"]) and not i.get("item_id"))}


def _brief(p: dict, mode: str, flows: list[dict], waiting: list[dict]) -> str:
    running = [f for f in flows if f.get("status") == "running"]
    rules = ("Safety only: keel's safety rules only" if mode == "safety-only" else
             "Normal: keel's safety rules here; phase rules apply inside keel's flows")
    lines = [
        f"keel watches this project ({p['id']}, branch {p.get('branch') or '-'}). Rules: {rules}.",
        "keel-gate checks your shell commands and file edits before they run: a call that cannot be undone is refused, "
        "one that is hard to undo (a push, a deploy) asks the person first. A refusal is final: do not try another way, "
        "say what you wanted to do and why.",
        "Ask keel before you guess: keel_knowledge (how this project works), keel_commit_style (before a commit), "
        "keel_rules (what keel enforces).",
        f"keel's flows: {len(running)} running, {len(waiting)} waiting for the person. Only the person answers keel's "
        "gates and Inbox (in keel's pane or web page), never you.",
    ]
    return "\n".join(lines)


def view(api: KeelApi, project: str | None = None) -> str:
    """The client's keel at a glance, as JSON."""
    try:
        p = _project(api, project)
    except ApiError as exc:
        return json.dumps({"project": None, "why": str(exc)})
    pid = p["id"]
    mode = _mode(api, pid)
    try:
        rows = api.get(f"/projects/{pid}/runs", limit=FLOWS) or []
    except ApiError:
        rows = []
    try:
        items = (api.get("/inbox", project=pid) or {}).get("items") or []
    except ApiError:
        items = []
    flows = [_flow_row(r) for r in rows[:FLOWS]]
    waiting = [_waiting_row(i) for i in items[:WAITING]]
    base = (os.environ.get("KEEL_PUBLIC_URL") or api.url).rstrip("/")
    out: dict[str, Any] = {
        "project": {"id": pid, "name": p.get("name") or pid, "root": p.get("root"), "branch": p.get("branch")},
        "rules_mode": mode, "flows": flows, "waiting": waiting, "waiting_total": len(items),
        "url": f"{base}/#/projects/{quote(pid, safe='')}/flow", "inbox_url": f"{base}/#/inbox",
        "brief": _brief(p, mode, flows, items),
    }
    return json.dumps(out)


def gate_check(api: KeelApi, tool: str, input: dict | None = None, cwd: str | None = None,
               project: str | None = None, client: str = "Claude Code") -> str:
    """keel-gate's verdict on one call, as JSON: {decision: allow | ask | deny, tier, rule, reason, judged}."""
    p = _project(api, project)
    args = {"tool": str(tool or ""), "input": input if isinstance(input, dict) else {}, "cwd": cwd,
            "client": str(client or "Claude Code")[:60]}
    r = api.post(f"/projects/{p['id']}/actions/gate_check", {"args": args}, timeout=ACTION_TIMEOUT) or {}
    try:
        verdict = json.loads(r.get("detail") or "")
    except (TypeError, ValueError):
        verdict = None
    if not isinstance(verdict, dict) or verdict.get("decision") not in ("allow", "ask", "deny"):
        return json.dumps({"decision": "error", "reason": str(r.get("note") or "keel gave no verdict.")[:300]})
    return json.dumps({**verdict, "project": p["id"]})
