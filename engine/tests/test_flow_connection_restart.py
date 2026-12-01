"""#267 the crash windows of one connection per flow, across a real engine restart (a second Engine on the same data):
a thread cut off while it started, and a person's switch whose step was left but not checkpointed yet."""

import json

from keel_engine.events import EventBus
from keel_engine.runtime import switches
from keel_engine.runtime.service import STARTING_LOST, Engine
from keel_engine.workflows.templates import get_template


def _body(repo):
    return {"project_id": "demo", "root": str(repo), "workflow": get_template("feature"), "title": "t",
            "models": {"default": {"provider": "fake", "mode": "api", "model": "fake"}},
            "settings": {"gates_mode": "every-ac", "cap_tokens": 0, "on_cap": "pause"}, "mcp": [], "skills": {}}


async def _status(eng, tid):
    return (await eng._row(tid))["status"]


async def test_a_thread_cut_off_while_it_started_starts_again_from_its_saved_first_input(tmp_path, monkeypatch, repo):
    monkeypatch.setattr("keel_engine.runtime.service.CONTINUE_GRACE", 3600)
    eng = Engine(EventBus(), tmp_path / "eng")
    await eng.open(resume_running=False)
    monkeypatch.setattr(eng, "_launch", lambda t, inp, cfg=None: None)      # keel stops before the first checkpoint
    tid = await eng.start_thread(_body(repo))
    lost = await eng.start_thread({**_body(repo), "title": "lost"})
    await eng.conn.execute("delete from keel_thread_starts where thread_id = ?", (lost,))   # cut off even earlier
    await eng.conn.commit()
    await eng.close()

    eng2 = Engine(EventBus(), tmp_path / "eng")
    await eng2.open(resume_running=True)
    try:
        assert {tid, lost} <= eng2.pending
        launched = []
        monkeypatch.setattr(eng2, "_launch", lambda t, inp, cfg=None: launched.append((t, inp)))
        await eng2.continue_after_restart(tid, None, str(repo))
        assert len(launched) == 1 and launched[0][0] == tid
        first = launched[0][1]
        assert isinstance(first, dict) and first.get("acs") is not None      # its initial state, not None
        await eng2.continue_after_restart(lost, None, str(repo))
        assert len(launched) == 1                                             # nothing to run: it says so
        row = await eng2._row(lost)
        assert row["status"] == "failed" and row["error"] == STARTING_LOST
    finally:
        await eng2.close()


async def test_a_child_cut_off_while_it_started_is_not_reused_by_its_parent(tmp_path, monkeypatch, repo):
    eng = Engine(EventBus(), tmp_path / "eng")
    await eng.open(resume_running=False)
    try:
        monkeypatch.setattr(eng, "_launch", lambda t, inp, cfg=None: None)
        parent = await eng.start_thread(_body(repo))
        link = {"thread_id": parent, "workflow": "feature", "step": "x", "key": "start_flow|x||0"}
        child = await eng.start_thread({**_body(repo), "parent": dict(link)})
        assert await eng.child_of(parent, link) == child                     # its first input is saved: it can run
        await eng.conn.execute("delete from keel_thread_starts where thread_id = ?", (child,))
        await eng.conn.commit()
        assert await eng.child_of(parent, link) is None                      # it cannot: the step starts another
        assert await _status(eng, child) == "failed"
    finally:
        await eng.close()


async def _switch_row(eng, tid, attempt, state, target):
    await eng.conn.execute("insert into keel_thread_switches values (?,?,?,?,?,?,?,?,?,?)",
                           (attempt, tid, "w", "plan", switches.SWITCH, json.dumps(target), "milad",
                            json.dumps({"decision": "approve", "payload": {}}), "2026-11-30T00:00:00Z", state))
    await eng.conn.commit()


async def test_a_switch_whose_step_was_left_but_not_checkpointed_survives_a_restart(tmp_path, monkeypatch, repo):
    """The step that used the switch closed it ('closing') and keel stopped before the checkpoint that leaves the step:
    the checkpoint still has the switch, so after the restart it is open and active again. One whose checkpoint was
    written (no switch in it) is closed and counts for nothing."""
    monkeypatch.setattr("keel_engine.runtime.service.CONTINUE_GRACE", 3600)
    target = {"kind": "api", "provider": "claude", "label": "Anthropic"}
    eng = Engine(EventBus(), tmp_path / "eng")
    await eng.open(resume_running=False)
    tid = await eng.start_thread(_body(repo))
    await eng.wait_idle(tid)
    graph = await eng._graph(tid)
    data = dict((await graph.aget_state(eng._cfg(tid))).values.get("data") or {})
    await graph.aupdate_state(eng._cfg(tid), {"data": {**data, "switch": {"attempt": "kept", "step": "plan", "to": target}}})
    await _switch_row(eng, tid, "kept", "closing", target)
    await _switch_row(eng, tid, "done", "closing", target)
    await eng.close()

    eng2 = Engine(EventBus(), tmp_path / "eng")
    await eng2.open(resume_running=True)
    try:
        assert (await switches.active(eng2, tid, "kept"))["to"]["provider"] == "claude"
        assert await switches.active(eng2, tid, "done") is None
        ctx = await eng2._context(tid)
        assert set(ctx.switch_active) == {"kept"} and ctx.switch_keys == {}     # active without its keys yet
        # the api sends its keys again: taken for the active one only
        await eng2.set_switch_keys(tid, {"kept": {"claude": "sk-ant", "codex": "sk-other"}, "done": {"claude": "x"}})
        assert ctx.switch_keys == {"kept": {"claude": "sk-ant"}}
        # a stop ends it for good
        await eng2.stop(tid)
        assert await switches.active(eng2, tid, "kept") is None and ctx.switch_active == {} and ctx.switch_keys == {}
    finally:
        await eng2.close()


