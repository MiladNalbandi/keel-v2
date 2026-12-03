"""0.29 the connected-session MCP tools (mcp_session.py) against the real engine: keel's MCP server, as a person's own
Claude Code or OpenCode starts it (`keel2 mcp --write`), talks over HTTP to the engine's /sessions routes (the api's
/api/sessions/* pass through to them; this transport does it here). The flow is real; the session's work is the test."""

import json

import httpx
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import Implementation

from conftest import start, wait
from test_flows_base import answers
from keel_engine import mcp_server

PLAN = "## Goal\nShow the owner's name.\n## Acceptance criteria\n1. The page shows it.\nPLAN: ready"


class ToEngine:
    """keel's api for the MCP server: the project list and a start of its own, every /api/sessions* to the engine."""

    def __init__(self, client, repo):
        self.client, self.repo = client, repo
        self.starts: list[dict] = []
        self.seen: list[tuple[str, str, dict]] = []
        self.agent_work = None          # #325 the project's setting (None: an older api without it)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        body = json.loads(req.content) if req.content else None
        self.seen.append((req.method, path, dict(req.headers)))
        if path == "/api/projects":
            return httpx.Response(200, json=[{"id": "demo", "name": "demo", "root": str(self.repo)}])
        if path == "/api/projects/demo/settings" and req.method == "GET":
            eff = {"agent_work": self.agent_work} if self.agent_work else {}
            return httpx.Response(200, json={"effective": eff, "own": {}})
        if path == "/api/projects/demo/workflows":
            return httpx.Response(200, json=[{"id": "harness"}, {"id": "feature"}, {"id": "review"}])
        if path == "/api/projects/demo/flows" and req.method == "POST":
            self.starts.append(body)
            return httpx.Response(200, json={"thread_id": "t-9", "status": "running", "workflow_id": body["workflow_id"]})
        if path.startswith("/api/sessions"):
            # as api-py's engine_parts: the caller's headers go on, its credentials do not (#267 X-Keel-Session does)
            fwd = {k: v for k, v in req.headers.items() if k.lower() == "x-keel-session"}
            r = self.client.request(req.method, path[len("/api"):], params=dict(req.url.params), json=body, headers=fwd)
            return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})
        return httpx.Response(404, json={"error": f"no route {path}"})


@pytest.fixture
def keel(client, repo, monkeypatch):
    monkeypatch.setenv("KEEL_PROJECT", "demo")
    monkeypatch.delenv("KEEL_CLIENT_CWD", raising=False)
    t = ToEngine(client, repo)
    api = mcp_server.KeelApi("http://keel.test", transport=httpx.MockTransport(t))
    t.srv = mcp_server.build_server(level="write", api=api)
    return t


@pytest.fixture
def no_model(monkeypatch):
    return answers(monkeypatch, {"harness-planner": lambda r: PLAN, "harness-builder": lambda r: "keel's harness built it"})


async def call(keel, *steps: tuple[str, dict]) -> list[str]:
    """Tool calls in ONE client session (one MCP server process keeps its session id), as Claude Code would."""
    out = []
    async with create_connected_server_and_client_session(keel.srv, client_info=Implementation(name="claude-code", version="2.1")) as s:
        for name, args in steps:
            res = await s.call_tool(name, args)
            assert not res.isError, res
            out.append(res.content[0].text)
    return out


def session_flow(client, repo, sid):
    """#267 a session flow is bound to one session: here the MCP server's own (its id comes from its secret)."""
    tid = start(client, repo, workflow="harness", title="Show the owner name", data={"runner": "session", "session": sid},
                models={"default": {"provider": "fake", "mode": "api", "model": "fake"}})
    return tid, wait(client, tid)


def the_session(client) -> str:
    return client.get("/sessions", params={"project": "demo"}).json()["connected"]["id"]


async def test_open_says_how_it_works_and_registers_the_client_by_its_name(keel, client):
    opened, = await call(keel, ("keel_session_open", {}))
    assert "keel_session_next" in opened and "Never commit, push" in opened and "No work order waits yet" in opened
    got = client.get("/sessions", params={"project": "demo"}).json()
    assert got["connected"]["client"] == "claude-code"
    # a write: the audit headers say the MCP client and the tool
    method, path, headers = next(x for x in keel.seen if x[1] == "/api/sessions/open")
    assert headers.get("x-keel-via") == "mcp" and headers.get("x-keel-tool") == "keel_session_open"


