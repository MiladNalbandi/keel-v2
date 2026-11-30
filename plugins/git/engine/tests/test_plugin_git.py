"""v0.10.0 the Git plugin (plugins/git, moved from keel's engine tests test_plugins.py and test_mcp.py with the code):
its catalog entry and commands, the person's own git calls, the read tools an agent call reaches with its key, the
workflow steps and the push setting, and the rules nobody can change (no force push, nothing to main). Its tools in
keel's own MCP server go through keel's api and ask the person in keel's Inbox before they act."""

import asyncio
import json
import subprocess

import httpx
import pytest

from conftest import decide, start, wait
from keel_engine import extensions, mcp_server
from keel_engine.workflows.model import from_dict
from keel_engine.workflows.validate import validate
from keel_plugin_git import mcp_tools as git_mcp

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
READ_TOOLS = {"git_status", "git_diff", "git_log", "git_show", "git_blame", "git_branches", "pr_status"}


def git(root, *args):
    return subprocess.run(["git", *IDENT, *args], cwd=root, capture_output=True, text=True)


# ------------------------------------------------------------------ the catalog and the commands

def test_the_catalog_lists_it_with_its_steps(client):
    cat = {p["name"]: p for p in client.get("/plugins").json()}
    assert cat["git"]["title"] == "Git" and cat["git"]["tools"] == {"server": "keel-git", "read": [
        "git_status", "git_diff", "git_log", "git_show", "git_blame", "git_branches", "pr_status"]}
    assert [a["name"] for a in cat["git"]["actions"]][:3] == ["git:branch", "git:sync", "git:push"]


def test_its_commands_come_only_when_it_is_on(client, repo):
    names = lambda plugins: {c["name"] for c in client.post("/helper/commands", json={"root": str(repo), "plugins": plugins}).json()}
    assert "commit" not in names([])
    assert {"commit", "pr", "sync", "branch"} <= names(["git"])


# ------------------------------------------------------------------ an agent call's read tools

def test_an_agent_call_reads_git_through_its_key_and_only_while_it_is_on(client, repo):
    key = extensions.open_call(project="demo", root=str(repo), keys={}, plugins=["git"], who="keelbot")
    call = lambda tool, **args: client.post("/plugins/call", json={"key": key, "tool": tool, "args": args})
    text = call("git_status").json()["text"]
    assert text.startswith("Branch main; base main: 0 commit(s) ahead, 0 behind.") and "Not pushed yet" in text
    assert call("git_log", range="--all").json()["text"] == "Refused: a range is like main..HEAD."
    off = extensions.open_call(project="demo", root=str(repo), keys={}, plugins=["db"], who="keelbot")
    assert client.post("/plugins/call", json={"key": off, "tool": "git_status", "args": {}}).status_code == 403
    extensions.close_call(key)
    extensions.close_call(off)


# ------------------------------------------------------------------ workflows

def test_validation_knows_its_steps_and_their_settings():
    def errs(step):
        return validate(from_dict({"name": "x", "keel_rules": False, "steps": [step]}))
    assert errs({"id": "a", "kind": "code", "name": "a", "action": "git:push", "with": {"force": True}}) == \
        ["Step 'a': git:push does not know `with: force`."]
    assert errs({"id": "a", "kind": "code", "name": "a", "action": "git:pr", "with": {"title": "x", "draft": True}}) == []
    [only] = errs({"id": "a", "kind": "code", "name": "a", "action": "commit", "with": {"x": 1}})
    assert only.startswith("Step 'a': only a plugin step (") and "git:...)" in only     # (db:..., git:...) as before
    assert errs({"id": "a", "kind": "code", "name": "a", "action": "git:rebase"}) == ["Step 'a': unknown action 'git:rebase'."]


