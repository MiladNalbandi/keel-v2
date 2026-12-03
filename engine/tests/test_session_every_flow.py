"""#322 every flow on the person's connected session (Claude Code, Copilot CLI, Codex, OpenCode): each agent step of
any flow (not only the harness flow's plan/build) is a work order the session runs as a sub-agent. keel calls no model,
hands out every order of a step at once (parallel agents), reads the reports as the agents' answers, and checks the
change after each report (its diff guard puts back what the phase does not allow). Real git repo, real flow; the
session stands in as HTTP calls to the engine's /sessions routes."""

import time

import pytest
from conftest import start, wait
from test_flows_base import answers
from test_session_flow import SECRETS, open_session, session_secrets  # noqa: F401 - the fixture: each call sends its secret

from keel_engine.runtime import session_runner, sessions
from keel_engine.workflows.model import Workflow

MODELS = {"default": {"provider": "fake", "mode": "api", "model": "fake"}}


def two_reviewers() -> Workflow:
    """A small flow: two reviewers side by side (review phase: read only), then a writer, then done."""
    return Workflow.model_validate({
        "id": "session-demo", "name": "session demo", "version": 1,
        "steps": [
            {"id": "look", "kind": "parallel", "name": "look at the code", "agent": "lens-reviewer", "phase": "review",
             "parallel": 2, "instructions": "Say what you see. End with VERDICT: ok."},
            {"id": "note", "kind": "agent", "name": "write a note", "agent": "implementer", "phase": "ac",
             "instructions": "Write NOTES.md."},
            {"id": "close", "kind": "code", "name": "done", "action": "close_flow", "then": "end", "phase": "close"},
        ]})


@pytest.fixture
def no_model(monkeypatch):
    """A test fails loudly if keel's own (fake) model ran an agent of a session flow."""
    return answers(monkeypatch, {"lens-reviewer": lambda r: "keel's model ran", "implementer": lambda r: "keel's model ran"})


def orders(client, sid, n, timeout=20):
    """keel_session_next until n agent orders wait (the step publishes them while the flow runs)."""
    deadline = time.time() + timeout
    got: list[dict] = []
    while True:
        r = client.post(f"/sessions/{sid}/next")
        assert r.status_code == 200, r.text
        got += [o for o in r.json()["orders"] if o.get("kind") == "agent"]      # each order goes out once
        if len(got) >= n or time.time() > deadline:
            return got
        time.sleep(0.05)


def done(client, sid, tid, order, summary, status="done"):
    return client.post(f"/sessions/flows/{tid}/done", json={"session": sid, "order": order, "summary": summary,
                                                            "status": status})


def test_every_agent_step_of_any_flow_is_a_work_order_for_the_session(client, repo, no_model):
    sid = open_session(client)
    tid = start(client, repo, workflow=two_reviewers(), title="Look around", request="Look at the pet page.",
                models=MODELS, data={"runner": "session", "session": sid})
    two = orders(client, sid, 2)
    assert len(two) == 2, two                                  # both reviewers at once: side by side
    assert {o["agent"] for o in two} == {"lens-reviewer"} and {o["index"] for o in two} == {0, 1}
    assert all(o["read_only"] and o["flow"] == tid and o["step_name"] == "look at the code" for o in two)
    assert "VERDICT: ok" in two[0]["instructions"] and two[0]["role"]          # the agent's role prompt goes along
    assert client.get(f"/threads/{tid}").json()["status"] == "running"        # no gate while the session works
    # each order goes out once: the next poll only names them; again=true hands them out again
    later = client.post(f"/sessions/{sid}/next").json()
    assert later["orders"] == [] and {p["id"] for p in later["pending"]} == {o["id"] for o in two}
    assert {o["id"] for o in client.post(f"/sessions/{sid}/next?again=true").json()["orders"]} == {o["id"] for o in two}
    # a report for an order that is not this flow's, or from another session, is refused
    other = open_session(client, "codex")
    assert done(client, other, tid, two[0]["id"], "x").status_code == 409
    assert done(client, sid, tid, "nope", "x").status_code == 404
    assert done(client, sid, tid, two[0]["id"], "").status_code == 400
    for o in two:
        assert done(client, sid, tid, o["id"], "I saw the pet page.\nVERDICT: ok").status_code == 200
    one = orders(client, sid, 1)
    assert [o["agent"] for o in one] == ["implementer"] and one[0]["read_only"] is False
    (repo / "NOTES.md").write_text("notes\n")
    assert done(client, sid, tid, one[0]["id"], "Wrote NOTES.md.").status_code == 200
    s = wait(client, tid)
    assert s["status"] == "done", s
    assert no_model == [] and s["usage"]["tokens_in"] == 0                     # keel's model never ran
    finished = [e["data"] for e in client.bus.of(tid, "agent.finished")]
    assert len(finished) == 3 and all(f["status"] == "done" for f in finished)


def test_a_change_the_phase_does_not_allow_is_put_back_after_the_report(client, repo, no_model):
    sid = open_session(client)
    tid = start(client, repo, workflow=two_reviewers(), title="Look around", request="Look.", models=MODELS,
                data={"runner": "session", "session": sid})
    two = orders(client, sid, 2)
    (repo / "README.md").write_text("changed by a reviewer\n")              # a review phase changes nothing
    before = (repo / "README.md").read_text()
    done(client, sid, tid, two[0]["id"], "VERDICT: ok")
    done(client, sid, tid, two[1]["id"], "VERDICT: ok")
    orders(client, sid, 1)                                                     # the flow went on to the writer
    assert (repo / "README.md").read_text() != before                          # put back
    texts = [e["data"].get("text") or "" for e in client.bus.of(tid, "agent.step")]
    assert any("keel put back README.md" in t for t in texts), texts
    client.post(f"/threads/{tid}/stop")


def test_a_gone_session_pauses_the_flow_on_its_connection(client, repo, no_model, monkeypatch):
    monkeypatch.setattr(session_runner, "WAKE", 0.05)
    sid = open_session(client)
    tid = start(client, repo, workflow=two_reviewers(), title="Look around", request="Look.", models=MODELS,
                data={"runner": "session", "session": sid})
    assert len(orders(client, sid, 2)) == 2
    real = sessions.now
    monkeypatch.setattr(sessions, "now", lambda: real() + sessions.GONE_S + 60)
    s = wait(client, tid)
    assert s["status"] == "waiting", s
    assert "not seen" in str(s["waiting"]) and s["usage"]["tokens_in"] == 0
    assert not sessions.active().tasks                                         # the orders are gone with it


def test_a_flow_on_a_session_runs_the_real_tests_even_with_fake_project_models(monkeypatch):
    """#326 a real run found every check "simulated" on a session flow: the project's models were all the fake one, so
    keel simulated the test runs although a real model (the session) changed the files. A session flow checks for real;
    a flow on the fake model still simulates, and the simulate_checks setting still wins."""
    from keel_engine.runtime.state import ThreadContext

    monkeypatch.delenv("KEEL_SIMULATE_CHECKS", raising=False)
    monkeypatch.delenv("KEEL_FAKE", raising=False)
    wf = two_reviewers()

    def ctx(conn, settings=None):
        return ThreadContext(thread_id="t", project_id="p", root="/tmp", workflow=wf, title="x", models=MODELS,
                             settings=settings or {}, connection=conn)

    session = {"kind": "session", "session": "s1", "client": "claude-code"}
    assert ctx(session).simulate_checks is False
    assert ctx({"kind": "api", "provider": "fake"}).simulate_checks is True
    assert ctx(session, {"simulate_checks": True}).simulate_checks is True
