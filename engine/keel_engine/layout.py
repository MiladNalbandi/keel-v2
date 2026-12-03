"""Where keel keeps its files in a project: keel v1's `layout:` key in .keel/config.yml (keel v1 0.79).

  repo      the spec folder from `specs.dir`, else docs/specs or specs; docs/knowledge, docs/adr, docs/RUNNING.md
            and a block in CLAUDE.md, committed like code.
  keel      all of it under .keel/ (.keel/specs, .keel/knowledge, .keel/adr, .keel/RUNNING.md, .keel/CLAUDE.md),
            hidden from git through .git/info/exclude.
  external  the same paths, but .keel is a symlink to ~/.keel/projects/<id>/ outside the clone. keel follows the
            link; when its target is not visible here (a folder keel2 did not mount) `missing` says what to do.

Without a `layout:` key (default_name): a .keel link is external, a project with keel files in docs/ stays repo,
and a new project gets NEW_PROJECT.

keel writes where the layout says. It reads from every place that exists, the layout's own first: a project that
moved half of its files (both .keel/specs and docs/specs) shows both. The api has the same resolver
(api knowledge/Layout.kt).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

LAYOUTS = ("repo", "keel", "external")
REPO = {"specs": "docs/specs", "knowledge": "docs/knowledge", "adr": "docs/adr", "runbook": "docs/RUNNING.md",
        "claude": "CLAUDE.md"}
HIDDEN = {"specs": ".keel/specs", "knowledge": ".keel/knowledge", "adr": ".keel/adr", "runbook": ".keel/RUNNING.md",
          "claude": ".keel/CLAUDE.md"}
REPO_SPEC_DIRS = ("docs/specs", "specs")
# keel's files in the repo layout's places: a project without a `layout:` key that has one of them stays `repo`
LEGACY_FILES = ("docs/specs", "docs/knowledge", "docs/adr", "docs/RUNNING.md")
# The layout of a project with no `layout:` key and no keel files yet: `.keel/` (layout keel), the user's default since
# 0.15.9, when keel's file history in the database came (these files are outside git).
NEW_PROJECT = "keel"


@dataclass(frozen=True)
class Layout:
    name: str
    specs: str                  # where a new spec goes
    knowledge: str              # where the knowledge sections go
    adr: str
    runbook: str
    claude: str                 # the file with keel's CLAUDE.md block
    spec_dirs: tuple[str, ...]  # every spec folder to read, `specs` first (it is listed even before it exists)
    knowledge_dirs: tuple[str, ...]
    adr_dirs: tuple[str, ...]
    runbooks: tuple[str, ...]   # the runbooks that exist, the layout's first
    link: str | None = None     # external: where .keel points
    missing: str | None = None  # external: the link's target is not visible here, in words

    @property
    def hidden(self) -> bool:
        """keel's files are outside git (keel, external): a docs / memory / setup commit has nothing to commit."""
        return self.name != "repo"

    def knowledge_file(self, root: str | Path, section: str) -> str:
        """The section's file to read: the layout's own, else one in another knowledge folder, else the layout's."""
        for d in self.knowledge_dirs:
            f = project_file_or_none(root, f"{d}/{section}.md")
            if f is not None and f.is_file():
                return f"{d}/{section}.md"
        return f"{self.knowledge}/{section}.md"

    def runbook_file(self) -> str:
        return self.runbooks[0] if self.runbooks else self.runbook


def raw_config(root: str | Path) -> dict:
    """The project's .keel/config.yml as written (no defaults), {} when it is missing or unreadable."""
    try:
        data = yaml.safe_load(keel_file(root, ".keel/config.yml").read_text())
    except (OSError, yaml.YAMLError, KeelPathError):
        return {}
    return data if isinstance(data, dict) else {}


def missing_text(target: str) -> str:
    return f"this project keeps keel's files in {target}; add that folder too: keel2 add {target}"


def _sub(cfg: dict, sec: str, key: str) -> str | None:
    """A folder or file the config names, relative to the project. One that is absolute, starts with ~ or climbs out
    with .. is ignored (a cloned repo's config must not point keel at files outside it)."""
    v = (cfg.get(sec) or {}).get(key) if isinstance(cfg.get(sec), dict) else None
    if not v:
        return None
    raw = str(v).strip()
    if raw.startswith(("/", "~", "\\")) or ".." in raw.replace("\\", "/").split("/"):
        return None
    return raw.strip("/") or None