@pytest.fixture
def remote(repo, tmp_path):
    """The demo repo with a bare origin, main pushed, on a feature branch."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "origin", "main")
    return repo


def gitcall(client, repo, op, **body):
    return client.post(f"/plugins/git/{op}", json={"root": str(repo), **body})


def test_switch_commit_push_and_the_rules_nobody_changes(client, remote):
    assert gitcall(client, remote, "push").json()["error"] == "keel never pushes to main."
    assert gitcall(client, remote, "switch", branch="feat/ranks", create=True).json() == {"branch": "feat/ranks", "created": True}
    assert gitcall(client, remote, "switch", branch="--force").status_code == 400
    (remote / "src" / "scores" / "rank.py").write_text("RANK = 1\n")
    st = gitcall(client, remote, "status").json()
    assert st["branch"] == "feat/ranks" and st["base"] == "main" and st["changes"] == [{"path": "src/scores/rank.py", "status": "??"}]
    c = gitcall(client, remote, "commit", message="feat(ranks): a rank\n\nFirst one.",
                settings={"commit_author": "Ada Lovelace <ada@example.com>"}).json()
    assert c["subject"] == "feat(ranks): a rank" and c["files"] == ["src/scores/rank.py"]
    log = git(remote, "log", "-1", "--format=%an <%ae>%n%B").stdout
    assert log.startswith("Ada Lovelace <ada@example.com>\nfeat(ranks): a rank\n\nFirst one.") and \
        "Co-Authored-By: KeelBot <keel.dev.bot@gmail.com>" in log
    (remote / "src" / "scores" / "key.py").write_text('KEY = "AKIAIOSFODNN7EXAMPLE"\n')     # keel:allow-secret
    r = gitcall(client, remote, "commit", message="chore: key")
    assert r.status_code == 409 and "secret" in r.json()["error"]
    (remote / "src" / "scores" / "key.py").unlink()
    p = gitcall(client, remote, "push").json()
    assert p["branch"] == "feat/ranks" and gitcall(client, remote, "status").json()["upstream"] == "origin/feat/ranks"
    # someone else pushed to the branch: keel does not force
    other = remote.parent / "other"
    subprocess.run(["git", "clone", "-q", "-b", "feat/ranks", str(remote.parent / "origin.git"), str(other)], check=True)
    (other / "x.txt").write_text("x\n")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "x")
    git(other, "push", "-q")
    (remote / "y.txt").write_text("y\n")
    gitcall(client, remote, "commit", message="chore: y")
    r = gitcall(client, remote, "push")
    assert r.status_code == 409 and "does not force" in r.json()["error"]


def test_sync_undoes_a_conflict_and_cleanup_keeps_unmerged_work(client, remote):
    gitcall(client, remote, "switch", branch="feat/a", create=True)
    (remote / "README.md").write_text("mine\n")
    gitcall(client, remote, "commit", message="docs: mine")
    git(remote, "switch", "-q", "main")
    (remote / "README.md").write_text("theirs\n")
    git(remote, "commit", "-qam", "docs: theirs")
    git(remote, "push", "-q", "origin", "main")
    git(remote, "switch", "-q", "feat/a")
    r = gitcall(client, remote, "sync")
    assert r.status_code == 409 and r.json()["hint"] == "README.md" and "nothing was changed" in r.json()["error"]
    assert not (remote / ".git" / "MERGE_HEAD").exists() and (remote / "README.md").read_text() == "mine\n"
    git(remote, "branch", "done-work", "main")
    git(remote, "switch", "-q", "main")
    out = gitcall(client, remote, "cleanup").json()
    assert out["deleted"] == ["done-work"] and "feat/a" in git(remote, "branch").stdout   # unmerged work stays


def test_git_steps_follow_the_push_setting(client, remote):
    git(remote, "switch", "-q", "-c", "feat/push")
    (remote / "z.txt").write_text("z\n")
    git(remote, "add", "-A")
    git(remote, "commit", "-q", "-m", "z")
    wf = lambda: from_dict({"name": "ship it", "keel_rules": False, "steps": [
        {"id": "push", "kind": "code", "name": "push", "action": "git:push"}, {"id": "end", "kind": "gate", "name": "end"}]})
    settings = lambda push_pr, mode="manual": {"gates_mode": "every-ac", "cap_tokens": 0, "on_cap": "pause", "plugins": ["git"],
                                               "push_pr": push_pr, "run_mode": mode}
    s = wait(client, start(client, remote, workflow=wf(), settings=settings("never")))
    assert s["waiting"]["step"] == "end" and git(remote, "ls-remote", "origin", "feat/push").stdout == ""
    tid = start(client, remote, workflow=wf(), settings=settings("ask"))
    assert wait(client, tid)["waiting"]["title"] == "May keel push the branch?"
    assert decide(client, tid)["waiting"]["step"] == "end"
    assert git(remote, "ls-remote", "origin", "feat/push").stdout.strip()
    tid = start(client, remote, workflow=wf(), settings=settings("auto", "auto"))
    assert wait(client, tid)["status"] == "done"
    note = next(e["data"]["note"] for e in client.bus.of(tid, "step.finished") if e["step"] == "push")
    assert note.startswith("Run mode auto: keel does not push the branch by itself")


def test_a_git_step_fails_when_the_plugin_is_off(client, repo):
    wf = from_dict({"name": "push", "keel_rules": False, "steps": [{"id": "p", "kind": "code", "name": "p", "action": "git:push"}]})
    s = wait(client, start(client, repo, workflow=wf, settings={"gates_mode": "every-ac", "cap_tokens": 0, "on_cap": "pause"}))
    assert "The Git plugin is off for this project" in json.dumps(s), s


# ------------------------------------------------------------------ its tools in keel's own MCP server (keel2 mcp)

class PluginApi(httpx.MockTransport):
    """The keel api routes the Git plugin's tools use, recording what they are sent."""

    def __init__(self, on=("git",), answer="allow"):
        super().__init__(self.handle)
        self.on, self.answer, self.polls, self.posts = on, answer, 0, []

    def handle(self, req: httpx.Request) -> httpx.Response:
        path, body = req.url.path, (json.loads(req.content) if req.content else {})
        if path == "/api/projects":
            return httpx.Response(200, json=[{"id": "shop", "name": "shop", "root": "/workspace/shop"}])
        if path == "/api/projects/shop/plugins":
            return httpx.Response(200, json=[{"name": n, "enabled": n in self.on} for n in ("db", "git")])
        if path == "/api/projects/shop/plugins/ask":
            self.posts.append((path, body))
            return httpx.Response(200, json={"id": "p_000000000001"})
        if path == "/api/plugins/asks/p_000000000001":
            self.polls += 1
            done = self.polls > 1
            return httpx.Response(200, json={"id": "p_000000000001", "waiting": True} if not done else
                                  {"id": "p_000000000001", "decision": self.answer, "why": "" if self.answer == "allow" else "not now"})
        if path == "/api/projects/shop/git/push":
            self.posts.append((path, body))
            return httpx.Response(200, json={"branch": "feat/scores", "sha": "abc1234def"})
        return httpx.Response(404, json={"error": f"No route {path}"})


