"""#267 one connection per flow (docs/plans/flow-connection.md): every model call of a flow runs on the connection the
person picked at the start, never on another one and never on the fake model by itself; a connection that is not there
stops the call with a clear question; a flow on a connected session is bound to that one session, and only a person may
send one of its steps (or its goldfish review) to an API connection.

Real flows, the model API scripted (scripted_model.py): each test asserts what the runner really received."""
import json

import pytest

from conftest import decide, start, wait
from scripted_model import scripted
from keel_engine.models import connection as conn
from keel_engine.workflows.templates import get_template
from keel_engine.runtime import sessions, switches, thread_models

CLAUDE = {"provider": "claude", "mode": "api", "model": "sonnet"}
OPUS = {"provider": "claude", "mode": "api", "model": "opus"}
GPT = {"provider": "codex", "mode": "api", "model": "gpt-5.5"}
QWEN = {"provider": "local", "mode": "api", "model": "gpu/qwen3"}
LOCAL_CFG = json.dumps({"endpoints": [{"name": "gpu", "url": "http://gpu:11434", "kind": "ollama"},
                                      {"name": "laptop", "url": "http://laptop:11434", "kind": "ollama"}]})
PLAN = "## Goal\nShow the owner's name.\n## Acceptance criteria\n1. The page shows it.\nPLAN: ready"
READY = [{"kind": "api", "provider": "claude", "model": CLAUDE}]


def runs_of(sm):
    return [(r.agent, r.model["provider"], r.model.get("model"), r.key, sorted(k for k in (r.keys or {}) if k in conn.KEY_NAMES))
            for r in sm.runs]


# ------------------------------------------------------------------ the rules (models/connection.py)


def test_same_ready_and_the_keys_of_one_call():
    c = conn.parse("claude", {"default": CLAUDE})
    assert c["model"]["model"] == "sonnet" and c["label"] == "Anthropic · sonnet"
    assert conn.same(c, OPUS) and not conn.same(c, GPT)
    assert conn.ready(c, {}) is not None and "no API key for Anthropic" in conn.ready(c, {})
    assert conn.ready(c, {"claude": "k"}) is None
    keys = conn.dispatch_keys(c, {"claude": "k", "codex": "o", "local": LOCAL_CFG, "plugin_x": "p"})
    assert keys == {"claude": "k", "plugin_x": "p"}            # no other provider's login, plugins' keys stay
    # Copilot without a token: the machine login the api tested counts
    cp = conn.parse({"kind": "api", "provider": "copilot", "model": {"provider": "copilot", "model": "gpt-5"}})
    assert conn.ready(cp, {}) and conn.ready(cp, {"copilot_login": "machine"}) is None
    # a local connection is ONE server
    lc = conn.parse("local:gpu", {"default": QWEN})
    assert conn.same(lc, QWEN) and not conn.same(lc, {"provider": "local", "model": "laptop/qwen3"})
    only = json.loads(conn.dispatch_keys(lc, {"local": LOCAL_CFG})["local"])
    assert [e["name"] for e in only["endpoints"]] == ["gpu"]
    assert "called gpu" in conn.ready(lc, {"local": json.dumps({"endpoints": [{"name": "laptop", "url": "http://l"}]})})
    # a bare local id names the only server there is, once, at the start
    one = json.dumps({"endpoints": [{"name": "gpu", "url": "http://gpu"}]})
    assert conn.canonical_local({"provider": "local", "model": "qwen3"}, {"local": one})["model"] == "gpu/qwen3"
    with pytest.raises(conn.BadConnection):
        conn.parse({"kind": "legacy"})


def test_pin_never_gives_the_fake_model_or_another_connection():
    c = conn.parse("claude", {"default": CLAUDE})
    assert thread_models.pin(c, OPUS) == (OPUS, None)                       # its own Opus stays
    got, was = thread_models.pin(c, GPT)
    assert got["provider"] == "claude" and was == "OpenAI · gpt-5.5"
    assert thread_models.pin(c, None)[0]["provider"] == "claude"            # none: the connection's, never fake
    assert thread_models.pin(conn.LEGACY, GPT) == (GPT, None)               # a flow from before #267: as it was
    s = conn.parse("session:abc")
    assert thread_models.pin(s, GPT) == (None, None)                        # keel's agent has no model on a session
    to = conn.parse("claude", {"default": CLAUDE})
    assert thread_models.pin(s, GPT, {"to": to})[0]["provider"] == "claude"  # a person's switch for this step


