"""Issue #246: a project whose files keel keeps in its own storage gets no .codegraph and no exclude line. keel
indexes its own detached checkout of the project's HEAD (<worktrees>/<project>/_graph); sync moves it to the new HEAD,
and the agents' codegraph MCP server reads it."""

import subprocess
from pathlib import Path

import pytest

from conftest import fake_codegraph, scan_and_wait
from keel_engine import projects
from keel_plugin_graph import codegraph


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, capture_output=True,
                          text=True)


@pytest.fixture(params=["store", "export"])
def store(repo, tmp_path, monkeypatch, request):
    """A store project, and (#246 phase 4d) an export one: only its config and rules are in the project."""
    monkeypatch.setenv("KEEL_WORKTREES", str(tmp_path / "wt-home"))
    projects.forget()
    projects._rows.clear()
    projects.load([{"id": "demo", "root": str(repo), "storage": request.param}])
    yield Path(repo), tmp_path / "wt-home" / "demo" / codegraph.GRAPH
    projects.forget()
    projects._rows.clear()


def test_a_store_project_is_indexed_in_keels_checkout_and_nothing_in_the_project(client, store, tmp_path, monkeypatch):
    repo, graph = store
    fake_codegraph(tmp_path, monkeypatch)
    exclude = repo / ".git" / "info" / "exclude"
    before = exclude.read_text() if exclude.exists() else ""
    s = scan_and_wait(client, repo)
    assert s["status"] == "ready" and s["files"] == 3
    assert (graph / ".codegraph" / "codegraph.db").is_file()
    assert not (repo / ".codegraph").exists()
    assert (exclude.read_text() if exclude.exists() else "") == before          # no .codegraph/ line
    assert git(repo, "status", "--porcelain").stdout == ""
    assert codegraph.has_index(str(repo))
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert git(graph, "rev-parse", "HEAD").stdout.strip() == head


def test_sync_moves_the_checkout_to_the_projects_new_head(client, store, tmp_path, monkeypatch):
    repo, graph = store
    fake_codegraph(tmp_path, monkeypatch)
    scan_and_wait(client, repo)
    (repo / "NEW.md").write_text("new\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "new")
    assert codegraph.sync(str(repo))
    assert (graph / "NEW.md").is_file()
    assert git(graph, "rev-parse", "HEAD").stdout.strip() == git(repo, "rev-parse", "HEAD").stdout.strip()


def test_the_mcp_server_reads_keels_checkout(store, tmp_path, monkeypatch):
    repo, graph = store
    fake_codegraph(tmp_path, monkeypatch)
    codegraph.index("demo", str(repo))
    monkeypatch.setattr("keel_engine.runtime.scan.ready", lambda root: True)
    spec = codegraph.mcp_spec(str(repo))
    assert spec and spec["cwd"] == str(graph) and str(graph) in spec["args"]


def test_a_legacy_project_is_indexed_in_place_as_before(repo, tmp_path, monkeypatch):
    fake_codegraph(tmp_path, monkeypatch)
    assert codegraph.graph_root(str(repo)) == str(repo)
    out = codegraph.index("demo", str(repo))
    assert out["ok"] and (Path(repo) / ".codegraph" / "codegraph.db").is_file()


def test_a_deleted_checkout_is_made_again(client, store, tmp_path, monkeypatch):
    import shutil

    repo, graph = store
    fake_codegraph(tmp_path, monkeypatch)
    scan_and_wait(client, repo)
    shutil.rmtree(graph)                                        # the worktrees folder wiped, git still knows it
    assert codegraph.follow_head(str(repo)) == str(graph)
    assert (graph / ".git").exists()


def test_a_project_without_a_commit_gets_no_index_and_nothing_written(tmp_path, monkeypatch):
    monkeypatch.setenv("KEEL_WORKTREES", str(tmp_path / "wt-home"))
    root = tmp_path / "empty"
    root.mkdir()
    git(root, "init", "-q")
    projects.forget()
    projects._rows.clear()
    projects.load([{"id": "empty", "root": str(root), "storage": "store"}])
    try:
        fake_codegraph(tmp_path, monkeypatch)
        out = codegraph.index("empty", str(root))
        assert not out["ok"] and not (root / ".codegraph").exists()
    finally:
        projects.forget()
        projects._rows.clear()