def test_its_tools_say_when_the_plugin_is_off(monkeypatch):
    monkeypatch.delenv("KEEL_PROJECT", raising=False)
    api = mcp_server.KeelApi("http://keel.test", transport=PluginApi(on=("db",)))
    with pytest.raises(mcp_server.ApiError, match="The Git plugin is off for shop"):
        git_mcp.git_status(api, "shop")


# ---- #227 (docs/plans/mcp-fewer-oks.md 3.3) the part tools: out of band, a token at once, one card, even with --yes

def _fake_inbox():
    import importlib.util
    from pathlib import Path

    path = Path(mcp_server.__file__).resolve().parents[1] / "tests" / "inbox_fake.py"
    spec = importlib.util.spec_from_file_location("inbox_fake", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.FakeInbox()


class GitPartApi(PluginApi):
    """PluginApi with keel's Inbox (inbox_fake.FakeInbox) and the git routes the part tools use."""

    def __init__(self, branch="feat/scores", changes=True):
        super().__init__()
        self.box, self.branch, self.changes = _fake_inbox(), branch, changes

    def handle(self, req: httpx.Request) -> httpx.Response:
        got = self.box.handle(req)
        if got is not None:
            return got
        path = req.url.path
        if path == "/api/projects/shop/git/status":
            return httpx.Response(200, json={"branch": self.branch, "base": "main",
                                             "changes": [{"status": "M", "path": "a"}] if self.changes else []})
        if req.method == "POST" and path in ("/api/projects/shop/git/commit", "/api/projects/shop/git/pr"):
            self.posts.append((path, json.loads(req.content)))
            return httpx.Response(200, json={"sha": "abc1234def", "subject": "x", "files": ["a"], "url": "https://gh/pr/1"})
        return super().handle(req)

    def ran(self) -> list:
        return [p for p, _ in self.posts if "/git/" in p]


PART_CALLS = [("keel_git_commit", {"message": "fix"}), ("keel_git_push", {}), ("keel_pr_create", {"title": "Fix"})]


async def _call(srv, tool, args):
    from mcp.shared.memory import create_connected_server_and_client_session

    async with create_connected_server_and_client_session(srv._mcp_server) as client:
        r = await client.call_tool(tool, {**args, "project": "shop"})
        return r.content[0].text


def _mode(monkeypatch, mode):
    """The confirm mode: keel's default, or KEEL_MCP_CONFIRM=token (the part tools keep their Inbox card in both)."""
    if mode == "token":
        monkeypatch.setenv("KEEL_MCP_CONFIRM", "token")
    else:
        monkeypatch.delenv("KEEL_MCP_CONFIRM", raising=False)


def _token(text: str) -> str:
    import re

    return re.search(r'confirm: "(ok-[^"]+)"', text).group(1)


@pytest.mark.parametrize("mode", ["default", "token"])
@pytest.mark.parametrize("yes", [False, True])
@pytest.mark.parametrize("tool,args", PART_CALLS)
def test_a_part_tool_returns_a_token_at_once_and_a_token_alone_does_nothing(monkeypatch, tool, args, yes, mode):
    _mode(monkeypatch, mode)
    s = GitPartApi()
    srv = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s), yes=yes)
    first = asyncio.run(_call(srv, tool, args))
    # one card in keel's Inbox (not two: no inner ask any more), a token at once, nothing ran (also under --yes)
    assert "keel put the question in its Inbox (p_000000000001)" in first and "The token alone does not do it" in first
    assert s.box.new_cards() == 1 and not s.ran()
    token = _token(first)
    early = asyncio.run(_call(srv, tool, {**args, "confirm": token}))
    assert "has not approved" in early and not s.ran()
    # a repeat call while it waits: the same card, no second one
    again = asyncio.run(_call(srv, tool, args))
    assert "p_000000000001" in again and s.box.new_cards() == 1
    s.box.asks["p_000000000001"] = {"decision": "allow", "why": ""}           # the person approves it
    done = asyncio.run(_call(srv, tool, {**args, "confirm": token}))
    assert len(s.ran()) == 1 and not done.startswith("keel:"), done
    # the allow is used up: the same token again runs nothing
    assert len(s.ran()) == 1 and "keel:" in asyncio.run(_call(srv, tool, {**args, "confirm": token}))
    assert len(s.ran()) == 1


