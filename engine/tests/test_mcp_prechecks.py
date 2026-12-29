"""#222 keel says why a call cannot work before it asks anyone (docs/plans/mcp-fewer-oks.md 3.2): KeelBot keep / undo of
an unknown chat, a skill link keel cannot fetch from, a marketplace name no catalog lists, a flow that can still be
resumed, a document with no stored version. A precheck that fails itself still asks; a call that fails after the
person's OK was taken says so and does not run again."""

import json
import socket

import httpx
import pytest

from keel_engine import mcp_more, mcp_server
from inbox_fake import FakeInbox
from test_mcp import StubApi, call

RUNS = [{"thread_id": "t-run", "status": "running"}, {"thread_id": "t-wait", "status": "waiting"},
        {"thread_id": "t-new", "status": "stopped", "latest": True}, {"thread_id": "t-old", "status": "done"},
        {"thread_id": "t-gone", "status": "done"}]


class Api(StubApi):
    """StubApi with keel's Inbox (inbox_fake) and the reads the prechecks make."""

    def __init__(self):
        super().__init__()
        self.box = FakeInbox()
        self.down: set[str] = set()          # paths that answer 500 (keel cannot tell)
        self.catalog_error = False
        self.deleted: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        got = self.box.handle(req)
        if got is not None:
            return got
        if path in self.down:
            return httpx.Response(500, json={"error": "keel's engine is down"})
        if req.method == "GET" and path == "/api/projects/shop/helper/sessions/c-1/changes":
            return httpx.Response(200, json=[{"path": "a.txt", "status": "modified"}])
        if req.method == "GET" and path == "/api/projects/shop/helper/sessions/c-done/changes":
            return httpx.Response(200, json=[])
        if req.method == "GET" and path.startswith("/api/projects/shop/helper/sessions/"):
            return httpx.Response(404, json={"error": "No KeelBot session in project shop"})
        if req.method == "GET" and path in ("/api/marketplace/skills", "/api/marketplace/stacks"):
            kind = path.rsplit("/", 1)[1]
            hits = [] if self.catalog_error else [{"name": "tidy"}]
            return httpx.Response(200, json={kind: hits, "builtin": [{"name": "keel-own"}],
                                             "catalog_error": {"error": "no catalog"} if self.catalog_error else None})
        if req.method == "GET" and path == "/api/projects/shop/runs":
            return httpx.Response(200, json=RUNS)
        if req.method == "GET" and path == "/api/projects/shop/docs/history/versions":
            vs = [{"id": "v1", "version": 1}, {"id": "v2", "version": 2, "deleted": True}]
            return httpx.Response(200, json=vs if req.url.params.get("path") == "specs/a.md" else [])
        if req.method == "DELETE" and path.startswith("/api/projects/shop/flows/"):
            tid = path.rsplit("/", 1)[1]
            self.deleted.append(tid)
            if tid == "t-gone":
                return httpx.Response(409, json={"error": "This flow can still be resumed"})
            return httpx.Response(200, json={"ok": True, "thread_id": tid})
        return super().__call__(req)


@pytest.fixture(autouse=True)
def here(monkeypatch):
    monkeypatch.setenv("KEEL_PROJECT", "shop")
    monkeypatch.delenv("KEEL_MCP_CONFIRM", raising=False)
    monkeypatch.chdir("/")


@pytest.fixture
def no_dns(monkeypatch):
    real = socket.getaddrinfo

    def lookup(host, *a, **kw):
        if str(host).endswith(".invalid"):
            raise socket.gaierror(-2, "Name or service not known")
        if str(host) == "example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 0))]
        return real(host, *a, **kw)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)


def server(api: Api):
    return mcp_server.build_server(level="admin", api=mcp_server.KeelApi("http://keel.test", transport=httpx.MockTransport(api)))


@pytest.mark.parametrize("version,expected", [(None, "no stored version of"), (2, "no stored version 2 of")])
def test_restore_and_precheck_keep_the_document_path(version, expected):
    api = mcp_server.KeelApi("http://keel.test", transport=httpx.MockTransport(Api()))
    path = "specs/two  spaces.md"
    with pytest.raises(mcp_server.ApiError) as error:
        mcp_more.restore_doc(api, path, version)
    assert str(error.value).startswith(f"{expected} {path}.")
    assert mcp_more.restore_doc_precheck(api, path, version) == str(error.value)


def token_of(text: str) -> str:
    import re

    return re.search(r'confirm: "(ok-[^"]+)"', text).group(1)