async def test_the_saved_first_input_stays_until_a_checkpoint_is_really_there(tmp_path, monkeypatch, repo):
    eng = Engine(EventBus(), tmp_path / "eng")
    await eng.open(resume_running=False)
    try:
        monkeypatch.setattr(eng, "_launch", lambda t, inp, cfg=None: None)
        tid = await eng.start_thread(_body(repo))
        await eng._drop_start(tid)                                   # no checkpoint yet: it stays
        assert await eng._start_input(tid) is not None
        monkeypatch.undo()
        eng._launch(tid, await eng._start_input(tid))                 # now it runs and checkpoints
        await eng.wait_idle(tid)
        assert await eng._has_checkpoint(tid) and await eng._start_input(tid) is None
    finally:
        await eng.close()


async def test_a_stop_after_a_restart_drops_the_saved_answer_and_nothing_runs(tmp_path, monkeypatch, repo):
    monkeypatch.setattr("keel_engine.runtime.service.CONTINUE_GRACE", 3600)
    eng = Engine(EventBus(), tmp_path / "eng")
    await eng.open(resume_running=False)
    tid = await eng.start_thread(_body(repo))
    await eng.wait_idle(tid)
    await eng.close()
    eng2 = Engine(EventBus(), tmp_path / "eng")
    await eng2.open(resume_running=True)
    try:
        eng2.pending.add(tid)
        eng2.pending_resume[tid] = {"decision": "approve", "why": "", "payload": {}, "asked": "q", "attempt": "a1"}
        launched = []
        monkeypatch.setattr(eng2, "_launch", lambda t, inp, cfg=None: launched.append(t))
        await eng2.stop(tid)
        assert tid not in eng2.pending and tid not in eng2.pending_resume
        await eng2.continue_after_restart(tid, None, str(repo))
        assert launched == [] and await _status(eng2, tid) == "stopped"
    finally:
        await eng2.close()


async def test_a_busy_database_at_a_status_write_is_waited_out(tmp_path, monkeypatch, repo):
    import sqlite3

    eng = Engine(EventBus(), tmp_path / "eng")
    await eng.open(resume_running=False)
    try:
        monkeypatch.setattr(eng, "_launch", lambda t, inp, cfg=None: None)
        tid = await eng.start_thread(_body(repo))
        real = eng.conn.execute
        busy = {"n": 2}

        def execute(sql, *a, **k):
            if sql.startswith("update keel_threads") and busy["n"]:
                busy["n"] -= 1
                raise sqlite3.OperationalError("database is locked")
            return real(sql, *a, **k)
        monkeypatch.setattr(eng.conn, "execute", execute)
        await eng._set_status(tid, "waiting")                        # two "locked" answers, then it is written
        assert busy["n"] == 0 and await _status(eng, tid) == "waiting"
    finally:
        await eng.close()


async def test_a_local_connection_is_one_server_never_all_of_them(tmp_path, repo):
    from keel_engine.models import connection as conn

    two = json.dumps({"enabled": True, "endpoints": [{"name": "gpu-box", "kind": "ollama", "url": "http://a"},
                                                      {"name": "laptop", "kind": "ollama", "url": "http://b"}]})
    assert "local" not in conn.dispatch_keys({"kind": "api", "provider": "local"}, {"local": two})
    one = json.loads(conn.dispatch_keys({"kind": "api", "provider": "local", "endpoint": "laptop"}, {"local": two})["local"])
    assert [e["name"] for e in one["endpoints"]] == ["laptop"]
    eng = Engine(EventBus(), tmp_path / "eng")
    await eng.open(resume_running=False)
    try:
        body = {**_body(repo), "connection": "local", "keys": {"local": two},
                "models": {"default": {"provider": "local", "mode": "api", "model": "qwen3"}}}
        try:
            await eng.start_thread(body)
            raise AssertionError("a local start naming no server among two must be refused")
        except Exception as exc:  # noqa: BLE001
            assert "name the local model server" in str(exc), exc
    finally:
        await eng.close()