def test_a_part_tools_no_reads_as_a_no(monkeypatch):
    monkeypatch.delenv("KEEL_MCP_CONFIRM", raising=False)
    s = GitPartApi()
    srv = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s))
    token = _token(asyncio.run(_call(srv, "keel_git_push", {})))
    s.box.asks["p_000000000001"] = {"decision": "deny", "why": "not now"}
    no = asyncio.run(_call(srv, "keel_git_push", {"confirm": token}))
    assert no.startswith("keel: not done, the person said no in keel's Inbox: not now") and not s.ran()
    # a repeat of the denied call gets the no again, with no new card
    assert "the person said no" in asyncio.run(_call(srv, "keel_git_push", {})) and s.box.new_cards() == 1


@pytest.mark.parametrize("tool,args,branch,changes,why", [
    ("keel_git_commit", {"message": "x"}, "feat/scores", False, "nothing to commit"),
    ("keel_git_push", {}, "main", True, "keel never pushes main"),
    ("keel_pr_create", {"title": "x"}, "main", True, "on its base branch main"),
])
def test_a_part_tool_that_cannot_work_asks_nobody(monkeypatch, tool, args, branch, changes, why):
    # #222 the precheck's reason goes back at once: no card, no token
    monkeypatch.delenv("KEEL_MCP_CONFIRM", raising=False)
    s = GitPartApi(branch=branch, changes=changes)
    srv = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s))
    out = asyncio.run(_call(srv, tool, args))
    assert out.startswith("keel: cannot run") and why in out and "ok-" not in out
    assert s.box.new_cards() == 0 and not s.ran()


def test_the_plugin_off_is_a_reason_not_a_card(monkeypatch):
    monkeypatch.delenv("KEEL_MCP_CONFIRM", raising=False)
    s = GitPartApi()
    s.on = ("db",)
    srv = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s))
    out = asyncio.run(_call(srv, "keel_git_push", {}))
    assert "The Git plugin is off for shop" in out and s.box.new_cards() == 0


def test_two_mcp_servers_with_the_same_call_get_one_card_and_it_runs_once(monkeypatch):
    # #221 two agents (two keel2 mcp, two Tokens) make the same call: one card that names both, one run
    monkeypatch.delenv("KEEL_MCP_CONFIRM", raising=False)
    s = GitPartApi()
    one = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s))
    two = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s))
    t1, t2 = _token(asyncio.run(_call(one, "keel_git_push", {}))), _token(asyncio.run(_call(two, "keel_git_push", {})))
    assert s.box.new_cards() == 1 and len(s.box.cards["p_000000000001"]["askers"]) == 2
    s.box.asks["p_000000000001"] = {"decision": "allow", "why": ""}
    first = asyncio.run(_call(one, "keel_git_push", {"confirm": t1}))
    second = asyncio.run(_call(two, "keel_git_push", {"confirm": t2}))
    assert first == "Pushed feat/scores (abc1234)." and len(s.ran()) == 1
    assert second.startswith("keel: another agent (") and "already ran or tried this same call" in second


