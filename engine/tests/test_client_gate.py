"""#266 keel inside Claude Code: keel's mod asks keel-gate before each tool call (keel_gate_check), and keel answers
allow, ask or deny with the safety rules (as in Safety only: outside keel's flows there is no phase) and the call's
safety tier, writing a History line for each judged call. keel_client_view gives the mod the project's state as JSON."""

import asyncio
import json
import subprocess
from pathlib import Path

import httpx
import pytest

from keel_engine import mcp_client, mcp_server
from keel_engine.runtime import verdict_actions as va
from keel_engine.runtime.actions import ActionInput
from keel_engine.safety import client_gate, history
from keel_engine.safety.recorder import Recorder

AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"     # AWS's documented example key, split so no scanner reads it here


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "shop"
    (r / "src").mkdir(parents=True)
    (r / "src" / "app.py").write_text("print('hi')\n")
    (r / ".env").write_text("DB_PASSWORD=secret\n")
    (r / ".keel").mkdir()
    (r / ".keel" / "config.yml").write_text("version: 4\n")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    return r


def check(root, tool, **ti):
    return client_gate.check(str(root), tool, ti, str(root))


@pytest.mark.parametrize("command", ["rm -rf ~", "rm -rf /", "echo cm0gLXJmIH4= | base64 -d | sh", "psql -c 'DROP TABLE users'"])
def test_a_call_that_cannot_be_undone_is_refused(root, command):
    v = check(root, "Bash", command=command)
    assert v["decision"] == "deny" and v["tier"] == "T3", v
    assert v["judged"] and v["rules"] == "safety-only"


def test_t3_is_refused_even_where_no_rule_refused_it(root, monkeypatch):
    from keel_engine import hook
    from keel_engine.safety import Risk

    monkeypatch.setattr(hook, "decide", lambda *_a, **_k: None)
    monkeypatch.setattr(client_gate, "judge", lambda *_a, **_k: Risk(client_gate.Tier.T3, "It is gone for good.", "builtin.x", "Never."))
    v = check(root, "Read", file_path=str(root / "src" / "app.py"))
    assert v["decision"] == "deny" and v["tier"] == "T3" and v["rule"] == "builtin.x" and "never runs it" in v["reason"]


def test_a_hard_to_undo_call_asks_the_person(root):
    v = check(root, "Bash", command="git push origin main")
    assert v["decision"] == "ask" and v["tier"] == "T2", v
    assert v["reason"].startswith("keel-gate T2:")


@pytest.mark.parametrize("command", ["ls -la", "git status", "pytest -q"])
def test_an_everyday_command_passes_to_the_clients_own_rules(root, command):
    v = check(root, "Bash", command=command)
    assert v["decision"] == "allow", v


def test_the_safety_rules_keel_keeps_apply(root):
    assert check(root, "Read", file_path=str(root / ".env"))["decision"] == "deny"
    assert check(root, "Bash", command="git commit --no-verify -m x")["decision"] == "deny"
    assert check(root, "Bash", command="git push --force origin main")["decision"] == "deny"
    written = check(root, "Write", file_path=str(root / "src" / "keys.py"), content=f"KEY = '{AWS_KEY}'\n")
    assert written["decision"] == "deny", written


def test_no_phase_rules_outside_keels_flows(root):
    # a flow's phase would refuse a source edit in "red" or "spec"; a Claude Code session has no phase
    assert check(root, "Edit", file_path=str(root / "src" / "app.py"), old_string="hi", new_string="hello")["decision"] == "allow"
    assert check(root, "Write", file_path=str(root / "src" / "new.py"), content="x = 1\n")["decision"] == "allow"
    assert check(root, "Read", file_path=str(root / "src" / "app.py"))["decision"] == "allow"
    assert check(root, "Grep", pattern="print", path=str(root / "src"))["decision"] == "allow"


def test_a_tool_keel_does_not_judge_is_left_to_the_client(root):
    v = check(root, "WebFetch", url="https://example.com")
    assert v == {**v, "decision": "allow", "judged": False}
    assert client_gate.line(v, "WebFetch", {"url": "x"}) is None


def test_each_judged_call_is_a_history_line(root, tmp_path):
    v = check(root, "Bash", command="rm -rf ~")
    line = client_gate.line(v, "Bash", {"command": "rm -rf ~"}, "Claude Code")
    assert line["source"] == "client" and line["agent"] == "Claude Code" and line["action"] == "deny"
    assert line["tier"] == "T3" and line["text"] == "rm -rf ~" and line["rules"] == "safety-only" and not line["ok"]
    rec = Recorder(tmp_path / "data")
    rec.add("shop", line)
    rec.add("", line)                  # no project: nothing is written
    rec.add("shop", "not a line")      # never raises
    rec.flush()
    lines = history.read(history.path_for(tmp_path / "data", "shop"))
    assert [ln["text"] for ln in lines] == ["rm -rf ~"] and lines[0]["hash"]
    assert history.verify(history.path_for(tmp_path / "data", "shop"))[0]