@pytest.mark.parametrize("tool,args,why", [
    ("keel_keelbot_keep", {"chat": "c-x"}, "KeelBot has no chat c-x in shop"),
    ("keel_keelbot_undo", {"chat": "c-x"}, "KeelBot has no chat c-x in shop"),
    ("keel_keelbot_keep", {"chat": "c-done"}, "changed no file in chat c-done"),
    ("keel_skill_import", {"url": "ftp://example.com/SKILL.md"}, "give a link to a SKILL.md"),
    ("keel_skill_import", {"url": "https://nohost.invalid/SKILL.md"}, "the host nohost.invalid is not known"),
    ("keel_skill_import", {"url": "http://127.0.0.1:8080/SKILL.md"}, "a local or private address"),
    ("keel_skill_import", {"url": "https://localhost/SKILL.md"}, "a local address"),
    ("keel_skill_market_install", {"name": "nope"}, "no skill called nope in the marketplace's catalogs"),
    ("keel_skill_market_install", {"name": "Bad Name"}, "is not a skill name"),
    ("keel_stack_market_install", {"name": "nope"}, "no stack called nope in the marketplace's catalogs"),
    ("keel_delete_run", {"thread_id": "t-run"}, "still runs"),
    ("keel_delete_run", {"thread_id": "t-wait"}, "waits for the person"),
    ("keel_delete_run", {"thread_id": "t-new"}, "can still be resumed"),
    ("keel_restore_doc", {"path": "specs/b.md"}, "no stored version of specs/b.md"),
    ("keel_restore_doc", {"path": "specs/a.md", "version": 2}, "no stored version 2 of specs/a.md"),
])
async def test_a_call_that_cannot_work_asks_nobody(no_dns, tool, args, why):
    api = Api()
    text = await call(server(api), tool, args)
    assert text.startswith("keel: cannot run") and why in text and "ok-" not in text, text
    assert "Nothing was asked in keel's Inbox" in text
    assert api.box.new_cards() == 0 and not api.deleted


@pytest.mark.parametrize("tool,args", [
    ("keel_keelbot_keep", {"chat": "c-1"}), ("keel_keelbot_undo", {"chat": "c-1"}),
    ("keel_skill_import", {"url": "https://example.com/SKILL.md"}),
    ("keel_skill_market_install", {"name": "tidy"}), ("keel_skill_market_install", {"name": "keel-own"}),
    ("keel_stack_market_install", {"name": "tidy"}),
    ("keel_delete_run", {"thread_id": "t-old"}), ("keel_delete_run", {"thread_id": "t-unlisted"}),
    ("keel_restore_doc", {"path": "specs/a.md"}), ("keel_restore_doc", {"path": "specs/a.md", "version": 1}),
])
async def test_a_call_that_can_work_asks_the_person(no_dns, tool, args):
    api = Api()
    text = await call(server(api), tool, args)
    assert "keel put the question in its Inbox" in text or "It waits in keel's Inbox" in text, text
    assert api.box.new_cards() == 1 and not api.deleted


async def test_a_market_install_asks_when_the_catalogs_cannot_be_read():
    api = Api()
    api.catalog_error = True
    text = await call(server(api), "keel_skill_market_install", {"name": "nope"})
    assert "keel: cannot run" not in text and api.box.new_cards() == 1


@pytest.mark.parametrize("tool,args,path", [
    ("keel_delete_run", {"thread_id": "t-run"}, "/api/projects/shop/runs"),
    ("keel_keelbot_undo", {"chat": "c-x"}, "/api/projects/shop/helper/sessions/c-x/changes"),
    ("keel_restore_doc", {"path": "specs/b.md"}, "/api/projects/shop/docs/history/versions"),
])
async def test_a_precheck_that_fails_itself_still_asks(tool, args, path):
    """keel down or a 5xx while it checks: keel cannot tell, so it asks as before (never "allowed" by an error)."""
    api = Api()
    api.down.add(path)
    text = await call(server(api), tool, args)
    assert "keel: cannot run" not in text and "Inbox (p_000000000001)" in text, text
    assert api.box.new_cards() == 1 and not api.deleted


async def test_a_call_that_fails_after_the_ok_was_taken_says_so_and_does_not_run_again():
    """#221 the person's OK is spent on the first try: "it was not done (…); call again to ask the person again"."""
    api = Api()
    srv = server(api)
    first = await call(srv, "keel_delete_run", {"thread_id": "t-gone"})
    token = token_of(first)
    api.box.asks["p_000000000001"] = {"decision": "allow", "why": ""}
    failed = await call(srv, "keel_delete_run", {"thread_id": "t-gone", "confirm": token})
    assert failed.startswith("keel: it was not done (delete the flow t-gone from the history: ")
    assert "This flow can still be resumed" in failed and failed.endswith("call again to ask the person again.")
    assert api.deleted == ["t-gone"] and list(api.box.used) == ["p_000000000001"]
    # the same token again runs nothing; a new call asks the person again, with a new card
    again = await call(srv, "keel_delete_run", {"thread_id": "t-gone", "confirm": token})
    assert api.deleted == ["t-gone"] and "keel:" in again
    fresh = await call(srv, "keel_delete_run", {"thread_id": "t-gone"})
    assert "keel put the question in its Inbox (p_000000000002)" in fresh and api.deleted == ["t-gone"]


def test_refusal_reads_the_plugin_off_code_not_its_words():
    from keel_engine.mcp_api import ApiError

    def off():
        raise ApiError("The Git plugin is off for shop: turn it on.", body={"code": mcp_server.PLUGIN_OFF})

    def words_only():
        raise ApiError("the plugin is off, someone said")

    def refused():
        raise ApiError("No such pull request", 404)

    def down():
        raise ApiError("keel is not running", None)

    assert mcp_server.refusal(off) == "The Git plugin is off for shop: turn it on."
    assert mcp_server.refusal(refused) == "No such pull request"
    assert mcp_server.refusal(lambda: None) is None
    for fails in (words_only, down):
        with pytest.raises(ApiError):
            mcp_server.refusal(fails)
    assert json.dumps(mcp_server.PartServer.prechecks) == "true"
