"""The engine's side of connected sessions (runtime/sessions.py): presence, the waiting work orders, the reports.

    GET  /sessions?project=                     the project's sessions (connected or not) and its waiting work orders
    POST /sessions/open        {project, client, folder}   a session registers (keel_session_open)
    POST /sessions/{id}/next   {}               heartbeat + the next work order or none (keel_session_next polls it)
    POST /sessions/flows/{tid}/plan  {session, plan, todos}            finishes a plan step
    POST /sessions/flows/{tid}/todo  {session, todos}                  live progress of the step
    POST /sessions/flows/{tid}/done  {session, summary, status, todos} finishes a build or fix step

A report is refused, with a plain reason, when the flow does not wait for a connected session now, when it waits for
another kind of report (a plan, not a build), or when another connected session took the work order.
"""

from __future__ import annotations

import asyncio
import logging

from . import markers, sessions
from .service import EngineError

log = logging.getLogger(__name__)

WATCH_EVERY = 30.0


def hub(engine) -> sessions.Hub:
    h = getattr(engine, "sessions", None)
    if h is None:
        h = engine.sessions = sessions.Hub()
    sessions.ACTIVE = h             # #322 the session runner hands its agent calls' orders to this hub
    return h


# ------------------------------------------------------------------ the flow pauses for a session (Engine._drive)

def paused(engine, ctx, waiting: dict) -> None:
    """The flow waits for a connected session: remember the work order (the next poll hands it out) and say so. Not a
    gate.waiting: nobody is asked yet, so the Inbox and the notifications stay quiet until the session is gone."""
    order = dict(waiting.get("order") or {})
    h = hub(engine)
    old = h.waits.get(ctx.thread_id)
    w = sessions.Wait(tid=ctx.thread_id, project=ctx.project_id, step=str(waiting.get("step") or ""),
                      kind=str(order.get("kind") or ""), order=order, qid=waiting.get("id"), since=sessions.now())
    if old and old.order.get("id") == order.get("id"):
        w.claimed = old.claimed         # the same work order again ("keep waiting"): the session that took it keeps it
    h.waits[ctx.thread_id] = w
    h.not_session.pop(ctx.thread_id, None)
    ctx.emit("session.waiting", step=w.step, data={"kind": w.kind, "said": order.get("said"), "order": order.get("id"),
                                                   "step_name": order.get("step_name")})


def ended(engine, tid: str) -> None:
    """The flow no longer waits there (answered, stopped, rewound)."""
    h = hub(engine)
    h.waits.pop(tid, None)


async def _rebuild(engine, project: str | None) -> None:
    """After an engine restart the hub is empty while flows still wait for a session: find them again (cheap: a flow
    whose pause is not a session's is remembered by its updated_at)."""
    h = hub(engine)
    sql = "select thread_id, project_id, updated_at from keel_threads where status = 'waiting'"
    args: tuple = ()
    if project:
        sql += " and project_id = ?"
        args = (project,)
    async with engine.conn.execute(sql, args) as cur:
        rows = await cur.fetchall()
    for tid, pid, updated in rows:
        if tid in h.waits or h.not_session.get(tid) == updated or tid in engine.tasks:
            continue
        try:
            graph = await engine._graph(tid)
            snap = await graph.aget_state(engine._cfg(tid))
        except Exception:  # noqa: BLE001 - a flow that cannot be read is no work order
            h.not_session[tid] = updated
            continue
        w = engine._waiting(snap)
        if w and w.get("kind") == "session":
            order = dict(w.get("order") or {})
            h.waits[tid] = sessions.Wait(tid=tid, project=pid, step=str(w.get("step") or ""), kind=str(order.get("kind") or ""),
                                         order=order, qid=w.get("id"), since=sessions.now())
        else:
            h.not_session[tid] = updated


async def orders(engine, project: str | None) -> list[sessions.Wait]:
    await _rebuild(engine, project)
    h = hub(engine)
    return sorted((w for w in h.waits.values() if not project or w.project == project), key=lambda w: w.since)


def order_view(w: sessions.Wait, full: bool = True) -> dict:
    o = dict(w.order)
    if not full:
        o.pop("instructions", None)
        o.pop("plan", None)
        o.pop("failure", None)
        o.pop("request", None)
    return {**o, "waiting_since": sessions.iso(w.since), "claimed_by": w.claimed}


# ------------------------------------------------------------------ the api's routes

async def list_view(engine, project: str) -> dict:
    h = hub(engine)
    h.forget_old()
    at = sessions.now()
    waiting = await orders(engine, project)
    live = h.connected(project)
    return {"project": project, "connected_s": sessions.CONNECTED_S, "gone_s": sessions.GONE_S,
            "connected": live.view(at) if live else None,
            "sessions": [s.view(at) for s in h.of_project(project)][:20],
            "waiting": [order_view(w, full=False) for w in waiting]}


