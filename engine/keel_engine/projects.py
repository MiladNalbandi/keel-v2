"""Where a project keeps keel's files: its storage mode (issue #246, docs/plans/no-keel-folder.md).

  legacy  keel's files are in the project's own .keel/ (or docs/ in layout repo): keel as before this change.
  store   keel's files are in keel's own storage, <KEEL_DATA>/projects/<project-id>/ (docs/ and private/), and keel's
          flow worktrees in a host folder keel owns (worktrees_home()/<project-id>/<name>). Nothing in the project.
  export  as store, but chosen by the team: config and rules (.keel/config.yml, .keel/rules/) live in the repo's
          .keel/ on purpose, so the team commits them (IN_REPO); everything else is in the store as for `store`.

The mode is stored once per project in the api's database (projects.storage) and never guessed from the disk: a later
`mkdir .keel`, a branch with a tracked .keel/config.yml or a worktree never changes it. The engine learns it from the
api (GET /api/projects) and keeps a small cache: an entry lives TTL seconds, and the api drops it at once
(POST /projects/storage-changed) when a project's mode changes.

of(path) answers for a project folder, a folder inside it, and one of keel's flow worktrees (tools/worktrees.py
project_of). When the api cannot be reached and nothing is cached, the answer is None with `reachable` False: callers
read as legacy then, and a write into a store is refused (StoreUnavailable) instead of landing in a wrong place.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import logging

from . import config

_log = logging.getLogger(__name__)

MODES = ("legacy", "store", "export")
STORED = ("store", "export")    # the modes with a store and keel's own worktrees folder
IN_REPO = ("config.yml", "rules")   # export: the parts of .keel/ that stay in the repo


def stored(mode: str | None) -> bool:
    """The mode keeps keel's files in a store (store, export)."""
    return mode in STORED


def in_repo(mode: str | None, logical: str) -> bool:
    """export: `logical` (.keel/config.yml, .keel/rules/…) is in the repo's .keel/, not in the store."""
    parts = str(logical).replace("\\", "/").split("/")
    return mode == "export" and len(parts) > 1 and parts[0] == ".keel" and parts[1] in IN_REPO
TTL = 30.0          # seconds an entry (or a failed api call) is trusted
MISS_RETRY = 1.0    # a path no cached project holds asks the api again after this long (a project added just now)
FAIL_RETRY = 2.0    # a failed call is asked again after this long (the api starts after the engine)
FETCH_TIMEOUT = 2.0
ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")


class StoreUnavailable(Exception):
    """keel cannot tell where this project's files are (its api is not reachable), so it does not write them."""

    def __init__(self, message: str = "keel's api is not reachable, so keel cannot tell where this project's files are.",
                 hint: str = "Start keel again (keel2 start) and try once more."):
        super().__init__(message)
        self.hint = hint


@dataclass(frozen=True)
class Project:
    id: str
    root: str               # the project folder as this keel sees it
    mode: str               # one of MODES
    store: Path | None      # store and export: <KEEL_DATA>/projects/<id>; else None
    worktrees: Path         # where keel puts this project's flow worktrees


def store_dir(pid: str) -> Path | None:
    """<KEEL_DATA>/projects/<pid>: the project's own storage (not created here); None without KEEL_DATA (a tool run
    outside keel has no storage: its default data folder would be ./.data in the current folder)."""
    if not ID.match(pid or ""):
        raise ValueError(f"{pid!r} is not a project id")
    data = os.environ.get("KEEL_DATA", "").strip()
    return Path(data).resolve() / "projects" / pid if data else None


def worktrees_home() -> Path | None:
    """The host folder keel owns for flow worktrees of `store` projects: KEEL_WORKTREES (keel2 sets it to a path on the
    person's computer, mounted at the same path in a container), else next to the data folder
    (native: ~/.keel2/<name>/worktrees); None without either (a tool run outside keel). Never creates a folder."""
    env = os.environ.get("KEEL_WORKTREES", "").strip()
    if env:
        return Path(env)
    data = os.environ.get("KEEL_DATA", "").strip()
    return Path(data).resolve().parent / "worktrees" if data else None


def default_mode() -> str:
    """The mode of a project whose row names none (every project before #246's last phase): legacy."""
    m = os.environ.get("KEEL_STORAGE_DEFAULT", "").strip()
    return m if m in MODES else "legacy"


# ------------------------------------------------------------------ the cache, fed by the api

_lock = threading.Lock()
_rows: dict[str, Project] = {}      # id -> project
_loaded = 0.0                        # when the api last answered
_failed = 0.0                        # when the api last failed (no new call for TTL seconds)


def _norm(path: str | os.PathLike) -> str:
    """The path as keel compares it: absolute, links resolved (macOS's /var is /private/var, a project may be added by
    a linked path), so the api's root and the path a tool or agent names agree."""
    return os.path.realpath(os.path.abspath(str(path)))


def _make(row: dict) -> Project | None:
    pid, root = str(row.get("id") or ""), str(row.get("root") or "")
    if not ID.match(pid) or not root:
        return None
    mode = str(row.get("storage") or "").strip() or default_mode()
    if mode not in MODES:
        mode = "legacy"
    store = store_dir(pid) if stored(mode) else None
    home = worktrees_home()
    if stored(mode) and (home is None or store is None):
        mode, store = "legacy", None                     # no place outside the project: keel as before
    wt = home / pid if stored(mode) and home is not None else Path(root) / ".keel" / "worktrees"
    return Project(pid, _norm(root), mode, store, wt)


