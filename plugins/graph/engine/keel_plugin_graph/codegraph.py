"""CodeGraph (@colbymchenry/codegraph, MIT): a local index of a project's symbols, calls and imports that agents query
through its MCP server instead of grep and whole-file reads.

    codegraph init -y <root>        first index (writes <root>/.codegraph/codegraph.db)
    codegraph index -q <root>       full rebuild
    codegraph sync -q <root>        incremental update since the last index (cheap)
    codegraph status --json <root>  {initialized, fileCount, nodeCount, nodesByKind, journalMode, ...}
    codegraph serve --mcp --path <root> --no-watch     the MCP server agents get

Everything here is best effort: no binary, a timeout or a broken index never fails a flow (agents fall back to grep).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

from keel_engine import config
from keel_engine.tools import git

log = logging.getLogger(__name__)

DIR = ".codegraph"
INDEX_TIMEOUT = int(os.environ.get("KEEL_CODEGRAPH_TIMEOUT", "900"))
SYNC_TIMEOUT = 120
# The MCP tools agents see. Measured on ludus (Haiku explorer, 2+2 runs): codegraph_explore returns 10-17k characters
# per call even with maxFiles 1-2 and agents still read the files afterwards, so it cost ~38% MORE tokens than no
# graph. The lookups are small (search: locations only; callers/callees/impact: lists), so those are the default.
# Lookup-only was measured too (2 runs: 196k, 158k vs 95k, 155k without). 0.33 every agent's code_graph is on: the
# search is a base tool next to Grep (harness/tools.py BASE_MCP), the others load on demand; turn it off per agent in
# the Agents drawer.
MCP_TOOLS = os.environ.get("KEEL_CODEGRAPH_TOOLS", "search,callers,callees,impact")
QUIET = {"CODEGRAPH_TELEMETRY": "0", "DO_NOT_TRACK": "1", "CODEGRAPH_NO_UPDATE_CHECK": "1"}
# CodeGraph's own words for a database it cannot open or lock where it is.
DB_TROUBLE = re.compile(r"sqlite|disk i/o|database is locked|readonly database|locking protocol|SQLITE_", re.I)

_syncing: set[str] = set()
_lock = threading.Lock()


def binary() -> str | None:
    return os.environ.get("KEEL_CODEGRAPH_BIN") or shutil.which("codegraph")


def env() -> dict:
    # The CLI commands run in the foreground and never leave a background daemon behind.
    return {**os.environ, **QUIET, "CODEGRAPH_NO_DAEMON": "1"}


def run(root: str, *args: str, timeout: int = INDEX_TIMEOUT) -> subprocess.CompletedProcess:
    exe = binary()
    if not exe:
        raise FileNotFoundError("codegraph is not installed")
    return subprocess.run([exe, *args], cwd=root, capture_output=True, text=True, timeout=timeout, env=env())


# ------------------------------------------------------------------ #246 a store project: keel's own checkout

GRAPH = "_graph"


def graph_root(root: str) -> str:
    """The folder keel indexes for `root`. CodeGraph keeps its index inside the folder it indexes, so for a project
    whose files keel keeps in its own storage (store mode, issue #246) keel never indexes the project folder: it keeps
    one detached checkout of the project's HEAD in its worktrees folder (<worktrees>/<project>/_graph) and indexes that.
    A flow worktree of such a project is keel's own folder already and is indexed where it is. Any other project:
    `root` as before."""
    try:
        from keel_engine import projects

        hit = projects.of(root)
    except Exception:  # noqa: BLE001 - no answer: as before
        return root
    if hit is None or not projects.stored(hit.mode) or os.path.realpath(os.path.abspath(root)) != hit.root:
        return root
    return str(Path(hit.worktrees) / GRAPH)


def follow_head(root: str) -> str | None:
    """#246 make or move keel's `_graph` checkout to the project's HEAD (no change to the project's working tree;
    git records the checkout under .git/worktrees, which the plan allows). The checkout's folder, or None when the
    project is not a store project or git cannot."""
    target = graph_root(root)
    if target == root:
        return None
    head = git.git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    sha = head.stdout.strip() if head.returncode == 0 else ""
    if not sha:
        return None
    if not (Path(target) / ".git").exists():
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        git.git(root, "worktree", "prune")         # a _graph folder deleted by hand (or a wiped volume) stays registered
        r = git.git(root, "worktree", "add", "-q", "--detach", target, sha)
    else:
        r = git.git(target, "checkout", "-q", "--force", "--detach", sha)
    if r.returncode != 0:
        log.info("code graph checkout %s could not follow %s: %s", target, root, (r.stderr or r.stdout).strip()[-300:])
        return None
    return target


def has_index(root: str) -> bool:
    return (Path(graph_root(root)) / DIR / "codegraph.db").is_file()


def status(root: str) -> dict:
    """`codegraph status --json`, plus `symbols` (everything but files and imports). {} when it cannot tell."""
    try:
        g = graph_root(root)
        r = run(g, "status", "--json", g, timeout=60)
        data = json.loads(r.stdout[r.stdout.find("{"):]) if "{" in r.stdout else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    kinds = data.get("nodesByKind") if isinstance(data.get("nodesByKind"), dict) else {}
    nodes = int(data.get("nodeCount") or 0)
    data["symbols"] = sum(int(v or 0) for k, v in kinds.items() if k not in ("file", "import")) if kinds else nodes
    return data


def sync(root: str) -> bool:
    if not binary() or not has_index(root):
        return False
    g = follow_head(root) or graph_root(root)      # #246 a store project: its checkout follows HEAD first
    try:
        return run(g, "sync", "-q", g, timeout=SYNC_TIMEOUT).returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("codegraph sync in %s failed: %s", root, exc)
        return False


def sync_later(root: str) -> None:
    """Bring the index up to date in the background (flow start, after a keel commit). One sync per folder at a time."""
    if not binary() or not has_index(root):
        return
    with _lock:
        if root in _syncing:
            return
        _syncing.add(root)

    def go():
        try:
            sync(root)
        finally:
            with _lock:
                _syncing.discard(root)

    threading.Thread(target=go, name="codegraph-sync", daemon=True).start()


def server_spec(root: str) -> dict:
    """The MCP server entry. Not CODEGRAPH_NO_DAEMON: parallel agents on one project share one server process
    (with it, a second `serve --mcp` exits on the writer lock)."""
    return {"name": "codegraph", "command": binary() or "codegraph", "args": ["serve", "--mcp", "--path", root, "--no-watch"],
            "cwd": root, "env": {**QUIET, "CODEGRAPH_NO_DAEMON": "0", "CODEGRAPH_MCP_TOOLS": MCP_TOOLS}}


def mcp_spec(root: str) -> dict | None:
    """The code graph's MCP server (`codegraph serve --mcp`, cwd = the project) when keel indexed this folder and the
    index is ready; None otherwise (agents then find their way with grep)."""
    from keel_engine.runtime import scan

    if not root or not binary() or not has_index(root):
        return None
    try:
        if not scan.ready(root):
            return None
    except Exception as exc:  # the engine DB is busy or gone: no graph this time, never a failed step
        log.info("code graph readiness unknown for %s: %s", root, exc)
        return None
    return server_spec(graph_root(root))


# ------------------------------------------------------------------ the index, at a project scan (keel's runtime/scan.py)

def _move_index(project: str, root: str) -> str:
    """Keep the index under $KEEL_DATA/index/<project> and link <root>/.codegraph to it."""
    target = config.data_dir() / "index" / re.sub(r"[^A-Za-z0-9_.-]", "_", project)
    link = Path(root) / DIR
    if link.is_symlink() or link.is_file():
        link.unlink()
    elif link.is_dir():
        shutil.rmtree(link, ignore_errors=True)
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target, target_is_directory=True)
    return str(target)


# The api (IndexEvents.kt) and the web (IndexStatus.tsx) know this text by its first words: no "Index failed" alarm.
NOT_INSTALLED = "CodeGraph is not installed on this keel (agents use grep instead)."


def index(project: str, root: str, rebuild: bool = False) -> dict:
    """{ok, files, symbols, index_dir, error}: codegraph init, sync or (rebuild) index. Blocking (subprocesses); the
    scan runs it in a worker thread. If CodeGraph cannot keep its SQLite database in the project (a file system without
    the locks it needs), the index moves to $KEEL_DATA/index/<project> and <project>/.codegraph becomes a link to it."""
    if not binary():
        # keel's Docker image always has it; a native keel without npm and the keel app do not: that is no failure
        return {"ok": False, "error": NOT_INSTALLED}
    if graph_root(root) != root:
        # #246 a store project: index keel's own checkout of HEAD, never the project folder (no exclude line either)
        checkout = follow_head(root)
        if checkout is None:
            return {"ok": False, "error": "keel could not make its checkout of this project for the code graph."}
        root = checkout
    else:
        git.exclude(root, [f"{DIR}/"], "keel v2 code graph index")
    index_dir = str((Path(root) / DIR).resolve())

    def attempt() -> subprocess.CompletedProcess:
        if not has_index(root):
            return run(root, "init", "-y", root)
        return run(root, "index", "-q", root) if rebuild else run(root, "sync", "-q", root)

    try:
        r = attempt()
        if r.returncode != 0 and DB_TROUBLE.search(r.stderr + r.stdout):
            log.warning("codegraph cannot keep its index in %s; moving it to the data folder", root)
            index_dir = _move_index(project, root)
            r = attempt()
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Indexing took longer than {INDEX_TIMEOUT}s and was stopped.", "index_dir": index_dir}
    except OSError as exc:
        return {"ok": False, "error": f"Could not run codegraph: {exc}", "index_dir": index_dir}
    if r.returncode != 0:
        why = [x for x in (r.stderr or r.stdout).splitlines() if x.strip()][-3:]
        return {"ok": False, "error": "codegraph failed: " + (" ".join(why) or f"exit {r.returncode}")[:500], "index_dir": index_dir}
    from keel_engine.tools import agent_user

    agent_user.shared(index_dir)        # 0.21.3 the agents' codegraph MCP server reads it as the agents' user
    st = status(root)
    if st and st.get("initialized") is False:
        return {"ok": False, "error": "codegraph finished but wrote no index.", "index_dir": index_dir}
    return {"ok": True, "files": int(st.get("fileCount") or 0), "symbols": int(st.get("symbols") or 0), "index_dir": index_dir}