# ------------------------------------------------------------------ flows on an API connection


def test_every_step_runs_on_the_picked_connection_with_its_key_only(client, repo, monkeypatch):
    sm = scripted(monkeypatch, "- **AC-1** [API] A player's rank is shown next to their best score")
    models = {"default": CLAUDE, "explorer": GPT, "test-author": QWEN}
    tid = start(client, repo, models=models, connection="claude",
                keys={"claude": "sk-ant", "codex": "sk-openai", "local": LOCAL_CFG})
    s = wait(client, tid)
    assert s["waiting"]["step"] == "spec_gate", s
    assert sm.runs and {p for _a, p, _m, _k, _ks in runs_of(sm)} == {"claude"}
    assert all(k == "sk-ant" and ks == ["claude"] for _a, _p, _m, k, ks in runs_of(sm))
    assert s["connection"]["label"] == "Anthropic · sonnet" and s["connection"]["name"] == "claude"
    table = client.get(f"/threads/{tid}/models").json()
    explore = [x for x in table["steps"] if x["agent"] == "explorer"]
    assert explore and all(x["model"]["provider"] == "claude" and x["pinned_from"] == "OpenAI · gpt-5.5" for x in explore)
    # a pick of another connection's model for this flow is refused
    r = client.post(f"/threads/{tid}/models", json={"agent": "explorer", "model": GPT})
    assert r.status_code == 400 and "runs on Anthropic" in r.json()["error"]
    assert client.post(f"/threads/{tid}/models", json={"agent": "explorer", "model": OPUS}).status_code == 200


def test_two_flows_at_once_each_stay_on_their_own(client, repo, monkeypatch):
    sm = scripted(monkeypatch, "- **AC-1** [API] A player's rank is shown next to their best score")
    a = start(client, repo, models={"default": CLAUDE, "explorer": GPT}, connection="claude", keys={"claude": "a", "codex": "o"})
    wait(client, a)
    n = len(sm.runs)
    b = start(client, repo, models={"default": CLAUDE, "explorer": GPT}, connection={"kind": "api", "provider": "codex", "model": GPT},
              keys={"claude": "a", "codex": "o"})
    wait(client, b)
    assert {r.model["provider"] for r in sm.runs[:n]} == {"claude"} and {r.model["provider"] for r in sm.runs[n:]} == {"codex"}
    assert {r.key for r in sm.runs[n:]} == {"o"}


def test_a_connection_that_is_not_there_stops_and_asks_even_in_auto_mode(client, repo, monkeypatch):
    sm = scripted(monkeypatch, "- **AC-1** [API] A player's rank is shown next to their best score")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    tid = start(client, repo, models={"default": CLAUDE, "explorer": GPT}, connection="claude", keys={"codex": "o"},
                settings={"gates_mode": "every-ac", "cap_tokens": 0, "on_cap": "pause", "run_mode": "auto"})
    s = wait(client, tid)
    w = s["waiting"]
    assert w["kind"] == "connection" and "not connected" in w["title"] and "no API key for Anthropic" in w["detail"], w
    assert sm.runs == []                                   # no call at all, and never OpenAI or the fake model
    # try again with the key: the step runs, on Anthropic
    s = decide(client, tid, payload={"choice": "retry", "question_id": w["id"]}, keys={"claude": "sk-ant", "codex": "o"})
    assert sm.runs and {r.model["provider"] for r in sm.runs} == {"claude"}, s


def test_keel_fake_is_decided_at_the_start_and_kept(client, repo, monkeypatch):
    # KEEL_FAKE=1 at a top-level start: the flow says it runs on the fake model
    tid = start(client, repo, models={"default": CLAUDE}, connection="claude")
    s = wait(client, tid)
    assert s["connection"]["provider"] == "fake" and s["connection"]["label"] == "Fake model (KEEL_FAKE=1)"
    assert s["connection"]["asked"]["provider"] == "claude"
    # a real flow keeps running real when the flag is set later (a restart under KEEL_FAKE)
    sm = scripted(monkeypatch, "- **AC-1** [API] A player's rank is shown next to their best score")
    real = start(client, repo, models={"default": CLAUDE}, connection="claude", keys={"claude": "k"})
    s = wait(client, real)
    assert s["waiting"]["step"] == "spec_gate"
    n = len(sm.runs)
    monkeypatch.setenv("KEEL_FAKE", "1")
    decide(client, real, "reject", why="Say how the rank is computed.")
    assert len(sm.runs) > n and {r.model["provider"] for r in sm.runs[n:]} == {"claude"}


