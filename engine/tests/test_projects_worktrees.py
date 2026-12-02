"""Issue #246 phase 3d: a store project's flow worktrees live in keel's own folder, outside the project."""

from __future__ import annotations

import shutil

import pytest

from keel_engine import projects
from keel_engine.runtime import container
from keel_engine.tools import worktrees

from test_container_toolchain import COMPOSE_ONLY_ROOT, shop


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


def store_shop(tmp_path, compose=COMPOSE_ONLY_ROOT):
    root = shop(tmp_path, compose=compose)
    projects.load([{"id": "shop", "root": str(root), "storage": "store"}])
    private = projects.store_dir("shop") / "private"
    private.mkdir(parents=True, exist_ok=True)
    shutil.move(str(root / ".keel" / "config.yml"), str(private / "config.yml"))
    shutil.rmtree(root / ".keel")
    return root


def test_a_store_projects_worktree_is_made_in_keels_folder_and_nothing_in_the_project(tmp_path):
    root = store_shop(tmp_path)
    exclude = (root / ".git" / "info" / "exclude").read_text() if (root / ".git" / "info" / "exclude").exists() else ""
    wt = worktrees.add(str(root), "flow-1", "keel/flow-1")
    assert wt["path"] == str(tmp_path / "wt-home" / "shop" / "flow-1")
    assert worktrees.project_of(wt["path"]) == str(root)
    assert not (root / ".keel").exists()
    after = (root / ".git" / "info" / "exclude").read_text() if (root / ".git" / "info" / "exclude").exists() else ""
    assert after == exclude                                   # no exclude line for a folder outside the project
    assert worktrees.seed_keel_files(str(root), tmp_path / "wt-home" / "shop" / "flow-1") == []


def test_worktree_fit_for_a_store_project_wants_keels_worktrees_folder_mounted(tmp_path):
    root = store_shop(tmp_path)
    assert container.worktree_fit(str(root))["ok"] is False           # only the project folder: as before
    home = tmp_path / "wt-home"
    with_home = COMPOSE_ONLY_ROOT.replace("      - vendor:", f"      - {home}:/worktrees\n      - vendor:")
    (root / "compose.yml").write_text(with_home)
    assert container.worktree_fit(str(root))["ok"] is True            # ${KEEL_WORKTREES} mounted
    with_base = COMPOSE_ONLY_ROOT.replace("      - vendor:", f"      - {home}/shop:/worktrees\n      - vendor:")
    (root / "compose.yml").write_text(with_base)
    assert container.worktree_fit(str(root))["ok"] is True            # this project's worktrees folder
    other = COMPOSE_ONLY_ROOT.replace("      - vendor:", f"      - {home}/other:/worktrees\n      - vendor:")
    (root / "compose.yml").write_text(other)
    assert container.worktree_fit(str(root))["ok"] is False           # another project's worktrees: not this one's
    variable = COMPOSE_ONLY_ROOT.replace("      - vendor:", "      - ${KEEL_WORKTREES}:/worktrees\n      - vendor:")
    (root / "compose.yml").write_text(variable)
    assert container.worktree_fit(str(root))["ok"] is True            # the variable keel sets for test commands
    old = COMPOSE_ONLY_ROOT.replace("      - vendor:", "      - ./.keel/worktrees:/worktrees\n      - vendor:")
    (root / "compose.yml").write_text(old)
    assert container.worktree_fit(str(root))["ok"] is False           # the old in-project folder is not used any more


def test_a_hunts_fix_flow_from_a_store_worktree_gets_its_own_worktree_of_the_project(tmp_path):
    from keel_engine.runtime import bug

    root = store_shop(tmp_path)
    hunt = worktrees.add(str(root), "hunt-1", "keel/hunt-1")["path"]
    out = bug.own_worktree(hunt, "fix", {"hunt": "h1"}, None, "Fix the cart")
    assert out is not None and out["root"].startswith(str(tmp_path / "wt-home" / "shop") + "/")
    assert worktrees.project_of(out["root"]) == str(root)


def test_project_of_an_unknown_id_in_keels_worktrees_folder_is_none(tmp_path):
    store_shop(tmp_path)
    assert worktrees.project_of(str(tmp_path / "wt-home" / "nobody" / "flow-1")) is None