def _existing(root: Path, first: str, others: tuple[str, ...] | list[str], is_file: bool = False) -> tuple[str, ...]:
    out: list[str] = [first]
    for d in others:
        f = project_file_or_none(root, d) if d else None     # a config may name a .keel path keel does not keep
        if f is not None and d not in out and (f.is_file() if is_file else f.is_dir()):
            out.append(d)
    return tuple(out)


def has_legacy_files(root: Path) -> bool:
    """keel's files sit in the repo layout's places already (docs/specs, docs/knowledge, …, or a spec in specs/)."""
    if any((root / p).exists() for p in LEGACY_FILES):
        return True
    return (root / "specs").is_dir() and any((root / "specs").glob("*.md"))


def default_name(root: Path, linked: bool, cfg: dict | None = None) -> str:
    """The layout of a project whose config has no `layout:` key: a .keel link is external (the config may sit behind
    it, out of sight), keel files in docs/ or a config that names keel's folders (specs.dir, memory.dir,
    setup.runbook) keep `repo` (existing projects never move by themselves), else the new projects' default."""
    if linked:
        return "external"
    if has_legacy_files(root) or any(_sub(cfg or {}, s, k) for s, k in (("specs", "dir"), ("memory", "dir"), ("setup", "runbook"))):
        return "repo"
    return NEW_PROJECT


def resolve(root: str | Path, cfg: dict | None = None) -> Layout:
    """The layout of the project at `root`. `cfg` is the raw config when the caller has read it already."""
    r = Path(root)
    keel = r / ".keel"
    link = missing = None
    if keel.is_symlink():
        link = os.readlink(keel)
        if not os.path.isabs(link):
            link = os.path.normpath(os.path.join(r, link))
        if not keel.is_dir():
            missing = missing_text(link)
    cfg = raw_config(r) if cfg is None else cfg
    name = str(cfg.get("layout") or "").strip()
    if name not in LAYOUTS:
        name = default_name(r, link is not None, cfg)
    if name == "repo":
        set_dir = _sub(cfg, "specs", "dir")
        specs = set_dir or next((d for d in REPO_SPEC_DIRS if (r / d).is_dir()), REPO["specs"])
        p = {**REPO, "specs": specs, "knowledge": _sub(cfg, "memory", "dir") or REPO["knowledge"],
             "runbook": _sub(cfg, "setup", "runbook") or REPO["runbook"]}
    else:
        p = dict(HIDDEN)
    spec_dirs = _existing(r, p["specs"], [_sub(cfg, "specs", "dir") or "", *REPO_SPEC_DIRS, HIDDEN["specs"]])
    knowledge_dirs = _existing(r, p["knowledge"], [REPO["knowledge"], HIDDEN["knowledge"]])
    adr_dirs = _existing(r, p["adr"], [REPO["adr"], HIDDEN["adr"]])
    runbooks = tuple(x for x in _existing(r, p["runbook"], [REPO["runbook"], HIDDEN["runbook"]], is_file=True)
                     if (f := project_file_or_none(r, x)) is not None and f.is_file())
    return Layout(name, p["specs"], p["knowledge"], p["adr"], p["runbook"], p["claude"], spec_dirs, knowledge_dirs,
                  adr_dirs, runbooks, link, missing)


EXCLUDE = ["/.keel", "/.keel/"]


def hide(root: str | Path, lay: Layout | None = None) -> bool:
    """keel and external: hide .keel/ from git for this clone only (.git/info/exclude, never committed), as keel v1
    does. True when the lines are there (added now or before); False for repo, or when root is not a git repo.
    Untracked files only: a .keel/config.yml committed before stays tracked (`git rm -r --cached .keel` untracks it)."""
    from .tools import git

    from . import projects

    lay = lay or resolve(root)
    if not lay.hidden or projects.stored(projects.mode_of(root)):  # store: nothing of keel's in the project; export:
        # its .keel/ holds only config and rules, for the team to commit
        return False
    return git.exclude(str(root), EXCLUDE, f"keel (layout {lay.name}): keel's files stay out of git")


# ------------------------------------------------------------------ keel_file: where a keel file really is (#246)

# The parts of .keel/ agents may read and write (specs, knowledge, …); every other name (config.yml, rules/, lenses/,
# dod.md, state, …) is keel's private part. docs/ is a `memory.dir` such as .keel/docs/knowledge.
STORE_DOCS = frozenset({"specs", "knowledge", "adr", "RUNNING.md", "CLAUDE.md", "hunts", "hunt", "chats", "docs"})


class KeelPathError(ValueError):
    """A logical keel path that is not one: not under .keel/, absolute, with `..`, or leaving the store by a link."""


