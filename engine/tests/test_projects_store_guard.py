"""Issue #246 phase 3a: a store project's config and rules are guarded like .keel/'s, cited keel files are found in
the store, and a write keel cannot place answers 409 with a hint."""

from __future__ import annotations

import pytest

from keel_engine import layout, projects, rules
from keel_engine.runtime import citations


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


def store_project(tmp_path, pid="shop"):
    root = tmp_path / pid
    root.mkdir(exist_ok=True)
    projects.load([{"id": pid, "root": str(root), "storage": "store"}])
    return root, projects.store_dir(pid)


def test_logical_of_maps_store_files_back_to_keel_paths(tmp_path):
    _, store = store_project(tmp_path)
    assert layout.logical_of(store / "private" / "config.yml") == ".keel/config.yml"
    assert layout.logical_of(store / "private" / "rules" / "a.yaml") == ".keel/rules/a.yaml"
    assert layout.logical_of(store / "docs" / "specs" / "a.md") == ".keel/specs/a.md"
    assert layout.logical_of(store / "other.md") is None
    assert layout.logical_of(tmp_path / "shop" / "src" / "a.py") is None


def test_the_guard_treats_a_stores_config_and_rules_as_keels_rules(tmp_path):
    root, store = store_project(tmp_path)
    cfg = rules.make_config({})
    cfg["root"] = str(root)
    assert rules.classify(cfg, str(store / "private" / "config.yml")) == "keel-rules"
    assert rules.classify(cfg, str(store / "private" / "rules" / "x.yaml")) == "keel-rules"
    assert rules.classify(cfg, str(store / "docs" / "specs" / "a.md")) != "keel-rules"


def test_a_shell_write_to_a_stores_config_is_caught(tmp_path):
    _, store = store_project(tmp_path)
    assert rules.rule_file_write(f"echo 'x: 1' >> {store}/private/config.yml")
    assert rules.rule_file_write(f"sed -i s/a/b/ {store}/private/rules/x.yaml")
    assert rules.rule_file_write(f"cat {store}/private/config.yml") is None
    assert rules.rule_file_write(f"echo x > {store}/docs/specs/a.md") is None


def test_a_citation_of_a_keel_file_is_found_in_the_store(tmp_path):
    root, store = store_project(tmp_path)
    (store / "docs" / "knowledge").mkdir(parents=True)
    (store / "docs" / "knowledge" / "stack.md").write_text("# stack\n")
    assert citations.resolve(str(root), ".keel/knowledge/stack.md", []) == (".keel/knowledge/stack.md", None)


def test_a_write_keel_cannot_place_answers_409_with_a_hint(tmp_path, monkeypatch, client):
    monkeypatch.setenv("KEEL_STORAGE_DEFAULT", "store")
    root = tmp_path / "loose"
    root.mkdir()
    r = client.put("/review-config", json={"root": str(root), "patch": {"depth": "full"}})
    assert r.status_code == 409, r.text
    assert "keel" in r.json()["error"] and r.json().get("hint")
    assert not (root / ".keel").exists()


def test_the_shell_guard_also_sees_keel_data_as_set_or_as_a_variable(tmp_path, monkeypatch):
    real = tmp_path / "real-data"
    real.mkdir()
    link = tmp_path / "data-link"
    link.symlink_to(real)
    monkeypatch.setenv("KEEL_DATA", str(link))          # set through a link: the raw value and the real path count
    store_project(tmp_path)
    assert rules.rule_file_write(f"echo x >> {link}/projects/shop/private/config.yml")
    assert rules.rule_file_write(f"echo x >> {real}/projects/shop/private/config.yml")
    assert rules.rule_file_write('echo x >> "$KEEL_DATA/projects/shop/private/config.yml"')
    assert rules.rule_file_write("sed -i s/a/b/ ${KEEL_DATA}/projects/shop/private/rules/x.yaml")


def test_the_shell_guard_sees_a_cd_into_a_stores_private_part(tmp_path):
    _, store = store_project(tmp_path)
    assert rules.rule_file_write(f"cd {store}/private && echo 'x: 1' >> config.yml")
    assert rules.rule_file_write(f"cd '{store}/private/' ; sed -i s/a/b/ rules/x.yaml")
    assert rules.rule_file_write(f"cd {store}/private && cat config.yml") is None
    assert rules.rule_file_write(f"cd {store}/docs && echo x >> config.yml") is None


def test_a_docs_name_in_private_or_a_private_name_in_docs_is_no_keel_file(tmp_path):
    _, store = store_project(tmp_path)
    assert layout.logical_of(store / "docs" / "config.yml") is None
    assert layout.logical_of(store / "private" / "specs" / "a.md") is None


def test_a_shorthand_citation_finds_a_store_projects_keel_doc(tmp_path):
    from keel_engine.runtime import knowledge

    root, st = store_project(tmp_path)
    (st / "docs" / "knowledge").mkdir(parents=True)
    (st / "docs" / "knowledge" / "stack.md").write_text("# stack\nline\n")
    (st / "private").mkdir(parents=True, exist_ok=True)
    (st / "private" / "config.yml").write_text("x: 1\n")
    files = knowledge.Files(str(root), [])
    assert ".keel/knowledge/stack.md" in files.disk()
    assert not any("config.yml" in f for f in files.disk())               # never the store's private part
    assert knowledge.resolve(str(root), "stack.md", files)[0] == ".keel/knowledge/stack.md"


def test_shorthand_citations_never_list_another_store_or_change_a_legacy_project(tmp_path):
    from keel_engine.runtime import knowledge

    root, st = store_project(tmp_path)
    other = tmp_path / "blog"
    other.mkdir()
    projects.load([{"id": "shop", "root": str(root), "storage": "store"},
                   {"id": "blog", "root": str(other), "storage": "store"}])
    (projects.store_dir("blog") / "docs" / "knowledge").mkdir(parents=True)
    (projects.store_dir("blog") / "docs" / "knowledge" / "theirs.md").write_text("x\n")
    assert not any("theirs.md" in f for f in knowledge.Files(str(root), []).disk())
    plain = tmp_path / "plain"
    (plain / "src").mkdir(parents=True)
    (plain / "src" / "a.py").write_text("x = 1\n")
    assert knowledge.Files(str(plain), []).disk() == ["src/a.py"]


def test_an_export_projects_config_in_the_repo_is_guarded_as_keels_rules(tmp_path):
    from keel_engine import hook

    root = tmp_path / "team"
    root.mkdir()
    projects.load([{"id": "team", "root": str(root), "storage": "export"}])
    cfg = rules.make_config({})
    cfg["root"] = str(root)
    assert rules.classify(cfg, str(root / ".keel" / "config.yml")) == "keel-rules"
    assert rules.classify(cfg, str(root / ".keel" / "rules" / "x.yaml")) == "keel-rules"
    assert hook._store_hint(str(root), ".keel/config.yml") is None          # the rule guard decides, as for legacy
    assert "instead" in hook._store_hint(str(root), ".keel/specs/a.md")     # the rest is in the store
