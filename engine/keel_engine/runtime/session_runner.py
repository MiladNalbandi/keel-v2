"""#322 every agent step of every flow on the person's own connected session (Claude Code, Copilot CLI, Codex,
OpenCode): one work order per agent call, the session runs it as a sub-agent of its own.

keel never starts that session and never touches its login (runtime/sessions.py). When a flow runs on a connected
session, an agent call that is not one of the harness flow's plan/build steps (those stay in runtime/session_steps.py,
with their gates) goes here instead of to keel's own harness:

    the flow's step ── SessionRunner.run ──► Hub.tasks[order] ◄── keel_session_next (every order of this session)
                                               │                    the session spawns one sub-agent per order
                       the report fills ◄──────┘  keel_session_done(flow, order=..., summary=<the agent's answer>)
                       its future: the step goes on with the answer as the agent's own (its markers are read)

Calls of one step wait at the same time (a parallel step, a fan-out): the session gets them all in one
keel_session_next and may run their sub-agents side by side. The flow stays "running" while the session works: no
gate, no tokens used by keel.

The session runs its own tools, so keel cannot check them before they run. After each report keel checks the change:
its diff guard puts back what the step's phase does not allow (and everything in a read-only phase), as for the
harness flow's session steps. A session that is gone (not seen for sessions.GONE_S) pauses the flow on its connection
(#267: try again or stop), never a switch to another connection by itself.
"""

from __future__ import annotations

import asyncio
import uuid

from .. import rules
from ..models.base import AgentRequest, AgentResult
from ..models.connection import NotConnected
from ..tools import guard
from . import sessions

WAKE = 15.0                     # seconds between two looks at the session while an order waits
ROLE_MAX = 30_000
PROMPT_MAX = 60_000
SAID = "keel → session: run this agent"


def is_session_model(model: dict | None) -> bool:
    return str((model or {}).get("provider") or "") == "session"


def model_for(conn: dict, project: str) -> dict:
    """The pseudo model of an agent call on a connected session (Compiler._dispatch): no API, no key, no cost."""
    return {"provider": "session", "mode": "session", "model": str(conn.get("client") or "connected session"),
            "session": str(conn.get("session") or ""), "project": project}


def order_of(req: AgentRequest, model: dict, oid: str) -> dict:
    read_only = rules.read_only(req.phase) or bool(getattr(req.toolbox, "readonly", False))
    return {
        "id": oid, "kind": "agent", "said": SAID, "flow": req.thread, "title": req.title, "project": model.get("project"),
        "step_name": req.step_name, "agent": req.agent, "index": req.index, "phase": req.phase, "root": req.root,
        "ac": (req.ac or {}).get("id"), "item": (req.item or {}).get("id") if isinstance(req.item, dict) else None,
        "read_only": read_only, "tools": list(req.tools_allow or []),
        "role": str(req.system or "")[:ROLE_MAX], "instructions": str(req.prompt or "")[:PROMPT_MAX],
    }


class SessionRunner:
    """An agent call as a work order for the flow's connected session (see the module docstring)."""

    def __init__(self, model: dict, hub: sessions.Hub | None = None, wake: float | None = None):
        self.model = model
        self.sid = str(model.get("session") or "")
        self.hub = hub
        self.wake = wake

    def _conn(self) -> dict:
        return {"kind": "session", "session": self.sid, "client": self.model.get("model")}

    async def run(self, req: AgentRequest, emit) -> AgentResult:
        h = self.hub or sessions.active()
        if not self.sid:
            raise NotConnected("This flow names no connected session.", self._conn())
        oid = f"{req.thread}:{uuid.uuid4().hex[:10]}"
        order = order_of(req, self.model, oid)
        snap = await asyncio.to_thread(guard.snapshot, req.root)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        task = sessions.Task(id=oid, tid=req.thread, project=str(self.model.get("project") or ""), session=self.sid,
                             order=order, since=sessions.now(), fut=fut)
        h.tasks[oid] = task
        who = self.model.get("model") or "the connected session"
        emit("text", f"{SAID}: {req.agent} ({who} runs it as a sub-agent; keel waits for its report, no tokens used here).")
        try:
            report = await self._wait(h, task)
        finally:
            h.tasks.pop(oid, None)
            if not fut.done():
                fut.cancel()
        text = str(report.get("summary") or "").strip()
        status = str(report.get("status") or "done")
        notes: list[str] = []
        refused = await asyncio.to_thread(guard.guard_diff, req.root, req.phase, snap,
                                          getattr(req.toolbox, "cfg", None), getattr(req.toolbox, "lane", None),
                                          list(getattr(req.toolbox, "unlocks", None) or []),
                                          bool(getattr(req.toolbox, "readonly", False)) or order["read_only"])
        for r in refused:
            emit("tool", f"keel put back {r.get('path')}: {r.get('reason') or 'not allowed in this phase'}", ok=False,
                 tool="diff-guard")
            notes.append(f"- keel put back {r.get('path')}: {r.get('reason') or 'not allowed in this phase'}")
        if notes:
            text += "\n\nkeel's checks after this step (the session's own tools ran unchecked):\n" + "\n".join(notes)
        if status == "blocked" and "BLOCKED" not in text.upper():
            text += "\n\nBLOCKED: the connected session could not finish this step."
        emit("text", f"{report.get('client') or who} reported for {req.agent}.")
        return AgentResult(text=text)

    async def _wait(self, h: sessions.Hub, task: sessions.Task) -> dict:
        while True:
            try:
                got = await asyncio.wait_for(asyncio.shield(task.fut), timeout=self.wake or WAKE)
                return got if isinstance(got, dict) else {}
            except TimeoutError:
                pass
            s = h.sessions.get(self.sid)
            at = sessions.now()
            last = s.seen if s else task.since
            if at - max(last, task.since) > sessions.GONE_S:
                raise NotConnected(f"{self.model.get('model') or 'The connected session'} was not seen for "
                                   f"{int(sessions.GONE_S // 60)} minutes while {task.order.get('agent')} waited for it.",
                                   self._conn())


def report(h: sessions.Hub, sid: str, tid: str, oid: str, body: dict) -> dict:
    """keel_session_done for an agent work order: fills the waiting call's future. Raises ValueError (400),
    LookupError (404) or PermissionError (409)."""
    task = h.tasks.get(oid)
    if task is None or task.tid != tid:
        raise LookupError("No agent work order with this id waits in this flow (it was answered, or the flow moved on).")
    if task.session != sid:
        raise PermissionError("This work order belongs to another connected session.")
    summary = str(body.get("summary") or "").strip()
    status = str(body.get("status") or "done").strip().lower()
    if status not in ("done", "blocked"):
        raise ValueError(f'status "{status}" is not done or blocked.')
    if not summary:
        raise ValueError("The summary is empty: send the sub-agent's whole answer.")
    if task.fut is not None and not task.fut.done():
        task.fut.set_result({"summary": summary[:60_000], "status": status, "client": body.get("client")})
    return {"ok": True, "thread_id": tid, "order": oid, "agent": task.order.get("agent")}


__all__ = ["SessionRunner", "is_session_model", "model_for", "order_of", "report"]
