"""#267 a person's switch: one step of a flow (or its goldfish review) on another connection, or a move to another
connected session (docs/plans/flow-connection.md 4.5, 4.9b).

Only a person may answer these, and only to the question that waits now:

- the answer is checked in Engine._resume, BEFORE it is taken (`check`): the api's `person: true` (keel's own screens,
  never MCP at any level), the wait id of this visit (`payload.wait`), a target listed in the question, and that target
  is ready with the keys the resume brought;
- the approval is written here (`keel_thread_switches`, state `accepted`) before the run is launched, so a crash before
  the graph takes it loses nothing: at start-up `recover` finds it and the thread runs again with the saved answer;
- the graph's state is the truth of its scope: the node that takes the answer writes data.switch {attempt, step, to};
  the node that leaves the step drops it (Compiler._close_switch) and the row is closed.

States: accepted (written, not taken yet) → open (in the graph's state) → closed | lost | rewound.
"""

from __future__ import annotations

import json
import logging
import uuid

from ..clock import utc_iso
from ..models import connection as conn_mod
from .service import EngineError  # noqa: E402 (service imports this module late)

log = logging.getLogger(__name__)

SCHEMA = """create table if not exists keel_thread_switches (
    attempt text primary key, thread_id text not null, wait text, step text, kind text, target text, by text,
    answer text, at text, state text not null)"""

SWITCH, MOVE = "switch", "move"


def _choice(waiting: dict, decision: str, payload: dict) -> str | None:
    """The person-only choice this answer makes, or None (keep waiting, stop, cancel, try again need nobody special)."""
    choice = (payload or {}).get("choice")
    if decision != "approve":
        return None             # a reject never approves another connection (nothing is saved, no key is kept)
    allowed = [str(c) for c in waiting.get("person_choices") or []]
    if choice in allowed:
        return str(choice)
    # a plain approve of a question whose only "yes" is a switch (pending.py's needs_switch) is that switch
    if choice is None and decision == "approve" and waiting.get("pending") == "needs_switch":
        return SWITCH
    return None


async def check(engine, tid: str, waiting: dict, decision: str, payload: dict | None, person: bool,
                target_keys: dict | None = None) -> dict:
    """The extra fields of a person's switch for the resume ({attempt, switch_to} or {move_to}), after every check;
    {} for an answer that is not a switch. Raises EngineError: 403 not a person, 409 another visit or not ready, 400 a
    target the question did not offer."""
    payload = dict(payload or {})
    choice = _choice(waiting or {}, decision, payload)
    if not choice:
        return {}
    if not person:
        raise EngineError(403, "Only a person chooses another connection for this flow.",
                          "Answer it in keel: the Flow page or the Inbox (an MCP client or an agent cannot, at any level).")
    if payload.get("wait") != waiting.get("wait"):
        raise EngineError(409, "This question was asked again (another visit of the step): that answer was for the earlier one.",
                          "Read the question that waits now and answer it.")
    ctx = await engine._context(tid)
    if choice == MOVE:
        # the sessions a flow may move to: the other connected ones of its project that prove who they are (a session
        # that connects after the question was asked counts too: the person restarted their client)
        from . import session_service

        sid = str(payload.get("move_to") or "")
        s = session_service.hub(engine).sessions.get(sid)
        if not s or s.project != ctx.project_id or sid == ctx.connection.get("session") or not s.proof:
            raise EngineError(400, "Move it to another connected session of this project.",
                              "Pick one from the list (move_to: its id).")
        if not session_service.is_connected(s):
            raise EngineError(409, "That connected session is not connected any more.", "Pick another one, or keep waiting.")
        return {"move_to": sid}
    name = str(payload.get("switch_to") or "")
    offered = {str(t.get("name")) for t in waiting.get("targets") or []}
    if not name or name not in offered:
        raise EngineError(400, "Pick one of the connections this question lists.",
                          "switch_to: " + (", ".join(sorted(offered)) or "none is set up: add one in Settings › Models & keys"))
    target = next((c for c in ctx.ready_connections if conn_mod.name(c) == name), None)
    if not target:
        raise EngineError(409, f"The connection {name} is not ready now.", "Add its key in Settings › Models & keys, then answer again.")
    # the target's keys come with this answer only (the api sends them for a person's switch): they are checked here and
    # kept for this approval alone, never with the flow's own keys
    keys = {**ctx.keys, **(target_keys or {})}
    why = conn_mod.ready(target, keys)
    if why:
        raise EngineError(409, why, "Add its key in Settings › Models & keys, then answer again.")
    attempt = uuid.uuid4().hex[:16]
    by = payload.get("by") or "a person"
    await engine.conn.execute(
        "insert into keel_thread_switches values (?,?,?,?,?,?,?,?,?,?)",
        (attempt, tid, waiting.get("wait"), waiting.get("step"), SWITCH, json.dumps(target), by,
         json.dumps({"decision": decision, "payload": payload}), utc_iso(), "accepted"))
    await engine.conn.commit()
    ctx.switch_keys[attempt] = conn_mod.dispatch_keys(target, keys)
    ctx.switch_active[attempt] = target
    return {"attempt": attempt, "switch_to": target}