def test_the_read_action_answers_json_and_leaves_its_history_line(root):
    a = ActionInput(root=str(root), phase="none", title="gate_check (MCP)", ac=None, acs=[], fake=False, flow="mcp",
                    project="shop", params={"tool": "Bash", "input": {"command": "git push origin main"}, "cwd": str(root)})
    r = asyncio.run(va.gate_check_action(a))
    assert r.ok and r.note == "ask"
    assert json.loads(r.detail)["tier"] == "T2"
    (line,) = r.update["history"]
    assert line["action"] == "ask" and line["agent"] == "Claude Code"
    a.params = {"tool": "WebFetch", "input": {"url": "x"}}
    assert asyncio.run(va.gate_check_action(a)).update["history"] == []


def _api(routes):
    seen = []

    def handle(req: httpx.Request):
        seen.append((req.method, req.url.path, json.loads(req.content or b"null")))
        for (m, path), body in routes.items():
            if req.method == m and req.url.path == path:
                return httpx.Response(200, json=body)
        return httpx.Response(404, json={"error": "no"})

    return mcp_server.KeelApi("http://keel.test", transport=httpx.MockTransport(handle)), seen


def test_gate_check_over_mcp_posts_the_call_to_the_projects_read_action():
    verdict = {"decision": "deny", "tier": "T3", "rule": "builtin.rm-root", "reason": "no", "judged": True}
    api, seen = _api({("GET", "/api/projects"): [{"id": "shop", "root": "/w/shop"}],
                      ("POST", "/api/projects/shop/actions/gate_check"): {"ok": True, "note": "deny", "detail": json.dumps(verdict)}})
    out = json.loads(mcp_client.gate_check(api, "Bash", {"command": "rm -rf ~"}, "/w/shop", "shop"))
    assert out == {**verdict, "project": "shop"}
    assert seen[-1][2] == {"args": {"tool": "Bash", "input": {"command": "rm -rf ~"}, "cwd": "/w/shop", "client": "Claude Code"}}


def test_gate_check_says_error_when_keel_gives_no_verdict():
    api, _ = _api({("GET", "/api/projects"): [{"id": "shop"}],
                   ("POST", "/api/projects/shop/actions/gate_check"): {"ok": False, "note": "No action gate_check."}})
    assert json.loads(mcp_client.gate_check(api, "Bash", {"command": "ls"}))["decision"] == "error"


def test_the_client_view_is_json_with_a_brief(monkeypatch):
    monkeypatch.setenv("KEEL_PUBLIC_URL", "http://127.0.0.1:8097")
    api, _ = _api({
        ("GET", "/api/projects"): [{"id": "shop", "name": "Shop", "root": "/w/shop", "branch": "main"}],
        ("GET", "/api/projects/shop/settings"): {"effective": {"rules_mode": "safety-only"}},
        ("GET", "/api/projects/shop/runs"): [{"thread_id": "t1", "workflow_id": "quick", "title": "Fix the cart",
                                              "status": "waiting", "current": "look", "acs_done": 0, "acs_total": 1}],
        ("GET", "/api/inbox"): {"items": [
            {"thread_id": "t1", "id": "q1", "kind": "gate", "title": "look at the change", "options": ["approve", "reject"]},
            {"thread_id": "t2", "kind": "gate", "title": "spec approval", "choices": ["approve", "edit"],
             "choice_info": [{"name": "approve", "label": "Approve"}, {"name": "edit", "label": "Edit"}]}]},
    })
    v = json.loads(mcp_client.view(api))
    assert v["project"] == {"id": "shop", "name": "Shop", "root": "/w/shop", "branch": "main"}
    assert v["rules_mode"] == "safety-only" and v["waiting_total"] == 2
    assert v["flows"][0] == {"id": "t1", "workflow": "quick", "title": "Fix the cart", "status": "waiting", "at": "look",
                             "branch": None, "criteria": [0, 1]}
    one, two = v["waiting"]
    assert one["simple"] and not two["simple"] and two["choices"][1] == {"name": "edit", "label": "Edit"}
    assert v["url"] == "http://127.0.0.1:8097/#/projects/shop/flow"
    assert "Safety only" in v["brief"] and "Only the person answers keel's gates" in v["brief"]
    assert len(v["brief"].splitlines()) <= 5


def test_a_folder_in_no_project_gets_no_view(monkeypatch):
    monkeypatch.setenv("KEEL_CLIENT_CWD", "/elsewhere")
    api, _ = _api({("GET", "/api/projects"): [{"id": "a", "root": "/w/a"}, {"id": "b", "root": "/w/b"}]})
    v = json.loads(mcp_client.view(api))
    assert v["project"] is None and "none of keel's projects" in v["why"]


def test_the_mod_tools_are_read_level():
    names = lambda level: [t.name for t in asyncio.run(mcp_server.build_server(level=level, api=object()).list_tools())]
    assert {"keel_client_view", "keel_gate_check"} <= set(names("read"))