def test_a_restarted_mcp_server_finds_its_card_by_key_and_its_exit_closes_it(monkeypatch):
    monkeypatch.delenv("KEEL_MCP_CONFIRM", raising=False)
    s = GitPartApi()
    old = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s))
    token = _token(asyncio.run(_call(old, "keel_git_push", {})))
    new = mcp_server.build_server(level="write", api=mcp_server.KeelApi("http://keel.test", transport=s))
    # an unknown token: the same card is found by the call's key (no second card), with a new token for it
    again = asyncio.run(_call(new, "keel_git_push", {"confirm": token}))
    assert "p_000000000001" in again and s.box.new_cards() == 1 and not s.ran()
    # both servers end: the card closes when its last asker ended
    assert mcp_server.close_questions(old) == 0 and "p_000000000001" not in s.box.closed
    assert mcp_server.close_questions(new) == 1 and "p_000000000001" in s.box.closed


def test_its_mcp_server_offers_only_read_tools():
    from keel_plugin_git.server import build

    tools = asyncio.run(build().list_tools())
    assert {t.name for t in tools} == READ_TOOLS and all(t.annotations.readOnlyHint for t in tools)
    spec = extensions.server_specs(["git", "nope"], "pk_x")
    assert [s["name"] for s in spec] == ["keel-git"] and spec[0]["env"]["KEEL_PLUGIN_KEY"] == "pk_x"


def test_diff_shows_the_uncommitted_changes_whole_or_one_file(client, remote):
    # keel 0.18.3 keel TUI's /git diff (GET /api/projects/{pid}/git/diff)
    (remote / "README.md").write_text((remote / "README.md").read_text() + "one more line\n")
    (remote / "src" / "scores" / "__init__.py").write_text("X = 2\n")
    whole = gitcall(client, remote, "diff").json()["diff"]
    assert "+one more line" in whole and "src/scores/__init__.py" in whole
    one = gitcall(client, remote, "diff", path="README.md").json()["diff"]
    assert "+one more line" in one and "src/scores/__init__.py" not in one


# ------------------------------------------------------------------ keel 0.18.9 stash and switch

def test_a_switch_git_refuses_for_local_changes_can_stash_them_and_go_on(tmp_path):
    import subprocess as sp

    from keel_plugin_git import core as g

    repo = tmp_path / "r"
    repo.mkdir()
    run = lambda *a: sp.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    (repo / "spec.md").write_text("one\n")
    run("add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
    run("switch", "-q", "-c", "feat/x")
    (repo / "spec.md").write_text("two\n")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "two")
    (repo / "spec.md").write_text("my unsaved work\n")                 # main has another spec.md: git refuses
    try:
        g.switch(str(repo), "main")
        raise AssertionError("git should refuse")
    except g.GitError as exc:
        assert exc.status == 409 and "would be overwritten" in str(exc) and "Stash them and switch" in exc.hint
    r = g.switch(str(repo), "main", stash=True)
    assert r["branch"] == "main" and r["stashed"]["from"] == "feat/x"
    assert (repo / "spec.md").read_text() == "one\n"
    assert "keel: changes on feat/x before switching to main" in run("stash", "list").stdout
    run("switch", "-q", "feat/x")
    run("stash", "pop")
    assert (repo / "spec.md").read_text() == "my unsaved work\n"           # nothing lost


class _OldKeel:
    """A keel before 0.16.1: its PartServer has no act()."""


class _BeforePartA:
    """A keel from 0.16.1 to before part A: act() has no precheck, and its PartServer no `prechecks`."""

    def __init__(self):
        self.calls = []

    async def act(self, ctx, name, what, fn, *a, confirm=False, **kw):
        assert "precheck" not in kw
        self.calls.append((name, confirm))
        return fn(*a, **kw)


@pytest.mark.parametrize("srv", [_OldKeel(), _BeforePartA()])
def test_an_older_keel_never_runs_a_part_tool_ungated(srv):
    """#227 the part tool's own ask is gone: on a keel without the Inbox card as gate it refuses (never runs), and a
    precheck never reaches an older act()."""
    ran = []
    fn = lambda *a, **kw: ran.append(a) or "ran"  # noqa: E731
    run = git_mcp._acting(srv, lambda f, *a, **kw: f(*a, **kw))
    out = asyncio.run(run(None, "keel_git_push", "push the branch", fn, "x", confirm=True, precheck=lambda *a, **kw: None))
    assert out.startswith("keel: this keel cannot ask the person") and "push the branch" in out and not ran
    if isinstance(srv, _BeforePartA):
        assert asyncio.run(run(None, "keel_x", "read", fn, "x", precheck=lambda *a, **kw: None)) == "ran"
        assert srv.calls == [("keel_x", False)]