async def test_a_session_plans_through_the_tools_and_the_flow_reaches_the_plan_gate(keel, client, repo, no_model):
    await call(keel, ("keel_session_open", {}))
    tid, s = session_flow(client, repo, the_session(client))
    assert s["waiting"]["kind"] == "session"
    order, todo, bad, ok, again = await call(
        keel,
        ("keel_session_next", {"wait": 0}),
        ("keel_session_todo", {"flow": tid, "todos": [{"text": "Read the pet page", "status": "done"},
                                                      {"text": "Write the plan", "status": "in_progress"}]}),
        ("keel_session_plan", {"flow": tid, "plan": "## Goal\nShow it."}),
        ("keel_session_plan", {"flow": tid, "plan": PLAN, "todos": [{"text": "Write the plan", "status": "done"}]}),
        ("keel_session_next", {"wait": 0}),
    )
    assert order.startswith("# Work order: keel → session: plan this") and tid in order
    assert f'keel_session_plan(flow="{tid}"' in order and "Never commit or push" in order
    assert "Instructions (what keel's own harness agent gets for this step)" in order
    assert todo == "keel shows your list: 1 of 2 done."
    assert bad.startswith("keel: ") and "PLAN: ready" in bad          # refused, with why
    assert ok.startswith("keel has the plan")
    assert again.startswith("Nothing yet")
    s = wait(client, tid)
    assert s["waiting"]["step"] == "plan_gate" and no_model == [], s


async def test_a_report_with_nothing_waiting_is_refused_in_plain_words(keel, client, repo, no_model):
    await call(keel, ("keel_session_open", {}))
    tid, _s = session_flow(client, repo, the_session(client))
    await call(keel, ("keel_session_next", {"wait": 0}), ("keel_session_plan", {"flow": tid, "plan": PLAN}))
    wait(client, tid)
    done, = await call(keel, ("keel_session_done", {"flow": tid, "summary": "Built it."}))
    assert done.startswith("keel: ") and "waits for the person" in done


async def test_next_opens_the_session_by_itself_and_again_after_a_keel_restart(keel, client, repo, no_model):
    first, = await call(keel, ("keel_session_next", {"wait": 0}))
    assert first.startswith("Nothing yet")
    sid = the_session(client)
    client.app.state.engine.sessions.sessions.clear()           # keel restarted: it forgot every session
    again, = await call(keel, ("keel_session_next", {"wait": 0}))  # it opens again by itself
    assert again.startswith("Nothing yet") and the_session(client) == sid   # the same id: it comes from the secret
    tid, _s = session_flow(client, repo, sid)
    order, = await call(keel, ("keel_session_next", {"wait": 0}))
    assert tid in order
    assert len(client.get("/sessions", params={"project": "demo"}).json()["sessions"]) == 1


async def test_start_flow_with_engine_session_needs_a_connected_session(keel, client):
    refused, = await call(keel, ("keel_start_flow", {"type": "feature", "request": "Show each owner's name on the pet page",
                                                     "engine": "session"}))
    assert "no session is connected" in refused and keel.starts == []
    _open, started = await call(keel, ("keel_session_open", {}),
                                ("keel_start_flow", {"type": "feature", "request": "Show each owner's name on the pet page",
                                                     "engine": "session"}))
    body = keel.starts[-1]
    # #322 the flow asked for runs on the session itself (every agent step a work order), not the harness flow
    assert body["workflow_id"] == "feature" and body["options"]["runner"] == "session"
    assert "intent" not in body["options"] and body["options"]["session_client"] == "claude-code"
    assert body["connection"].startswith("session:") and "keel_session_next" in started and "sub-agent" in started
    _o, harness = await call(keel, ("keel_session_open", {}),
                             ("keel_start_flow", {"type": "harness", "request": "x", "engine": "session"}))
    assert keel.starts[-1]["workflow_id"] == "harness" and keel.starts[-1]["options"]["runner"] == "session", harness
    _o, named = await call(keel, ("keel_session_open", {}),
                           ("keel_start_flow", {"type": "feature", "request": "x", "connection": "session"}))
    assert keel.starts[-1]["workflow_id"] == "feature" and keel.starts[-1]["connection"].startswith("session:"), named


