"""Approvals: keel's one place to ask a person and wait for the answer (core).

Who asks today: KeelBot's commands that change something (the KeelBot plugin, plugins/keelbot: the guard hook and the
ToolBox ask through it) and the acting tools of `keel2 mcp --write` (`/plugins/ask`, ask_person). A question waits in
memory until the person answers (the Inbox, KeelBot's panel), its time is up (permissions.ASK_TIMEOUT) or its asker
closes it. The api keeps a row per question in its `approvals` table, from the events below.

    ask(kind, project, title, command, *, source, ...)   waits for the answer (async)
    ask_blocking(...)                                     the same, from a worker thread (the ToolBox)
    open(...) + wait(id) / wait_blocking(id)              the two halves, for an asker that tells others in between
    answer(id, decision, why)                             the person's answer: once | always | deny
    pending(project), asked(id), close(...)
    ask_person(project, title, command)                   keel2 mcp --write's question; it polls with asked(id)

An answer is {"decision": "allow" | "deny", "why": str}. `asked(id)` is for an asker that polls (`keel2 mcp`).

Events (thread_id = the asker's session, else the question's id; step "approval"):
    approval.asked      {id, kind, project, title, command, path, source, thread_id, session, at, warning?, always?}
    approval.answered   the same, plus {decision: once | always | deny | null, why, status, by}
                        status: approved | denied | expired (nobody answered in time) | closed (its asker ended)
                        by: person | keel
keel2 mcp's questions (session "mcp") also send helper.permission and helper.permission.answered, as keel 0.15.1 did:
the api makes the "Claude Code asks" notification from them.

One broker per event bus (`of(bus)`): the app and its tests each have their own bus.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import time
import uuid
import weakref
from typing import Callable

from .runtime import permissions

log = logging.getLogger(__name__)

DECISIONS = ("once", "always", "deny")
TIMEOUT_WHY = "Nobody answered in 10 minutes, so the command did not run."
DENY_WHY = "The person said no to this command."
KEEP_DECIDED = 200          # answers kept for asked() until the asker reads them
MCP_SESSION = "mcp"         # keel2 mcp --write's questions (Claude Code): no KeelBot chat behind them
MCP_TTL = 600               # #221 a keel2 mcp question nobody answered ends after this (mcp_confirm.INBOX_TTL)
MCP_TIMEOUT_WHY = "Nobody answered in keel's Inbox in 10 minutes."
ENDED_WHY = "This question ended: it was answered already, its time ended, or its command ended."
MCP_GONE_WHY = "Every MCP server that asked this ended, so the question ended unanswered."

# called once when a question ends: (question, the person's word or "" when nobody answered, the answer)
OnAnswer = Callable[[dict, str, dict], None]


class ApprovalError(Exception):
    def __init__(self, status: int, message: str, hint: str = ""):
        super().__init__(message)
        self.status = status
        self.hint = hint


from .clock import utc_iso as _now


class Approvals:
    """The questions that wait for a person, and their answers."""

    def __init__(self, bus):
        self.bus = bus
        self._lock = threading.Lock()
        self.questions: dict[str, dict] = {}
        self._futures: dict[str, concurrent.futures.Future] = {}
        self._on_answer: dict[str, OnAnswer] = {}
        self.decided: dict[str, dict] = {}
        # #221 keel2 mcp's questions: one find-or-open at a time, when each was asked, which MCP servers asked it
        self._mcp_lock = threading.Lock()
        self._born: dict[str, float] = {}
        self._askers: dict[str, set[str]] = {}
        self.clock = time.monotonic

    # ---- asking ------------------------------------------------------------------------------------------------

    def open(self, kind: str, project: str, title: str, command: str, *, source: str, thread_id: str | None = None,
             session: str | None = None, path: str = "", on_answer: OnAnswer | None = None, extra: dict | None = None) -> dict:
        """A new waiting question (approval.asked); the asker waits with wait() or polls with asked(). `extra` (keel
        0.18.18): more for the cards, e.g. KeelBot's `warning` (what the person should know before they say yes: the
        command throws work away, a flow works in this folder) and `always` (what "always" would allow)."""
        qid = "p_" + uuid.uuid4().hex[:12]
        q = {"id": qid, "kind": kind, "project": project, "title": title, "command": command, "path": path or "",
             "source": source, "thread_id": thread_id, "session": session, "at": _now(),
             **{k: v for k, v in (extra or {}).items() if v and k not in ("id", "kind", "project", "command")}}
        with self._lock:
            self.questions[qid] = q
            self._futures[qid] = concurrent.futures.Future()
            if on_answer:
                self._on_answer[qid] = on_answer
        self._emit("approval.asked", q)
        return dict(q)

    async def wait(self, qid: str, timeout: float | None = None) -> dict:
        fut = self._futures.get(qid)
        if fut is None:
            return self._gone(qid)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(fut), timeout or permissions.ASK_TIMEOUT)
        except asyncio.TimeoutError:
            return self._expire(qid, fut)

    def wait_blocking(self, qid: str, timeout: float | None = None) -> dict:
        fut = self._futures.get(qid)
        if fut is None:
            return self._gone(qid)
        try:
            return fut.result(timeout=timeout or permissions.ASK_TIMEOUT)
        except concurrent.futures.TimeoutError:
            return self._expire(qid, fut)

    async def ask(self, kind: str, project: str, title: str, command: str, *, source: str, thread_id: str | None = None,
                  session: str | None = None, path: str = "", on_answer: OnAnswer | None = None,
                  timeout: float | None = None) -> dict:
        """Asks the person and waits, at most `timeout` (permissions.ASK_TIMEOUT); no answer in time is a deny."""
        q = self.open(kind, project, title, command, source=source, thread_id=thread_id, session=session, path=path,
                      on_answer=on_answer)
        return await self.wait(q["id"], timeout)

    def ask_blocking(self, kind: str, project: str, title: str, command: str, *, source: str, thread_id: str | None = None,
                     session: str | None = None, path: str = "", on_answer: OnAnswer | None = None,
                     timeout: float | None = None) -> dict:
        """ask() for a worker thread (API-key models run their tools in one)."""
        q = self.open(kind, project, title, command, source=source, thread_id=thread_id, session=session, path=path,
                      on_answer=on_answer)
        return self.wait_blocking(q["id"], timeout)

    # ---- answering -----------------------------------------------------------------------------------------------

    def answer(self, qid: str, decision: str, why: str = "") -> dict:
        """The person's answer: once | always | deny (with a reason). What "always" keeps is the asker's (on_answer).
        #221 a keel2 mcp card whose 10 minutes ended is ended first: an answer to it is refused (404), so an allow given
        after its time can never run a call."""
        with self._mcp_lock:
            self._expire_mcp()
        if qid not in self.questions:
            raise ApprovalError(404, ENDED_WHY)
        if decision not in DECISIONS:
            raise ApprovalError(400, "Answer once, always or deny.")
        deny = decision == "deny"
        ans = {"decision": "deny" if deny else "allow", "why": (why or DENY_WHY) if deny else ""}
        if not self._settle(qid, decision, ans, "denied" if deny else "approved", "person"):
            raise ApprovalError(404, ENDED_WHY)
        return {"id": qid, "decision": decision}

    def close(self, qid: str | None = None, *, session: str | None = None, why: str) -> int:
        """Ends waiting questions nobody answered (one, or all of a session's): the asker gets a deny with `why`."""
        with self._lock:
            ids = [k for k, q in self.questions.items() if k == qid or (session is not None and q["session"] == session)]
        return sum(1 for k in ids if self._settle(k, "", {"decision": "deny", "why": why}, "closed", "keel"))

    # ---- v0.10.0: keel2 mcp --write (Claude Code): an acting plugin tool asks the person in the Inbox, then polls

    def ask_person(self, project: str, title: str, command: str, *, key: str | None = None, tool: str | None = None,
                   op: str | None = None, what: str | None = None, client: str | None = None,
                   asker: str | None = None) -> dict:
        """A question with no KeelBot chat behind it: the Inbox shows it like KeelBot's commands. It also sends the
        events keel 0.15.1 sent for it (helper.permission, then helper.permission.answered), for the notification.

        #221 `key` (the call's fingerprint, mcp_confirm.Tokens.key): while a question of the same project and key
        waits, it is that question again (`reused: true`), with this client added to its card; find-or-open is one
        step under a lock, so two MCP servers asking at the same moment make one card. `asker`: the MCP server that
        asks; the card closes when all its askers ended (release)."""
        def answered(q: dict, _said: str, ans: dict):
            self.bus.emit("helper.permission.answered", MCP_SESSION, project, step="helper",
                          data={"id": q["id"], "decision": ans.get("decision"), "why": ans.get("why", "")})

        with self._mcp_lock:
            self._expire_mcp()
            if key:
                with self._lock:
                    same = next((q for q in self.questions.values() if q.get("session") == MCP_SESSION
                                 and q["project"] == project and q.get("key") == key), None)
                    if same is not None:
                        if client and client not in same.setdefault("clients", []):
                            same["clients"].append(client)
                            if same.get("what"):
                                same["title"] = _card_title(same["clients"], same["what"], project)
                        if asker:
                            self._askers.setdefault(same["id"], set()).add(asker)
                        return {**same, "reused": True}
            extra = {"key": key, "tool": tool, "op": op, "what": what, "clients": [client] if client else None}
            if what:
                title = _card_title([client] if client else [], what, project)
            q = self.open("plugin", project, title, command, source="mcp", session=MCP_SESSION, on_answer=answered,
                          extra=extra)
            with self._lock:
                self._born[q["id"]] = self.clock()
                if asker:
                    self._askers[q["id"]] = {asker}
        self.bus.emit("helper.permission", MCP_SESSION, project, step="helper", data=q)
        return q

    def release(self, qid: str, asker: str | None) -> bool:
        """#221 an MCP server that asked `qid` ended (keel2 mcp's exit): when no asker is left, the question closes."""
        with self._mcp_lock:
            with self._lock:
                if qid not in self.questions or self.questions[qid].get("session") != MCP_SESSION:
                    return False
                left = self._askers.get(qid, set())
                left.discard(asker or "")
                if left:
                    return False
            return self.close(qid, why=MCP_GONE_WHY) > 0

    def _expire_mcp(self) -> None:
        """keel2 mcp's questions have no waiter in the engine: they end MCP_TTL after they were asked."""
        now = self.clock()
        with self._lock:
            old = [k for k, t in self._born.items() if now - t >= MCP_TTL and k in self.questions]
        for k in old:
            self._settle(k, "", {"decision": "deny", "why": MCP_TIMEOUT_WHY}, "expired", "keel")

    # ---- reading -------------------------------------------------------------------------------------------------

    def pending(self, project: str | None = None) -> list[dict]:
        """The questions that wait (the Inbox, the api's sync). #221 keel2 mcp's cards whose time ended are ended first,
        so a card of a client that crashed (no close at its exit) does not stay in the Inbox."""
        with self._mcp_lock:
            self._expire_mcp()
        with self._lock:
            return [dict(q) for q in self.questions.values() if not project or q["project"] == project]

    def asked(self, qid: str) -> dict:
        """{waiting: true} until the person answers, then {decision: allow | deny, why, status} once. #226 status:
        approved | denied (the person) or expired | closed (nobody answered, the asker ended)."""
        with self._mcp_lock:
            self._expire_mcp()
        with self._lock:
            if qid in self.questions:
                return {"id": qid, "waiting": True}
            if qid in self.decided:
                return {"id": qid, **self.decided.pop(qid)}
        raise ApprovalError(404, "keel knows no such question.")

    # ---- inside ------------------------------------------------------------------------------------------------------

    def _gone(self, qid: str) -> dict:
        with self._lock:
            got = self.decided.get(qid)
        return dict(got) if got else {"decision": "deny", "why": "keel lost this question, so the command did not run."}

    def _expire(self, qid: str, fut: concurrent.futures.Future) -> dict:
        ans = {"decision": "deny", "why": TIMEOUT_WHY}
        if self._settle(qid, "", ans, "expired", "keel"):
            return ans
        # answered at the very moment the time was up: that answer counts
        if fut.done() and not fut.cancelled():
            return fut.result()
        return self._gone(qid)

    def _settle(self, qid: str, said: str, ans: dict, status: str, by: str) -> bool:
        """Ends one question once: tells its asker (on_answer, then the waiting call) and emits approval.answered."""
        with self._lock:
            q = self.questions.pop(qid, None)
            fut = self._futures.pop(qid, None)
            hook = self._on_answer.pop(qid, None)
            self._born.pop(qid, None)
            self._askers.pop(qid, None)
            if q:
                # #226 the status stays with the answer (as the api's row has it): an ended card (expired, closed) is
                # never read as the person's no
                self.decided[qid] = {**ans, "status": status}
                while len(self.decided) > KEEP_DECIDED:
                    self.decided.pop(next(iter(self.decided)))
        if not q:
            return False
        if hook:
            try:
                hook(q, said, ans)
            except Exception:  # an asker's bookkeeping must not keep the answer from the one who waits
                log.exception("on_answer of %s failed", qid)
        if fut and not fut.done():
            fut.set_result(dict(ans))
        self._emit("approval.answered", {**q, "decision": said or None, "why": ans.get("why", ""), "status": status, "by": by})
        return True

    def _emit(self, type_: str, data: dict):
        self.bus.emit(type_, data.get("session") or data["id"], data.get("project") or "", step="approval", data=data)


def _card_title(clients: list[str], what: str, project: str) -> str:
    from .mcp_confirm import card_title

    return card_title(clients, what, project)


_brokers: "weakref.WeakKeyDictionary[object, Approvals]" = weakref.WeakKeyDictionary()
_brokers_lock = threading.Lock()


def of(bus) -> Approvals:
    """The broker of this event bus (made on first use)."""
    with _brokers_lock:
        broker = _brokers.get(bus)
        if broker is None:
            broker = _brokers[bus] = Approvals(bus)
        return broker