def open_session(engine, project: str, client: str | None, folder: str | None, secret: str | None = None) -> dict:
    if not project:
        raise EngineError(400, "project is missing.", "Pass the keel project this session works for.")
    if secret is not None and len(str(secret)) < sessions.SECRET_MIN:
        raise EngineError(400, "The session secret is too short.", "keel's MCP server makes it: update keel's MCP server.")
    h = hub(engine)
    if secret:
        old = h.sessions.get(sessions.id_of(str(secret)))
        if old and old.project != project:
            raise EngineError(409, "This session works for another project.", "Open a new MCP session for this project.")
    s = h.open(project, client, folder, secret)
    return s.view()


def is_connected(s: sessions.Session | None, within: float = sessions.CONNECTED_S) -> bool:
    return bool(s and sessions.now() - s.seen <= within)


def _session(engine, sid: str | None, secret: str | None = None) -> sessions.Session:
    """#267 the session that sends this call: found by its secret (the X-Keel-Session header) when it opened with one;
    the id in the path or body must be that session's. A session opened without a secret (an older MCP server) is
    found by its id, as before, and can serve only flows that are not bound to a session."""
    h = hub(engine)
    if secret:
        s = h.by_secret(secret)
        if not s:
            raise EngineError(404, "keel does not know this session (keel restarted, or it was never opened).",
                              "Call keel_session_open again.")
        if sid and sid != s.id:
            raise EngineError(403, "This call is not from that session.", "Use your own session (keel_session_open).")
        return h.seen(s.id)
    s = h.sessions.get(sid or "")
    if s and s.proof:
        raise EngineError(401, "This session proves who it is with its secret, and the call had none.",
                          "Call keel_session_open again (keel's MCP server sends the secret).")
    s = h.seen(sid or "")
    if not s:
        raise EngineError(404, "keel does not know this session (keel restarted, or it was never opened).",
                          "Call keel_session_open again.")
    return s


async def bound_to(engine, tid: str) -> str | None:
    """#267 the session id a flow is bound to, or None (a flow from before #267: any session of its project)."""
    from ..models import connection as conn_mod

    ctx = await engine._context(tid)
    return ctx.connection.get("session") if conn_mod.is_session(ctx.connection) else None


def check_start(engine, project: str, conn: dict) -> dict:
    """#267 a flow started on a connected session: that exact session, of this project, connected now, and one that
    proves who it is (opened with a secret). Returns the connection with the session's client name."""
    from ..models import connection as conn_mod

    sid = str(conn.get("session") or "")
    s = hub(engine).sessions.get(sid)
    if not s or s.project != project:
        raise EngineError(409, f"connection session:{sid} is not connected: keel knows no such session in this project.",
                          "Open the session again (keel_session_open), or pick another connection.")
    if not is_connected(s):
        raise EngineError(409, f"connection Connected session · {s.client} is not connected (not seen for "
                               f"{int(sessions.now() - s.seen)} s).", "Let the session call keel_session_next, then start again.")
    if not s.proof:
        raise EngineError(409, f"The connected session {s.client} cannot be tied to a flow: its MCP server is older.",
                          "Update keel's MCP server (keel2 mcp --write) and open the session again.")
    out = {**conn, "client": s.client, "folder": s.folder or None}
    out["label"] = conn_mod.label(out)
    return out


async def next_order(engine, sid: str, secret: str | None = None, again: bool = False) -> dict:
    """The heartbeat of a waiting session, and its next work order: the one it took already, else the oldest one of
    its project that no other connected session took. #267 a flow bound to a session hands its orders to that session
    only (never taken over by another one)."""
    s = _session(engine, sid, secret)
    h = hub(engine)
    found = None
    for w in await orders(engine, s.project):
        bound = await bound_to(engine, w.tid)
        if bound:
            if bound == s.id:
                found = w
                break
            continue
        other = h.sessions.get(w.claimed) if w.claimed and w.claimed != s.id else None
        if other and sessions.now() - other.seen <= sessions.CONNECTED_S:
            continue
        found = w
        break
    # #322 every agent work order of the flows bound to this session (runtime/session_runner.py): all at once, so the
    # session can run their sub-agents side by side. Each goes out once: the ones handed out before and not reported
    # yet are only named (`pending`), so a session never starts the same sub-agent twice; `again` hands them out again
    # (a session that lost them, e.g. after its own restart).
    mine = sorted((t for t in h.tasks.values() if t.session == s.id), key=lambda t: t.since)
    tasks = mine if again else [t for t in mine if t.claimed != s.id]
    pending = [{"id": t.id, "flow": t.tid, "agent": t.order.get("agent"), "waiting_since": sessions.iso(t.since)}
               for t in mine if t not in tasks]
    for t in tasks:
        t.claimed = s.id
    more = [{**t.order, "waiting_since": sessions.iso(t.since)} for t in tasks]
    if found:
        found.claimed = s.id
        first = order_view(found)
        return {"session": s.view(), "order": first, "orders": [first, *more], "pending": pending}
    return {"session": s.view(), "order": more[0] if more else None, "orders": more, "pending": pending}