def _fetch() -> list[dict] | None:
    """The api's project list ([{id, root, storage, ...}]), None when it cannot be reached."""
    import httpx

    url = config.api_url()
    if not url.startswith(("http://", "https://")):      # tests and tools set KEEL_API_URL=off
        return None
    try:
        r = httpx.get(url + "/api/projects", headers={"X-Keel-Token": config.internal_token()},
                      timeout=FETCH_TIMEOUT)
        if r.status_code != 200:
            _log.warning("keel's project list: the api answered %s", r.status_code)
            return None
        data = r.json()
        return data if isinstance(data, list) else None
    except Exception as exc:                             # noqa: BLE001 - any failure: not reachable
        _log.warning("keel's project list: the api cannot be reached (%s: %s)", type(exc).__name__, exc)
        return None


def load(rows: list[dict] | None = None) -> bool:
    """Fill the cache from the api (or from `rows`). False when the api could not be reached (the old cache stays)."""
    global _loaded, _failed
    data = rows if rows is not None else _fetch()
    with _lock:
        if data is None:
            _failed = time.monotonic()
            return False
        _rows.clear()
        for row in data:
            p = _make(row) if isinstance(row, dict) else None
            if p:
                _rows[p.id] = p
        _loaded, _failed = time.monotonic(), 0.0
        return True


def forget(pid: str | None = None) -> None:
    """Drop one project (its mode changed) or every entry; the next lookup asks the api again."""
    global _loaded
    with _lock:
        if pid:
            _rows.pop(pid, None)
        _loaded = 0.0


def _fresh() -> bool:
    now = time.monotonic()
    return (_loaded and now - _loaded < TTL and not _failed) or (_failed and now - _failed < FAIL_RETRY)


def _match(path: str) -> Project | None:
    """The project whose folder is `path` or holds it (the longest such folder)."""
    best = None
    for p in _rows.values():
        if path == p.root or path.startswith(p.root.rstrip(os.sep) + os.sep):
            if best is None or len(p.root) > len(best.root):
                best = p
    return best


def by_id(pid: str) -> Project | None:
    with _lock:
        hit = _rows.get(pid)
    if hit is None and (not _fresh() or _may_ask_again()):
        load()
        with _lock:
            hit = _rows.get(pid)
    return hit


def reachable() -> bool:
    """The cache has an answer from the api (now or within TTL)."""
    return bool(_loaded) and not _failed


def of(path: str | os.PathLike) -> Project | None:
    """The project `path` belongs to: a project folder, a folder in it, or one of keel's flow worktrees. None when
    keel knows no such project (or its api cannot be reached: see reachable())."""
    from .tools import worktrees

    p = _norm(path)
    main = worktrees.project_of(p)
    if main is not None:
        p = _norm(main)
    with _lock:
        hit = _match(p)
    if not _fresh() or (hit is None and _may_ask_again()):
        # stale or never asked, or a miss (a project added since the last answer): ask the api (a failure keeps the
        # old entries)
        load()
        with _lock:
            hit = _match(p)
    return hit


def _may_ask_again() -> bool:
    """A miss may ask the api again: its last answer is older than MISS_RETRY and it did not just fail."""
    now = time.monotonic()
    return now - _loaded > MISS_RETRY and not (_failed and now - _failed < FAIL_RETRY)


def mode_of(path: str | os.PathLike) -> str:
    """The storage mode of the project at `path`; the default mode when keel does not know it."""
    hit = of(path)
    return hit.mode if hit else default_mode()


def store_for_write(path: str | os.PathLike) -> Project | None:
    """The project to write keel's files for: None means write as legacy (into the project's .keel). Raises
    StoreUnavailable when keel cannot tell (api down and nothing cached) while new projects use the store, and for a
    folder that is no project when the default is store (keel never makes an empty store for an unknown folder)."""
    hit = of(path)
    if hit is not None:
        return hit if stored(hit.mode) else None
    if default_mode() != "store":
        return None
    # one more try before refusing (the api may have just started), unless the last call failed just now
    if not reachable() and not (_failed and time.monotonic() - _failed < 0.5) and load():
        hit = of(path)
        if hit is not None:
            return hit if stored(hit.mode) else None
    if not reachable():
        raise StoreUnavailable()
    raise StoreUnavailable(f"{path} is not one of keel's projects, so keel has no place for its files.",
                           "Add the folder as a project first (the Projects page, or keel2 add).")


def ensure_store(p: Project) -> None:
    """Makes a store project's folders with their modes (issue #246; docker/keel-start lock_data sets the same at
    start): the store 0710 (the agents' user passes, cannot list), docs/ group read-write with setgid (new files keep
    keel's group), private/ 0700 (keel's only). Nothing for another mode."""
    if not stored(p.mode) or p.store is None:
        return
    for folder, mode in ((p.store, 0o710), (p.store / "docs", 0o2770), (p.store / "private", 0o700)):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            os.chmod(folder, mode)
        except OSError:
            pass
    try:
        os.chmod(p.store.parent, 0o710)          # <KEEL_DATA>/projects: pass through only
    except OSError:
        pass
