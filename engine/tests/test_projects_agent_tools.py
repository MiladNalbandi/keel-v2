"""Issue #246 phase 3f: an agent's Read / Write / Edit reach a store project's keel files in keel's storage, by their
.keel/… name or their real path, and the rules judge them as .keel/… files."""

from __future__ import annotations

import pytest

from keel_engine import projects
from keel_engine.tools.agent_tools import ToolBox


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


def store(tmp_path):
    root = tmp_path / "shop"
    (tmp_path / "blog").mkdir()
    root.mkdir()
    projects.load([{"id": "shop", "root": str(root), "storage": "store"},
                   {"id": "blog", "root": str(tmp_path / "blog"), "storage": "store"}])
    for pid in ("shop", "blog"):
        projects.ensure_store(projects.by_id(pid))
    return root, projects.store_dir("shop"), projects.store_dir("blog")


def test_a_keel_path_reads_and_writes_the_store_and_nothing_in_the_project(tmp_path):
    root, st, _ = store(tmp_path)
    (st / "docs" / "specs").mkdir(parents=True)
    (st / "docs" / "specs" / "001-a.md").write_text("# A\n")
    box = ToolBox(str(root), "spec")
    assert "# A" in box.read_file(".keel/specs/001-a.md")
    assert box._resolve(".keel/specs/001-a.md") == (st / "docs" / "specs" / "001-a.md", ".keel/specs/001-a.md")
    out = box.write_file(".keel/specs/002-b.md", "# B\n")
    assert "REFUSED" not in out
    assert (st / "docs" / "specs" / "002-b.md").read_text() == "# B\n"
    assert not (root / ".keel").exists()


def test_the_real_path_in_its_own_store_counts_as_the_keel_file(tmp_path):
    root, st, other = store(tmp_path)
    box = ToolBox(str(root), "spec")
    assert box._resolve(str(st / "docs" / "specs" / "x.md")) == (st / "docs" / "specs" / "x.md", ".keel/specs/x.md")
    assert box._resolve(str(other / "docs" / "specs" / "x.md")) is None          # another project's store: outside
    assert box._resolve(str(st / "elsewhere.md")) is None


def test_the_rules_guard_a_stores_config_as_keels_rules(tmp_path):
    root, st, _ = store(tmp_path)
    box = ToolBox(str(root), "implement")
    out = box.write_file(".keel/config.yml", "commands: {}\n")
    assert out.startswith("REFUSED")
    assert not (st / "private" / "config.yml").exists()
    out = box.write_file(str(st / "private" / "rules" / "x.yaml"), "x: 1\n")
    assert out.startswith("REFUSED")


def test_a_legacy_project_is_as_before(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    box = ToolBox(str(root), "spec")
    assert box._resolve(".keel/specs/a.md") == ((root / ".keel" / "specs" / "a.md").resolve(), ".keel/specs/a.md")