async def _waiting_for(engine, tid: str, sid: str, want: tuple[str, ...],
                       secret: str | None = None) -> tuple[sessions.Session, sessions.Wait, dict]:
    s = _session(engine, sid, secret)
    row = await engine._row(tid)
    bound = await bound_to(engine, tid)
    if bound and bound != s.id:
        ctx = await engine._context(tid)
        raise EngineError(409, f"This flow runs on {ctx.connection.get('label') or 'another connected session'}, not on "
                               "this session.", "Call keel_session_next: it hands out your own work orders.")
    if row["project_id"] != s.project:
        raise EngineError(409, f"Flow {tid} belongs to project {row['project_id']}, not to {s.project} (this session's).")
    if tid in engine.tasks:
        raise EngineError(409, "This flow is running, not waiting for the connected session.",
                          "Call keel_session_next: it hands out a work order when one waits.")
    graph = await engine._graph(tid)
    snap = await graph.aget_state(engine._cfg(tid))
    waiting = engine._waiting(snap)
    if row["status"] in ("stopped", "failed", "done") or not waiting:
        raise EngineError(409, f"This flow does not wait for anything now (it is {row['status']}).",
                          "Call keel_session_next for the next work order.")
    if waiting.get("kind") != "session":
        raise EngineError(409, f"This flow waits for the person (\"{waiting.get('title')}\"), not for the connected session.",
                          "Nothing to report here; call keel_session_next.")
    order = dict(waiting.get("order") or {})
    if order.get("kind") not in want:
        tool = "keel_session_plan" if order.get("kind") == "plan" else "keel_session_done"
        raise EngineError(409, f"This flow waits for a {order.get('kind')} report, not this one.", f"Use {tool}.")
    h = hub(engine)
    w = h.waits.get(tid)
    if w and w.claimed and w.claimed != s.id:
        other = h.sessions.get(w.claimed)
        if other and sessions.now() - other.seen <= sessions.CONNECTED_S:
            raise EngineError(409, f"Another connected session ({other.client}) took this work order.",
                              "Call keel_session_next: it hands out the work orders no other session took.")
    return s, w, {**waiting, "order": order}


async def todo(engine, tid: str, sid: str, raw, secret: str | None = None) -> dict:
    s, _w, waiting = await _waiting_for(engine, tid, sid, ("plan", "build", "fix"), secret)
    try:
        items = sessions.todos_of(raw)
    except ValueError as exc:
        raise EngineError(400, str(exc)) from exc
    hub(engine).todos[tid] = {"step": waiting.get("step"), "todos": items, "at": sessions.iso(sessions.now()),
                              "client": s.client}
    ctx = await engine._context(tid)
    ctx.emit("session.todo", step=waiting.get("step"), data={"client": s.client, "todos": items})
    return {"ok": True, "todos": items}


async def report(engine, tid: str, sid: str, kind: str, body: dict, secret: str | None = None) -> dict:
    """keel_session_plan (kind plan) or keel_session_done (kind done): checked here, then the waiting step resumes.
    #267 the only way a report reaches the flow: Engine.resume refuses one from outside (`via` is set only here).
    #322 a done report that names an agent work order (`order`) answers that agent call instead."""
    if kind == "done" and body.get("order"):
        from . import session_runner

        s = _session(engine, sid, secret)
        try:
            return session_runner.report(hub(engine), s.id, tid, str(body["order"]), {**body, "client": s.client})
        except ValueError as exc:
            raise EngineError(400, str(exc)) from exc
        except LookupError as exc:
            raise EngineError(404, str(exc), "Call keel_session_next: it lists the work orders that wait.") from exc
        except PermissionError as exc:
            raise EngineError(409, str(exc), "Call keel_session_next: it hands out your own work orders.") from exc
    want = ("plan",) if kind == "plan" else ("build", "fix")
    s, w, waiting = await _waiting_for(engine, tid, sid, want, secret)
    try:
        todos = sessions.todos_of(body.get("todos")) if body.get("todos") is not None else \
            (hub(engine).todos.get(tid) or {}).get("todos") or []
    except ValueError as exc:
        raise EngineError(400, str(exc)) from exc
    rep: dict = {"kind": kind, "client": s.client, "session": s.id, "todos": todos}
    if kind == "plan":
        plan = str(body.get("plan") or "").strip()
        if not plan:
            raise EngineError(400, "The plan is empty.", "Send the whole plan in Markdown, ending with PLAN: ready or PLAN: blocked <why>.")
        if not markers.parse(plan, ["PLAN"]).get("PLAN"):
            raise EngineError(400, "The plan does not end with its result line.",
                              "End the plan with one line: PLAN: ready, or PLAN: blocked <why>.")
        rep["plan"] = plan[:60_000]
    else:
        summary = str(body.get("summary") or "").strip()
        status = str(body.get("status") or "done").strip().lower()
        if status not in ("done", "blocked"):
            raise EngineError(400, f'status "{status}" is not done or blocked.')
        if not summary:
            raise EngineError(400, "The summary is empty.",
                              "Say in a few lines what you changed, the test command you ran and its result.")
        rep.update(summary=summary[:20_000], status=status)
    gone = bool(w and w.flagged)
    state = await engine.resume(tid, "approve", None, {"report": rep, **({"gone": True} if gone else {})},
                                question_id=waiting.get("id"), via={"session": s.id})
    hub(engine).todos.pop(tid, None)
    ended(engine, tid)
    return {"ok": True, "thread_id": tid, "status": state.get("status"), "step": waiting.get("step")}


