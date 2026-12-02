"""Issue #246 phase 3g: a CLI agent works on the disk, so for a store project its prompts name keel's files by their real
path in keel's storage, and the hook refuses a write into <project>/.keel/… with that path."""

from __future__ import annotations

import pytest

from keel_engine import hook, layout, projects
from keel_engine.runtime import prompts

from test_hook import ctx_file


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


def store(tmp_path, mode="store"):
    root = tmp_path / "shop"
    root.mkdir()
    projects.load([{"id": "shop", "root": str(root), "storage": mode}])
    return root, projects.store_dir("shop")


def test_agent_path_is_the_store_path_for_a_store_project_and_as_given_otherwise(tmp_path):
    root, st = store(tmp_path)
    assert layout.agent_path(root, ".keel/specs") == str(st / "docs" / "specs")
    assert layout.agent_path(root, ".keel/knowledge/") == str(st / "docs" / "knowledge")
    assert layout.agent_path(root, "docs/specs") == "docs/specs"
    assert layout.agent_path(tmp_path / "plain", ".keel/specs") == ".keel/specs"


def test_a_store_projects_spec_prompt_names_the_store_folder(tmp_path):
    root, st = store(tmp_path)
    p = prompts.task_prompt(agent="explorer", phase="spec", step_name="spec", title="Cart", root=str(root), ac=None,
                            acs=[{"id": "AC-1", "title": "works"}], feedback=None)
    assert f"Write the spec under {st / 'docs' / 'specs'}/" in p
    assert "under .keel/specs/" not in p


def test_a_legacy_projects_spec_prompt_is_as_before(tmp_path):
    root, _ = store(tmp_path, mode="legacy")
    p = prompts.task_prompt(agent="explorer", phase="spec", step_name="spec", title="Cart", root=str(root), ac=None,
                            acs=[{"id": "AC-1", "title": "works"}], feedback=None)
    assert "Write the spec under .keel/specs/" in p


def test_the_hook_refuses_a_write_into_the_projects_keel_folder_and_names_the_store(tmp_path):
    root, st = store(tmp_path)
    ctx = ctx_file(tmp_path, root, "spec")
    import json

    why = hook.decide("Write", {"file_path": str(root / ".keel" / "specs" / "a.md"), "content": "x"},
                      json.loads(open(ctx).read()))
    assert why and str(st / "docs" / "specs" / "a.md") in why
    assert hook.decide("Write", {"file_path": str(st / "docs" / "specs" / "a.md"), "content": "x"},
                       json.loads(open(ctx).read())) is None


def _decide(tmp_path, root, phase, tool, path):
    import json

    ctx = ctx_file(tmp_path, root, phase)
    return hook.decide(tool, {"file_path": str(path), "content": "x"}, json.loads(open(ctx).read()))


@pytest.mark.parametrize("phase", ["spec", "implement", "setup"])
@pytest.mark.parametrize("name", ["private/config.yml", "private/rules/x.yaml", "private/stacks/a.yml"])
def test_a_write_to_a_stores_config_rules_or_stacks_is_refused_by_its_real_path(tmp_path, phase, name):
    root, st = store(tmp_path)
    assert _decide(tmp_path, root, phase, "Write", st / name)


@pytest.mark.parametrize("name", [".keel/config.yml", ".keel/rules/x.yaml"])
def test_a_write_to_a_store_projects_keel_rule_file_is_refused_without_a_path_to_use(tmp_path, name):
    root, st = store(tmp_path)
    why = _decide(tmp_path, root, "spec", "Write", root / name)
    assert why and "never change" in why and str(st) not in why


def test_a_legacy_project_keel_writes_are_judged_as_before(tmp_path):
    root, _ = store(tmp_path, mode="legacy")
    assert _decide(tmp_path, root, "spec", "Write", root / ".keel" / "specs" / "a.md") is None
    assert _decide(tmp_path, root, "spec", "Write", root / ".keel" / "config.yml")


def test_a_sent_back_spec_names_its_store_path(tmp_path):
    root, st = store(tmp_path)
    (st / "docs" / "specs").mkdir(parents=True)
    (st / "docs" / "specs" / "001-cart.md").write_text("# Cart\n")
    p = prompts.task_prompt(agent="explorer", phase="spec", step_name="spec", title="Cart", root=str(root), ac=None,
                            acs=[], feedback="Add the empty cart case.", spec=".keel/specs/001-cart.md")
    store_spec = str(st / "docs" / "specs" / "001-cart.md")
    assert f"Spec: {store_spec}" in p and f"The spec {store_spec} exists" in p
    assert ".keel/specs/001-cart.md" not in p


def test_a_store_projects_knowledge_prompts_name_the_store_folder(tmp_path, monkeypatch):
    from keel_engine.runtime import knowledge

    root, st = store(tmp_path)
    (st / "docs" / "knowledge").mkdir(parents=True)
    (st / "docs" / "knowledge" / "stack.md").write_text("# stack\n")
    monkeypatch.setattr(knowledge, "enabled", lambda r: True)
    p = prompts.task_prompt(agent="librarian", phase="knowledge", step_name="knowledge", title="t", root=str(root),
                            ac=None, acs=[], feedback=None, section="stack")
    assert f"Rewrite {st / 'docs' / 'knowledge'}/stack.md" in p