def store_part(logical: str) -> str:
    """'docs' or 'private': where `logical` (.keel/<name>/…) goes in a store."""
    parts = logical.replace("\\", "/").split("/")
    return "docs" if len(parts) > 1 and parts[1] in STORE_DOCS else "private"


def _check_logical(logical: str) -> list[str]:
    raw = str(logical).replace("\\", "/")
    parts = raw.split("/")
    if raw.startswith("/") or parts[0] != ".keel" or any(p in ("", ".", "..") for p in parts[1:]) or raw.startswith("~"):
        raise KeelPathError(f"{logical!r} is not a path in keel's files (.keel/…)")
    return parts


def keel_file(root: str | Path, logical: str, write: bool = False) -> Path:
    """The real file of `logical`, a path as keel names it (.keel/specs/x.md, .keel/config.yml, …), for the project at
    `root` (or one of its flow worktrees).

    legacy: <root>/<logical>, as before. store: <store>/docs/<rest> for the parts agents may use (STORE_DOCS),
    <store>/private/<rest> for the others. export: as store, but config.yml and rules/ in the project's own .keel/
    (<project>/<logical>, the main folder also for a flow worktree: every worktree reads the same ones). `..`, absolute paths and links that leave the store are refused. With
    `write`, a project keel cannot place (api down, or not a project while new projects use the store) raises
    projects.StoreUnavailable instead of writing into the folder."""
    from . import projects

    parts = _check_logical(logical)
    if len(parts) > 1 and parts[1] == "worktrees":
        raise KeelPathError("keel's flow worktrees are not keel files: tools/worktrees.py base() says where they are")
    hit = projects.store_for_write(root) if write else projects.of(root)
    if hit is None or not projects.stored(hit.mode) or hit.store is None:
        return Path(root).joinpath(*parts)
    if projects.in_repo(hit.mode, logical):
        return Path(hit.root).joinpath(*parts)
    if write:
        projects.ensure_store(hit)
    base = hit.store / store_part(logical)
    f = base.joinpath(*parts[1:])
    real, top = os.path.realpath(f), os.path.realpath(base)
    if real != top and not real.startswith(top.rstrip(os.sep) + os.sep):
        raise KeelPathError(f"{logical!r} leaves this project's keel storage")
    return f


def project_file(root: str | Path, rel: str | Path, write: bool = False) -> Path:
    """The real file of `rel`, a path keel names relative to the project (`docs/specs/x.md`, `CLAUDE.md`,
    `.keel/specs/x.md`, a layout's `specs` folder …): keel's own `.keel/…` paths through keel_file (the store in store
    mode, issue #246), every other path in the project folder. Use it wherever keel would write `Path(root) / rel`."""
    r = str(rel).replace("\\", "/")
    if r.startswith(".keel/") and r.rstrip("/") != ".keel":
        return keel_file(root, r.rstrip("/"), write)
    return Path(root) / rel


def project_file_or_none(root: str | Path, rel: str | Path) -> Path | None:
    """project_file for reading a path someone named (a user, an agent, a flow's state): None instead of an error for
    a `.keel/…` path that is not one of keel's files (`.keel/../x`, `.keel/worktrees/…`)."""
    try:
        return project_file(root, rel)
    except KeelPathError:
        return None


def logical_of(path: str | Path) -> str | None:
    """The logical `.keel/…` path of a file in a project's store (<KEEL_DATA>/projects/<id>/docs|private/<rest>, by its
    real path), or None for any other path: so the rule guard treats a store's config and rules like .keel/'s."""
    data = os.environ.get("KEEL_DATA", "").strip()
    if not data:
        return None
    try:
        rel = Path(os.path.realpath(path)).relative_to(Path(os.path.realpath(data)) / "projects")
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) < 3 or parts[1] not in ("docs", "private"):
        return None
    logical = "/".join((".keel", *parts[2:]))
    return logical if store_part(logical) == parts[1] else None     # docs/config.yml is no keel file


def agent_path(root: str | Path, rel: str) -> str:
    """How a prompt names a keel path to an agent: `rel` as it is (legacy, export's config and rules, and every non-.keel path), the real
    path in keel's storage for a store project's .keel/… file or folder (#246): a CLI agent's own file tools work on
    the disk, so `.keel/specs` would land in the project."""
    r = str(rel).replace("\\", "/").rstrip("/")
    if not r.startswith(".keel/"):
        return str(rel)
    f = project_file_or_none(root, r)
    if f is None or f == Path(root) / r:
        return str(rel)
    return str(f)