# ------------------------------------------------------------------ the flow's view (Engine.state)

def view(engine, tid: str, project: str, data: dict, waiting: dict | None) -> dict:
    """What the Flow page shows of the connected session: who it is, the work order that waits, the live todo list,
    and what the session did so far."""
    h = hub(engine)
    at = sessions.now()
    w = h.waits.get(tid) if waiting and waiting.get("kind") == "session" else None
    s = (h.sessions.get(w.claimed) if w and w.claimed else None) or (h.of_project(project) or [None])[0]
    out: dict = {"runner": "session", "client": (s.client if s else data.get("session_client")) or None,
                 "session": s.view(at) if s else None, "connected": bool(s and at - s.seen <= sessions.CONNECTED_S),
                 "log": list(data.get("session_log") or [])[-40:],
                 "findings": list(data.get("session_findings") or [])[-sessions.TODO_MAX:]}
    live = h.todos.get(tid)
    if waiting and waiting.get("kind") == "session":
        order = dict(waiting.get("order") or {})
        out["order"] = order
        out["todos"] = (live or {}).get("todos") or []
        out["gone"] = is_gone(h, project, w, at)
        if w:
            out["waiting_since"] = sessions.iso(w.since)
    else:
        last = data.get("session_todos") or {}
        out["todos"] = last.get("todos") or []
    return out


def is_gone(h: sessions.Hub, project: str, w: sessions.Wait | None, at: float | None = None) -> bool:
    at = sessions.now() if at is None else at
    if not w:
        return False
    if w.flagged:
        return True
    return at - w.since >= sessions.GONE_S and not h.connected(project, within=sessions.GONE_S)


# ------------------------------------------------------------------ a session that is gone: the Inbox asks

async def check_gone(engine) -> list[str]:
    """Every step that waits for a session while none was seen for GONE_S: once per work order, a gate.waiting (the
    api puts the flow in the Inbox and notifies) whose answers are keep waiting, keel's harness, stop."""
    h = hub(engine)
    flagged = []
    at = sessions.now()
    for tid, w in list(h.waits.items()):
        if w.flagged or not is_gone(h, w.project, w, at):
            continue
        w.flagged = True
        flagged.append(tid)
        try:
            ctx = await engine._context(tid)
        except EngineError:
            continue
        mins = int((at - w.since) // 60)
        ctx.emit("session.gone", step=w.step, data={"kind": w.kind, "minutes": mins})
        ctx.emit("gate.waiting", step=w.step, data={
            "kind": "session", "title": GONE_TITLE, "detail": gone_detail(mins), "flow": ctx.workflow.flow,
            "step_name": w.order.get("step_name"), "phase": w.order.get("phase"),
            "summary": [f"✕ No connected session for {mins} minutes", "◆ Keep waiting, run this step on keel's harness, or stop"]})
    return flagged


GONE_TITLE = "The connected session is gone"


def gone_detail(mins: int) -> str:
    return (f"This step waits for the connected session, and no session was seen for {mins} minutes. Keep waiting (the "
            "work order stays for the session), run this one step on keel's harness (your API key, tokens are used), or "
            "stop the flow.")


async def watch(engine) -> None:
    while True:
        await asyncio.sleep(WATCH_EVERY)
        try:
            await check_gone(engine)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the watcher never stops for one bad flow
            log.warning("the connected-session watcher failed once", exc_info=True)
