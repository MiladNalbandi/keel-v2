"""#335 KeelBot on the person's own connected session (Claude Code, Copilot CLI, Codex, OpenCode), on their own plan.

The chat's model is {"provider": "session"}. Each turn is a work order for the session connected to the chat's project,
the same path as a flow's agent step (keel_engine/runtime/session_runner.py): the session takes it with
keel_session_next, runs it as a sub-agent with KeelBot's role, prompt and mode, and reports the answer with
keel_session_done(flow=<chat id>, order=<id>, summary=<the answer>). keel's checks after the turn stay as they are
(Ask: everything put back; Edit and Fix: Keep / Undo).

    the chat's turn ── resolve() ──► the session connected to the project now (the one the chat names first)
                                     none: NOT_CONNECTED, the turn ends with it; keel never switches model by itself

The sub-agent keeps no chat of its own: every order carries the conversation so far (helper._run's transcript).
keel never starts the session and never touches its login.
"""

from __future__ import annotations

from keel_engine.runtime import sessions

PROVIDER = "session"
NOT_CONNECTED = ("No agent session is connected to this project, so KeelBot cannot answer on your own plan now. "
                 "Connect your agent (in Claude Code with keel's MCP: keel_session_open), or pick another model for this "
                 "chat. keel does not switch to another model by itself.")
GONE = ("Your connected session stopped answering while KeelBot waited for it ({why}). Send the question again once it "
        "is back (keel_session_next), or pick another model for this chat.")


def is_session(model: dict | None) -> bool:
    return str((model or {}).get("provider") or "") == PROVIDER


def resolve(model: dict, project: str, hub: sessions.Hub | None = None) -> dict:
    """The turn's model on a connected session: the session the chat names while it is connected to this project, else
    the project's most recently seen connected session; "session" is "" when none is connected."""
    h = hub or sessions.active()
    want = str(model.get("session") or "")
    at = sessions.now()
    s = h.sessions.get(want) if want else None
    if not (s and s.project == project and at - s.seen <= sessions.CONNECTED_S):
        s = h.connected(project)
    return {**model, "provider": PROVIDER, "mode": PROVIDER,
            "model": s.client if s else str(model.get("model") or "connected session"),
            "session": s.id if s else "", "project": project}


__all__ = ["GONE", "is_session", "NOT_CONNECTED", "PROVIDER", "resolve"]