async def set_state(engine, attempt: str, state: str) -> None:
    await engine.conn.execute("update keel_thread_switches set state = ? where attempt = ?", (state, attempt))
    await engine.conn.commit()


async def rewound(engine, tid: str, state: str = "rewound") -> None:
    """A rewind goes back on purpose (or the flow stops: state closed): every switch of the thread ends; a later visit
    needs a new answer."""
    await engine.conn.execute("update keel_thread_switches set state = ? where thread_id = ? and state in "
                              "('accepted', 'open', 'closing')", (state, tid))
    await engine.conn.commit()


async def load_active(engine, tid: str) -> dict[str, dict]:
    """The thread's active approvals (accepted or open), attempt -> target: a new context starts from these."""
    async with engine.conn.execute("select attempt, target from keel_thread_switches where thread_id = ? and state in "
                                   "('accepted', 'open')", (tid,)) as cur:
        return {a: json.loads(t) for a, t in await cur.fetchall()}


async def active(engine, tid: str, attempt: str) -> dict | None:
    """This flow's approval [attempt] while it is active (accepted or open): {attempt, step, to, state}, else None."""
    async with engine.conn.execute("select attempt, step, target, state from keel_thread_switches where thread_id = ? "
                                   "and attempt = ? and state in ('accepted', 'open')", (tid, attempt)) as cur:
        row = await cur.fetchone()
    return {"attempt": row[0], "step": row[1], "to": json.loads(row[2]), "state": row[3]} if row else None


async def open_of(engine, tid: str) -> dict | None:
    """The thread's switch in use or waiting to be taken: {attempt, step, to, state} for the api (its keys)."""
    async with engine.conn.execute("select attempt, step, target, state from keel_thread_switches where thread_id = ? "
                                   "and state in ('accepted', 'open') order by at desc limit 1", (tid,)) as cur:
        row = await cur.fetchone()
    if not row:
        return None
    return {"attempt": row[0], "step": row[1], "to": json.loads(row[2]), "state": row[3]}


async def recover(engine) -> list[tuple[str, dict]]:
    """At start-up: each accepted or open switch against its thread's latest checkpoint. Returns the threads to run
    again with their saved answer [(tid, resume)]; the others' rows are reconciled (open, or closed / lost)."""
    # 'closing': the step that used it was left, but maybe not checkpointed before keel stopped (the checkpoint decides)
    async with engine.conn.execute("select attempt, thread_id, wait, step, target, by, answer, state from "
                                   "keel_thread_switches where state in ('accepted', 'open', 'closing')") as cur:
        rows = await cur.fetchall()
    again: list[tuple[str, dict]] = []
    for attempt, tid, wait, step, target, by, answer, state in rows:
        try:
            graph = await engine._graph(tid)
            snap = await graph.aget_state(engine._cfg(tid))
        except Exception:  # noqa: BLE001 - a thread that cannot load: its switch ends
            await set_state(engine, attempt, "lost")
            continue
        waiting = engine._waiting(snap)
        sw = ((snap.values or {}).get("data") or {}).get("switch")
        if waiting and waiting.get("wait") == wait and state == "accepted":
            saved = json.loads(answer or "{}")
            resume = {"decision": saved.get("decision") or "approve", "why": "", "payload": saved.get("payload") or {},
                      "asked": waiting.get("id"), "by": by, "attempt": attempt, "switch_to": json.loads(target)}
            again.append((tid, resume))
        elif isinstance(sw, dict) and sw.get("attempt") == attempt:
            if state != "open":
                await set_state(engine, attempt, "open")      # the checkpoint still uses it: it stays
        else:
            await set_state(engine, attempt, "closed" if state in ("open", "closing") else "lost")
    # a context built while reconciling (loading the graph builds it) starts from the reconciled rows
    for tid in {r[1] for r in rows}:
        if tid in engine.ctxs:
            engine.ctxs[tid].switch_active = await load_active(engine, tid)
    return again