def test_a_start_names_a_connection_or_gets_its_default(client, repo, monkeypatch):
    monkeypatch.setenv("KEEL_FAKE", "0")
    tid = start(client, repo, models={"default": CLAUDE})                          # derived: the default's provider
    assert wait(client, tid)["connection"]["name"] == "claude"
    body = {"project_id": "demo", "root": str(repo), "workflow": get_template("feature").model_dump(), "title": "t",
            "models": {}, "settings": {}, "mcp": [], "skills": {}}
    r = client.post("/threads", json=body)
    assert r.status_code == 400 and "no connection" in r.json()["error"]
    r = client.post("/threads", json={**body, "models": {"default": CLAUDE}, "connection": {"kind": "legacy"}})
    assert r.status_code == 400


# ------------------------------------------------------------------ a flow bound to one connected session


def open_session(client, name="claude-code", secret=None):
    body = {"project": "demo", "client": name, "folder": "/work/demo", **({"secret": secret} if secret else {})}
    r = client.post("/sessions/open", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def nxt(client, sid, secret):
    r = client.post(f"/sessions/{sid}/next", headers={"X-Keel-Session": secret})
    assert r.status_code == 200, r.text
    return r.json()["order"]


A, B = "a" * 64, "b" * 64


@pytest.fixture
def two_sessions(client):
    return open_session(client, "claude-code", A), open_session(client, "opencode", B)


def bound_flow(client, repo, sid, **kw):
    tid = start(client, repo, workflow="harness", title="Show the owner name", models={"default": CLAUDE},
                connection=f"session:{sid}", ready_connections=READY, **kw)
    return tid, wait(client, tid)


def test_a_session_proves_who_it_is_and_gets_only_its_own_flows(client, repo, two_sessions):
    a, b = two_sessions
    assert a == sessions.id_of(A) and a != b
    tid, s = bound_flow(client, repo, a)
    assert s["waiting"]["kind"] == "session" and s["connection"]["label"].startswith("Connected session · claude-code")
    assert nxt(client, b, B) is None                                   # B never gets A's work order
    assert nxt(client, a, A)["kind"] == "plan"
    # B cannot act as A: not with A's id, not with its own secret on A's flow
    assert client.post(f"/sessions/{a}/next").status_code == 401
    assert client.post(f"/sessions/{a}/next", headers={"X-Keel-Session": B}).status_code == 403
    r = client.post(f"/sessions/flows/{tid}/plan", json={"session": b, "plan": PLAN}, headers={"X-Keel-Session": B})
    assert r.status_code == 409 and "not on this session" in r.json()["error"]
    r = client.post(f"/sessions/flows/{tid}/todo", json={"session": b, "todos": ["x"]}, headers={"X-Keel-Session": B})
    assert r.status_code == 409
    # a "report" through the ordinary resume is refused: reports come only through keel_session_plan / _done
    r = client.post(f"/threads/{tid}/resume", json={"decision": "approve", "payload": {"report": {"kind": "plan", "plan": PLAN}}})
    assert r.status_code == 400 and "keel_session_plan" in r.json()["error"]
    r = client.post(f"/sessions/flows/{tid}/plan", json={"session": a, "plan": PLAN}, headers={"X-Keel-Session": A})
    assert r.status_code == 200, r.text
    # the same MCP server opens again after a keel restart: the same session
    assert open_session(client, "claude-code", A) == a


def test_a_start_on_a_session_needs_that_session_connected(client, repo, two_sessions, monkeypatch):
    t = {"now": 1_800_000_000.0}
    monkeypatch.setattr(sessions, "now", lambda: t["now"])
    sid = open_session(client, "claude-code", "c" * 64)
    old = open_session(client, "old-mcp")                              # an older MCP server: no secret
    r = client.post("/threads", json=_harness_body(repo, f"session:{old}"))
    assert r.status_code == 409 and "older" in r.json()["error"]
    t["now"] += 600
    r = client.post("/threads", json=_harness_body(repo, f"session:{sid}"))
    assert r.status_code == 409 and "not connected" in r.json()["error"]


def _harness_body(repo, connection):
    return {"project_id": "demo", "root": str(repo), "workflow": get_template("harness").model_dump(), "title": "t",
            "models": {"default": CLAUDE}, "settings": {}, "mcp": [], "skills": {}, "connection": connection}


def test_only_a_person_sends_one_step_to_an_api_connection(client, repo, two_sessions, monkeypatch):
    sm = scripted(monkeypatch, PLAN)
    a, _b = two_sessions
    tid, s = bound_flow(client, repo, a, keys={"claude": "sk-ant"})
    w = s["waiting"]
    assert w["choices"] == ["wait", "switch", "move", "stop"] and w["person_choices"] == ["switch", "move"]
    assert [t["name"] for t in w["targets"]] == ["claude"]
    pick = {"choice": "switch", "switch_to": "claude", "wait": w["wait"], "question_id": w["id"]}
    r = client.post(f"/threads/{tid}/resume", json={"decision": "approve", "payload": pick})
    assert r.status_code == 403                                        # an MCP client or an agent: never
    r = client.post(f"/threads/{tid}/resume", json={"decision": "approve", "person": True, "payload": {**pick, "wait": "old:visit"}})
    assert r.status_code == 409                                        # an answer for another visit of the step
    r = client.post(f"/threads/{tid}/resume", json={"decision": "approve", "person": True, "payload": {**pick, "switch_to": "codex"}})
    assert r.status_code == 400                                        # a target the question did not offer
    s = decide(client, tid, person=True, payload=pick)
    assert [(x.agent, x.model["provider"]) for x in sm.runs] == [("harness-planner", "claude")]
    assert sm.runs[0].key == "sk-ant"
    assert "switch" not in s["connection"]                             # closed when the step was left
    log = s["session"]["log"]
    assert "Anthropic" in log[-1]["by"] and "you chose it" in log[-1]["summary"]
    # the next step goes back to the session
    s = decide(client, tid, payload={"choice": "approve"})
    assert s["waiting"]["kind"] == "session" and s["waiting"]["step"] == "build", s
    assert len(sm.runs) == 1


def test_a_switchs_key_comes_with_the_persons_answer_and_stays_with_that_approval_only(client, repo, two_sessions, monkeypatch):
    sm = scripted(monkeypatch, PLAN)
    a, _b = two_sessions
    tid, s = bound_flow(client, repo, a)                                 # a session flow: no provider key of its own
    engine = client.app.state.engine
    ctx = client.portal.call(engine._context, tid)
    w = s["waiting"]
    pick = {"choice": "switch", "switch_to": "claude", "wait": w["wait"], "question_id": w["id"]}
    # a refused answer drops the key it brought: nothing is saved, nothing kept
    r = client.post(f"/threads/{tid}/resume", json={"decision": "approve", "person": True, "target_keys": {"claude": "sk-ant-t"},
                                                    "payload": {**pick, "wait": "old:visit"}})
    assert r.status_code == 409
    assert "claude" not in ctx.keys and ctx.switch_keys == {}
    assert client.portal.call(switches.open_of, engine, tid) is None
    # keys for an approval that is not this flow's (or not active) are not taken
    client.portal.call(engine.set_switch_keys, tid, {"made-up": {"claude": "sk-ant-x"}})
    assert ctx.switch_keys == {}
    s = decide(client, tid, person=True, target_keys={"claude": "sk-ant-t"}, payload=pick)
    assert [(x.agent, x.model["provider"], x.key) for x in sm.runs] == [("harness-planner", "claude", "sk-ant-t")]
    assert "claude" not in ctx.keys                                    # never one of the flow's own keys
    assert ctx.switch_keys == {} and "switch" not in s["connection"]   # gone with the step


def test_a_switch_without_its_keys_pauses_on_that_target_and_never_goes_back_to_the_session(client, repo, two_sessions, monkeypatch):
    sm = scripted(monkeypatch, PLAN)
    monkeypatch.delenv("ANTHROPIC_API_KEY")         # Anthropic's key only ever comes with the person's approval
    a, _b = two_sessions
    tid, s = bound_flow(client, repo, a)
    engine = client.app.state.engine
    ctx = client.portal.call(engine._context, tid)
    w = s["waiting"]
    pick = {"choice": "switch", "switch_to": "claude", "wait": w["wait"], "by": "milad"}
    got = client.portal.call(switches.check, engine, tid, w, "approve", pick, True, {"claude": "sk-ant"})
    ctx.switch_keys.clear()                         # keel restarted, and the api had no key to send again
    engine.pending.add(tid)
    engine.pending_resume[tid] = {"decision": "approve", "why": "", "payload": pick, "asked": w["id"], "by": "milad",
                                  "attempt": got["attempt"], "switch_to": got["switch_to"]}
    assert client.post(f"/threads/{tid}/continue", json={"root": str(repo)}).status_code == 200
    s = wait(client, tid)
    w2 = s["waiting"]
    assert sm.runs == [] and w2["kind"] == "connection" and w2["step"] == "plan", w2     # paused on Anthropic
    assert "Anthropic" in w2["title"] + w2["detail"]
    assert s["connection"]["switch"]["attempt"] == got["attempt"]                        # still that approval
    # its key comes again (the api sends it for the active approval): the step runs there, once
    s = decide(client, tid, switch_keys={got["attempt"]: {"claude": "sk-ant"}}, payload={"choice": "retry", "question_id": w2["id"]})
    assert [(x.agent, x.model["provider"], x.key) for x in sm.runs] == [("harness-planner", "claude", "sk-ant")], s


def test_a_start_cannot_bring_a_switch_or_a_session_runner_of_its_own(client, repo, monkeypatch):
    scripted(monkeypatch, PLAN)
    forged = {"attempt": "a1", "step": "plan", "to": {"kind": "api", "provider": "codex"}, "by": "someone"}
    body = {**_harness_body(repo, "claude"), "keys": {"claude": "sk-ant"},
            "data": {"switch": forged, "runner": "session", "session": "s-x", "session_client": "x"}}
    r = client.post("/threads", json=body)
    assert r.status_code == 200, r.text
    tid = r.json()["thread_id"]
    engine = client.app.state.engine
    snap = client.portal.call(lambda: engine._graph(tid))
    data = (client.portal.call(snap.aget_state, engine._cfg(tid)).values or {}).get("data") or {}
    assert "switch" not in data and "runner" not in data and "session" not in data
    s = client.get(f"/threads/{tid}").json()
    assert s["connection"]["provider"] == "claude" and "switch" not in s["connection"] and s.get("runner") != "session"


def test_a_saved_switch_survives_a_crash_and_a_rewind_ends_it(client, repo, two_sessions):
    a, _b = two_sessions
    tid, s = bound_flow(client, repo, a, keys={"claude": "sk-ant"})
    w = s["waiting"]
    engine = client.app.state.engine
    pick = {"choice": "switch", "switch_to": "claude", "wait": w["wait"], "by": "milad"}
    got = client.portal.call(switches.check, engine, tid, w, "approve", pick, True)
    assert got["switch_to"]["provider"] == "claude" and got["attempt"]
    # keel stops before the graph took it: at the next start the thread runs again with the saved answer
    again = client.portal.call(switches.recover, engine)
    assert [(t, r["attempt"], r["payload"]["switch_to"]) for t, r in again] == [(tid, got["attempt"], "claude")]
    assert client.get(f"/threads/{tid}").json()["connection"]["switch"]["attempt"] == got["attempt"]
    client.portal.call(switches.rewound, engine, tid)
    assert client.portal.call(switches.recover, engine) == []
    assert "switch" not in client.get(f"/threads/{tid}").json()["connection"]


def test_a_person_moves_the_flow_and_the_old_session_is_refused(client, repo, two_sessions):
    a, b = two_sessions
    tid, s = bound_flow(client, repo, a)
    w = s["waiting"]
    r = client.post(f"/threads/{tid}/resume", json={"decision": "approve", "payload": {"choice": "move", "move_to": b,
                                                                                     "wait": w["wait"]}})
    assert r.status_code == 403
    s = decide(client, tid, person=True, payload={"choice": "move", "move_to": b, "wait": w["wait"], "question_id": w["id"]})
    assert s["connection"]["session"] == b and s["waiting"]["kind"] == "session"
    assert nxt(client, a, A) is None and nxt(client, b, B)["kind"] == "plan"
    r = client.post(f"/sessions/flows/{tid}/plan", json={"session": a, "plan": PLAN}, headers={"X-Keel-Session": A})
    assert r.status_code == 409


def test_a_goldfish_review_of_a_session_flow_waits_for_a_person_to_pick_its_connection(client, repo, two_sessions, monkeypatch):
    scripted(monkeypatch, "done")                    # the goldfish reviewers' model API (they run on Anthropic)
    a, _b = two_sessions
    tid, s = bound_flow(client, repo, a)                     # no Anthropic key of its own: it comes with the answer
    client.post(f"/sessions/flows/{tid}/plan", json={"session": a, "plan": PLAN}, headers={"X-Keel-Session": A})
    s = wait(client, tid)
    assert s["waiting"]["step"] == "plan_gate", s
    assert client.post(f"/threads/{tid}/mode", json={"mode": "auto"}).status_code == 200
    s = decide(client, tid, payload={"choice": "goldfish"})
    w = s["waiting"]
    assert w["step"] == "plan_goldfish" and w["kind"] == "connection" and w["person"] is True, w
    assert "goldfish review runs keel's own agents" in w["detail"] and not s.get("children")
    # auto mode did not answer it, MCP may not, and the plan gate's answer cannot be replayed into it
    r = client.post(f"/threads/{tid}/resume", json={"decision": "approve", "payload": {"choice": "switch", "switch_to": "claude",
                                                                                     "wait": w["wait"]}})
    assert r.status_code == 403
    assert client.post(f"/threads/{tid}/mode", json={"mode": "manual"}).status_code == 200   # the plan gate asks again
    s = decide(client, tid, person=True, payload={"choice": "cancel", "question_id": w["id"]})
    assert s["waiting"]["step"] == "plan_gate" and not s.get("children"), s
    s = decide(client, tid, payload={"choice": "goldfish"})
    w = s["waiting"]
    s = decide(client, tid, person=True, target_keys={"claude": "sk-ant"},
               payload={"choice": "switch", "switch_to": "claude", "wait": w["wait"], "question_id": w["id"]})
    kids = s.get("children") or []
    assert len(kids) == 1, s
    child = client.get(f"/threads/{kids[0]['thread_id']}").json()
    assert child["connection"]["provider"] == "claude" and child["workflow_id"] == "design-review"
    engine = client.app.state.engine
    assert set(engine.keys.get(kids[0]["thread_id"]) or {}) & set(conn.KEY_NAMES) == {"claude"}
    assert "claude" not in (engine.keys.get(tid) or {})                # the parent never got the key
    # a restart between the child's start and the step's checkpoint: the step finds that child, it starts no other
    link = json.loads(client.portal.call(engine._row, kids[0]["thread_id"])["body"])["parent"]
    assert link["key"].startswith("start_flow|plan_goldfish") and link["attempt"]
    assert client.portal.call(engine.child_of, tid, {"key": link["key"], "attempt": link["attempt"]}) == kids[0]["thread_id"]
    assert client.portal.call(engine.child_of, tid, {"key": link["key"], "attempt": "another-approval"}) is None
    # another goldfish review (a new visit, with its own approval) starts a fresh child; it never reuses the first
    s = wait(client, tid)
    if s["waiting"]["step"] != "plan_gate":
        s = decide(client, tid, person=True, payload={"choice": "approve", "question_id": s["waiting"]["id"]})
    assert s["waiting"]["step"] == "plan_gate", s
    s = decide(client, tid, payload={"choice": "goldfish"})
    w = s["waiting"]
    assert w["step"] == "plan_goldfish" and w["kind"] == "connection", w
    s = decide(client, tid, person=True, target_keys={"claude": "sk-ant"},
               payload={"choice": "switch", "switch_to": "claude", "wait": w["wait"], "question_id": w["id"]})
    kids2 = [k["thread_id"] for k in s.get("children") or []]
    assert len(kids2) == 2 and len(set(kids2)) == 2, (s["status"], s.get("waiting"), s.get("note"), s.get("children"))


# ------------------------------------------------------------------ MCP: keel_start_flow picks ONE named session


class _Api:
    def __init__(self, sessions_):
        self.s = sessions_

    def get(self, route, **params):
        return {"sessions": self.s}


def test_keel_start_flow_names_one_session_never_the_last_one_seen():
    from keel_engine.mcp_api import ApiError
    from keel_engine.mcp_server import _the_session

    one = {"id": "s1", "client": "claude-code", "connected": True, "bindable": True}
    two = {"id": "s2", "client": "opencode", "connected": True, "bindable": True}
    old = {"id": "s3", "client": "old", "connected": True, "bindable": False}
    assert _the_session(_Api([one, old]), "demo", None, None)["id"] == "s1"          # the only bindable one
    assert _the_session(_Api([one, two]), "demo", None, "s2")["id"] == "s2"          # this server's own session
    assert _the_session(_Api([one, two]), "demo", "session:s1", "s2")["id"] == "s1"  # named wins
    with pytest.raises(ApiError, match="name the one the flow runs on"):
        _the_session(_Api([one, two]), "demo", None, None)
    with pytest.raises(ApiError, match="not connected"):
        _the_session(_Api([one]), "demo", "session:s9", None)