def test_the_work_order_text_names_the_plan_notes_and_failure():
    from keel_engine import mcp_session

    text = mcp_session.order_text({"kind": "fix", "flow": "t1", "title": "Owner name", "step": "build", "root": "/w/demo",
                                   "branch": "keel/owner", "instructions": "Build the plan.", "plan": "## Goal\nX",
                                   "failure": "E assert 2 == 3"})
    assert "keel → session: fix the failing tests" in text and "keel_session_done(flow=\"t1\"" in text
    assert "## The approved plan" in text and "E assert 2 == 3" in text and "(branch keel/owner)" in text
    assert "Nothing yet" in mcp_session.nothing_yet(240)
    held = mcp_session.nothing_yet(60, [{"id": "t1:aa", "agent": "explorer"}])
    assert "explorer (order t1:aa)" in held and "Do not start them again" in held and "again=true" in held


def test_agent_work_orders_come_together_and_name_their_sub_agent():
    """#322 an agent order: its role, instructions, read-only line and the report call with its order id; several
    orders at once say to run their sub-agents side by side."""
    from keel_engine import mcp_session

    a = {"kind": "agent", "id": "t1:aa", "flow": "t1", "title": "Owner", "project": "demo", "step_name": "Explore",
         "agent": "explorer", "index": 0, "phase": "triage", "root": "/w/demo", "read_only": True,
         "role": "You are keel's explorer.", "instructions": "Find where owners are shown."}
    text = mcp_session.order_text(a)
    assert "run the agent explorer" in text and "READ ONLY" in text and "Task tool" in text
    assert 'keel_session_done(flow="t1", order="t1:aa"' in text
    assert "## Role" in text and "You are keel's explorer." in text and "Find where owners are shown." in text
    both = mcp_session.orders_text([a, {**a, "id": "t1:bb", "index": 1, "read_only": False, "phase": "impl"}])
    assert both.startswith("# 2 work orders") and "side by side" in both and 'order="t1:bb"' in both and "(copy 2)" in both


async def test_a_connected_agent_s_work_runs_in_its_own_session_by_default(keel, client):
    """#325 no engine, no connection: the project's setting (default here) runs the flow in this agent's own session;
    the agent becomes keel's session by itself (no keel_session_open first)."""
    started, = await call(keel, ("keel_start_flow", {"type": "feature", "request": "Show each owner's name"}))
    body = keel.starts[-1]
    assert body["workflow_id"] == "feature" and body["options"]["runner"] == "session", started
    assert body["connection"].startswith("session:") and "Runs here, in your own session" in started
    assert len(client.get("/sessions", params={"project": "demo"}).json()["sessions"]) == 1


async def test_run_keel_or_the_setting_keel_leaves_the_flow_on_the_project_connection(keel, client):
    _r, = await call(keel, ("keel_start_flow", {"type": "feature", "request": "x", "run": "keel"}))
    assert "runner" not in (keel.starts[-1].get("options") or {}) and "connection" not in keel.starts[-1]
    assert client.get("/sessions", params={"project": "demo"}).json()["sessions"] == []   # no session opened
    keel.agent_work = "keel"
    _r, = await call(keel, ("keel_start_flow", {"type": "feature", "request": "x"}))
    assert "runner" not in (keel.starts[-1].get("options") or {})
    _r, here = await call(keel, ("keel_session_open", {}), ("keel_start_flow", {"type": "feature", "request": "x", "run": "here"}))
    assert keel.starts[-1]["options"]["runner"] == "session", here


async def test_engine_harness_still_means_keel_s_harness(keel):
    _r, = await call(keel, ("keel_start_flow", {"type": "feature", "request": "x", "engine": "harness"}))
    assert keel.starts[-1]["workflow_id"] == "harness" and keel.starts[-1]["options"].get("runner") != "session"
