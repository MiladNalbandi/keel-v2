"""Issue #246 phase 1: a project's storage mode, the path → project lookup and keel_file. Nothing changes for a
project whose mode is legacy (every project in this phase)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from keel_engine import layout, projects
from keel_engine.tools import agent_sandbox, worktrees


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("KEEL_WORKTREES", str(tmp_path / "wt-home"))
    projects.forget()
    projects._rows.clear()
    projects._failed = 0.0
    yield
    projects.forget()
    projects._rows.clear()
    projects._failed = 0.0


def rows(tmp_path, **modes):
    out = []
    for pid, mode in modes.items():
        root = tmp_path / pid
        root.mkdir(exist_ok=True)
        out.append({"id": pid, "root": str(root), "storage": mode})
    return out


def test_unknown_folder_is_legacy_and_api_off_is_not_reachable(tmp_path):
    assert projects.of(tmp_path) is None
    assert not projects.reachable()
    assert projects.mode_of(tmp_path) == "legacy"
    assert projects.store_for_write(tmp_path) is None          # default legacy: write as before


def test_modes_from_the_api(tmp_path):
    projects.load(rows(tmp_path, shop="store", blog=None, wiki="export", odd="weird"))
    shop = projects.of(tmp_path / "shop" / "src" / "x.py")
    assert shop.mode == "store" and shop.store == Path(os.environ["KEEL_DATA"]).resolve() / "projects" / "shop"
    assert shop.worktrees == tmp_path / "wt-home" / "shop"
    assert projects.mode_of(tmp_path / "blog") == "legacy"     # no storage named: the default
    assert projects.mode_of(tmp_path / "wiki") == "export"
    assert projects.mode_of(tmp_path / "odd") == "legacy"      # an unknown name never becomes store


def test_mode_is_not_guessed_from_disk(tmp_path):
    projects.load(rows(tmp_path, shop="store"))
    (tmp_path / "shop" / ".keel").mkdir()
    (tmp_path / "shop" / ".keel" / "config.yml").write_text("layout: keel\n")
    assert projects.mode_of(tmp_path / "shop") == "store"


def test_longest_project_folder_wins(tmp_path):
    data = rows(tmp_path, outer="legacy")
    inner = tmp_path / "outer" / "inner"
    inner.mkdir()
    data.append({"id": "inner", "root": str(inner), "storage": "store"})
    projects.load(data)
    assert projects.of(inner / "a").id == "inner"
    assert projects.of(tmp_path / "outer" / "b").id == "outer"
    assert projects.of(tmp_path / "outerx") is None           # a prefix of the name is not the folder


def test_forget_drops_an_entry(tmp_path):
    projects.load(rows(tmp_path, shop="store"))
    projects.forget("shop")
    assert projects.by_id("shop") is None                     # api off: nothing comes back


def test_store_without_any_home_stays_legacy(tmp_path, monkeypatch):
    monkeypatch.delenv("KEEL_WORKTREES")
    monkeypatch.delenv("KEEL_DATA")
    projects.load(rows(tmp_path, shop="store"))
    monkeypatch.chdir(tmp_path)
    projects.load(rows(tmp_path, shop="store"))
    assert projects.mode_of(tmp_path / "shop") == "legacy"
    assert not (tmp_path / ".data").exists()                  # no data folder made in the current folder


def test_store_writes_refused_when_keel_cannot_tell(tmp_path, monkeypatch):
    monkeypatch.setenv("KEEL_STORAGE_DEFAULT", "store")
    with pytest.raises(projects.StoreUnavailable, match="not reachable"):
        projects.store_for_write(tmp_path)
    projects.load([])                                         # the api answered: no such project
    with pytest.raises(projects.StoreUnavailable, match="not one of keel's projects"):
        projects.store_for_write(tmp_path)


# ------------------------------------------------------------------ worktrees


def test_project_of_legacy_worktrees(tmp_path):
    p = str(tmp_path / "shop")
    assert worktrees.project_of(f"{p}/.keel/worktrees/fix-1") == p
    assert worktrees.project_of(f"{p}/.keel/worktrees/fix-1/src/a.py") == p
    assert worktrees.project_of(f"{p}/.keel/worktrees") is None
    assert worktrees.project_of(f"{p}/.keel/worktrees/") is None
    assert worktrees.project_of(f"{p}/x.keel/worktrees/a") is None      # whole parts only
    assert worktrees.project_of(f"{p}/.keel/worktreesx/a") is None
    assert worktrees.project_of(p) is None
    assert worktrees.project_of(".keel/worktrees/a") is None


def test_project_of_store_worktrees(tmp_path):
    projects.load(rows(tmp_path, shop="store", blog="legacy"))
    home = tmp_path / "wt-home"
    assert worktrees.project_of(home / "shop" / "fix-1" / "src") == str(tmp_path / "shop")
    assert worktrees.project_of(home / "shop") is None                  # the project's folder, not a worktree
    assert worktrees.project_of(home / "blog" / "fix-1") is None        # blog keeps its worktrees in the project
    assert worktrees.project_of(home / "nobody" / "fix-1") is None
    assert projects.of(home / "shop" / "fix-1").id == "shop"
    assert worktrees.is_worktree(home / "shop" / "fix-1")


def test_base_and_path_of(tmp_path):
    projects.load(rows(tmp_path, shop="store", blog="legacy"))
    assert worktrees.base(str(tmp_path / "blog")) == tmp_path / "blog" / ".keel" / "worktrees"
    assert worktrees.path_of(str(tmp_path / "shop"), "fix-1") == tmp_path / "wt-home" / "shop" / "fix-1"
    assert worktrees.base(str(tmp_path / "unknown")) == tmp_path / "unknown" / ".keel" / "worktrees"


def test_sandbox_keeps_the_project_of_a_worktree(tmp_path):
    projects.load(rows(tmp_path, shop="store"))
    assert agent_sandbox._project(f"{tmp_path}/blog/.keel/worktrees/a/src") == f"{tmp_path}/blog"
    assert agent_sandbox._project(str(tmp_path / "wt-home" / "shop" / "a")) == str(tmp_path / "shop")
    assert agent_sandbox._project(str(tmp_path / "other")) == str(tmp_path / "other")


# ------------------------------------------------------------------ keel_file


def test_keel_file_legacy_is_the_project_path(tmp_path):
    root = tmp_path / "blog"
    assert layout.keel_file(root, ".keel/config.yml") == root / ".keel" / "config.yml"
    assert layout.keel_file(root, ".keel/specs/a.md", write=True) == root / ".keel" / "specs" / "a.md"


def test_keel_file_store_splits_docs_and_private(tmp_path):
    projects.load(rows(tmp_path, shop="store"))
    store = projects.store_dir("shop")
    root = tmp_path / "shop"
    assert layout.keel_file(root, ".keel/specs/a.md") == store / "docs" / "specs" / "a.md"
    assert layout.keel_file(root, ".keel/knowledge/stack.md") == store / "docs" / "knowledge" / "stack.md"
    assert layout.keel_file(root, ".keel/RUNNING.md") == store / "docs" / "RUNNING.md"
    assert layout.keel_file(root, ".keel/config.yml") == store / "private" / "config.yml"
    assert layout.keel_file(root, ".keel/rules/x.yaml") == store / "private" / "rules" / "x.yaml"
    assert layout.keel_file(root, ".keel/lenses/a.md") == store / "private" / "lenses" / "a.md"
    assert layout.keel_file(root, ".keel/dod.md") == store / "private" / "dod.md"
    # a flow worktree of the project reads the same store
    assert layout.keel_file(tmp_path / "wt-home" / "shop" / "f1", ".keel/specs/a.md") == store / "docs" / "specs" / "a.md"


@pytest.mark.parametrize("bad", ["/etc/passwd", ".keel/../x", ".keel/specs/../../x", "specs/a.md", "~/.keel/a",
                                 ".keel//a", ".keel/./a", ".keel/worktrees/a"])
def test_keel_file_refuses_paths_that_are_not_keel_files(tmp_path, bad):
    with pytest.raises(layout.KeelPathError):
        layout.keel_file(tmp_path, bad)


def test_keel_file_refuses_a_link_out_of_the_store(tmp_path):
    projects.load(rows(tmp_path, shop="store"))
    docs = projects.store_dir("shop") / "docs"
    docs.mkdir(parents=True)
    (docs / "specs").symlink_to(tmp_path / "shop")
    with pytest.raises(layout.KeelPathError, match="leaves"):
        layout.keel_file(tmp_path / "shop", ".keel/specs/a.md")


def test_engine_hook_drops_the_cache(tmp_path, client):
    projects.load(rows(tmp_path, shop="store"))
    r = client.post("/projects/storage-changed", json={"id": "shop"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert "shop" not in projects._rows


# ------------------------------------------------------------------ phase 2: the engine reads keel's files through it


def test_project_file_maps_only_keels_own_paths(tmp_path):
    projects.load(rows(tmp_path, shop="store"))
    store = projects.store_dir("shop")
    root = tmp_path / "shop"
    assert layout.project_file(root, ".keel/specs") == store / "docs" / "specs"
    assert layout.project_file(root, ".keel/specs/") == store / "docs" / "specs"
    assert layout.project_file(root, "docs/specs/a.md") == root / "docs" / "specs" / "a.md"
    assert layout.project_file(root, "CLAUDE.md") == root / "CLAUDE.md"
    assert layout.project_file(tmp_path / "blog", ".keel/config.yml") == tmp_path / "blog" / ".keel" / "config.yml"


def test_a_store_projects_config_and_layout_come_from_the_store(tmp_path):
    from keel_engine import rules

    projects.load(rows(tmp_path, shop="store"))
    root = tmp_path / "shop"
    private = projects.store_dir("shop") / "private"
    private.mkdir(parents=True)
    (private / "config.yml").write_text("commands:\n  test: make check\n")
    (projects.store_dir("shop") / "docs" / "knowledge").mkdir(parents=True)
    (projects.store_dir("shop") / "docs" / "knowledge" / "stack.md").write_text("# stack\n")
    cfg = rules.load_config(root)
    assert cfg["configured"] is True
    assert cfg["commands"]["test"] == "make check"
    assert cfg["layout"] == "keel"
    lay = layout.resolve(root)
    assert lay.knowledge_file(root, "stack") == ".keel/knowledge/stack.md"
    assert not (root / ".keel").exists()


def test_hide_writes_no_exclude_line_for_a_store_project(tmp_path):
    import subprocess

    projects.load(rows(tmp_path, shop="store"))
    root = tmp_path / "shop"
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    assert layout.hide(root) is False
    exclude = root / ".git" / "info" / "exclude"
    assert "/.keel" not in (exclude.read_text() if exclude.exists() else "")


def test_a_config_naming_a_keel_path_keel_does_not_keep_still_resolves(tmp_path):
    root = tmp_path / "blog"
    (root / ".keel").mkdir(parents=True)
    (root / ".keel" / "config.yml").write_text("layout: repo\nspecs: {dir: .keel/worktrees/x}\nmemory: {dir: .keel//k}\n")
    lay = layout.resolve(root)                     # a cloned repo's config: no KeelPathError, as before phase 2
    assert lay.specs == ".keel/worktrees/x"
    assert lay.knowledge_file(root, "stack").endswith("stack.md")


def test_a_flow_document_of_a_store_project_is_written_into_the_store(tmp_path):
    from keel_engine.runtime import flow_doc

    projects.load(rows(tmp_path, shop="store"))
    root = tmp_path / "shop"
    f = flow_doc.write(str(root), ".keel/specs/001-a.md", "# a")
    assert f == projects.store_dir("shop") / "docs" / "specs" / "001-a.md"
    assert f.read_text() == "# a\n"
    assert not (root / ".keel").exists()
    assert flow_doc.inside(str(root), ".keel/worktrees/x/a.md") is None
    legacy = tmp_path / "blog"
    assert flow_doc.write(str(legacy), ".keel/specs/a.md", "x") == legacy / ".keel" / "specs" / "a.md"


# ------------------------------------------------------------------ export (#246 phase 4d)


def test_export_keeps_config_and_rules_in_the_repo_and_the_rest_in_the_store(tmp_path):
    projects.load(rows(tmp_path, team="export"))
    root = tmp_path / "team"
    hit = projects.of(root)
    store = Path(os.environ["KEEL_DATA"]).resolve() / "projects" / "team"
    assert hit.store == store and hit.worktrees == tmp_path / "wt-home" / "team"
    assert layout.keel_file(root, ".keel/config.yml") == root / ".keel" / "config.yml"
    assert layout.keel_file(root, ".keel/rules/a.yaml") == root / ".keel" / "rules" / "a.yaml"
    assert layout.keel_file(root, ".keel/specs/x.md") == store / "docs" / "specs" / "x.md"
    assert layout.keel_file(root, ".keel/lenses/a.md") == store / "private" / "lenses" / "a.md"
    assert layout.agent_path(root, ".keel/config.yml") == ".keel/config.yml"
    assert worktrees.base(root) == tmp_path / "wt-home" / "team"


def test_export_reads_config_from_the_main_folder_in_a_worktree(tmp_path):
    projects.load(rows(tmp_path, team="export"))
    wt = tmp_path / "wt-home" / "team" / "flow-1"
    wt.mkdir(parents=True)
    assert layout.keel_file(wt, ".keel/config.yml") == tmp_path / "team" / ".keel" / "config.yml"


def test_hide_writes_no_exclude_line_for_an_export_project(tmp_path):
    import subprocess

    projects.load(rows(tmp_path, team="export"))
    root = tmp_path / "team"
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    assert layout.hide(root) is False
    exclude = root / ".git" / "info" / "exclude"
    assert "/.keel" not in (exclude.read_text() if exclude.exists() else "")


def test_no_engine_files_exclude_line_for_a_store_or_export_project(tmp_path):
    import subprocess

    from keel_engine.tools import git

    projects.load(rows(tmp_path, shop="store", team="export", old="legacy"))
    for name in ("shop", "team", "old"):
        subprocess.run(["git", "init", "-q", str(tmp_path / name)], check=True)
        git.exclude_engine_files(str(tmp_path / name))
    read = lambda n: (tmp_path / n / ".git" / "info" / "exclude").read_text()
    assert "keel v2 engine files" not in read("shop")
    assert "keel v2 engine files" not in read("team")
    assert "keel v2 engine files" in read("old")


def test_a_project_added_since_the_last_answer_is_found_at_once(tmp_path, monkeypatch):
    calls = []
    first = rows(tmp_path, shop="store")
    later = first + rows(tmp_path, new="store")

    def fetch():
        calls.append(1)
        return later

    projects.load(first)
    monkeypatch.setattr(projects, "_fetch", fetch)
    monkeypatch.setattr(projects, "_loaded", projects._loaded - 2 * projects.MISS_RETRY)
    hit = projects.of(tmp_path / "new")
    assert hit is not None and hit.mode == "store" and len(calls) == 1
    assert projects.of(tmp_path / "elsewhere") is None and len(calls) == 1   # a second miss right after: no new call


def test_a_failed_call_at_start_is_asked_again_soon(tmp_path, monkeypatch):
    answers = [None, rows(tmp_path, shop="store")]
    monkeypatch.setattr(projects, "_fetch", lambda: answers.pop(0) if answers else rows(tmp_path, shop="store"))
    monkeypatch.setenv("KEEL_STORAGE_DEFAULT", "store")
    assert projects.of(tmp_path / "shop") is None and not projects.reachable()      # the api was not up yet
    monkeypatch.setattr(projects, "_failed", projects._failed - 1.0)                # a moment later
    hit = projects.store_for_write(tmp_path / "shop")                               # a write asks once more
    assert hit is not None and hit.mode == "store"


def test_a_project_is_found_by_its_real_path_and_by_a_link(tmp_path):
    real = tmp_path / "real" / "shop"
    real.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "real")
    projects.load([{"id": "shop", "root": str(link / "shop"), "storage": "store"}])   # added by the linked path
    assert projects.of(real / "src").id == "shop"                                      # named by its real path
    assert projects.of(link / "shop" / "src").id == "shop"
    assert layout.keel_file(real, ".keel/specs/a.md").parts[-4:] == ("shop", "docs", "specs", "a.md")
