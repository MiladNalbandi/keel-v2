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


@pytest.mark.parametrize("name", [".keel/specs/../specs/z.md", "foo/../.keel/specs/z.md", "./.keel/specs/z.md"])
def test_any_spelling_of_a_keel_path_goes_to_the_store_never_into_the_project(tmp_path, name):
    root, st, _ = store(tmp_path)
    box = ToolBox(str(root), "spec")
    out = box.write_file(name, "# Z\n")
    assert "REFUSED" not in out and (st / "docs" / "specs" / "z.md").read_text() == "# Z\n"
    assert not (root / ".keel").exists()


def test_an_absolute_project_keel_path_goes_to_the_store_too(tmp_path):
    root, st, _ = store(tmp_path)
    box = ToolBox(str(root), "spec")
    box.write_file(str(root / ".keel" / "specs" / "y.md"), "# Y\n")
    assert (st / "docs" / "specs" / "y.md").read_text() == "# Y\n" and not (root / ".keel").exists()


@pytest.mark.parametrize("name", [".keel/worktrees/x/a.md", ".keel"])
def test_a_keel_path_that_is_no_keel_file_is_refused_in_a_store_project(tmp_path, name):
    root, _, _ = store(tmp_path)
    box = ToolBox(str(root), "spec")
    assert box._resolve(name) is None
    assert box.write_file(name, "x").startswith("REFUSED")
    assert not (root / ".keel").exists()


def test_glob_and_grep_search_the_project_folder_only(tmp_path):
    root, st, _ = store(tmp_path)
    (st / "docs" / "specs").mkdir(parents=True, exist_ok=True)
    (st / "docs" / "specs" / "a.md").write_text("needle\n")
    (root / "src.py").write_text("needle = 1\n")
    box = ToolBox(str(root), "spec")
    for out in (box.glob("*.md", ".keel/specs"), box.glob("*.md", str(st / "docs" / "specs")),
                box.grep("needle", ".keel/specs")):
        assert out.startswith("ERROR:") and "searches the project folder only" in out
    assert "src.py" in box.grep("needle")



def test_a_keel_path_of_a_folder_keel_does_not_know_is_refused_when_new_projects_use_the_store(tmp_path, monkeypatch):
    monkeypatch.setenv("KEEL_STORAGE_DEFAULT", "store")
    root = tmp_path / "unknown"
    root.mkdir()
    box = ToolBox(str(root), "spec")
    assert box._resolve(".keel/specs/a.md") is None            # refused, never a .keel in the folder
    assert box._resolve("src/a.py") is not None
