"""The run ladder (keel v1 skills/init/references/ladder.md): twelve rungs, cheapest first.

    rung = {n, name, cmd, status: pass|fail|fixing|waiting|skipped, detail?}

Each rung must pass before the next runs; rungs after a failure stay "waiting". A rung with no
command is "skipped". Rungs 7-11 are optional: they run only when `.keel/config.yml` names their
command. Simulated mode (fake models) runs nothing and is deterministic: a rung with a command
passes, one without is skipped. Rung 12 (keel's guard hook refuses a forbidden edit) always runs for
real. On a retry the rung that failed last time shows as "fixing" while it runs again. The result
goes to `.keel/ladder.json` ({at, rungs}).

A rung the user excluded (`setup.ladder_exclude: [n]`) or accepted as not checked (`setup.not_checked: [n]`) in
`.keel/config.yml` is skipped and says so. A fast init (`reuse`) passes a rung that passed last time with the same
command without running it again; the guard self-test always runs.

0.18.57 a project whose commands run in a docker compose service: rung 1 checks docker instead of the stack's runtime
(php lives in the container), and the services rung runs right after it (the container must be up before the first
command that execs into it). An init answer "services: use <compose file>" starts them when commands.services is empty.
"""

from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .. import hook, layout, rules
from ..tools import git, testcmd

NAMES = ["Toolchain", "Dependencies resolve", "Frontend dependencies", "Both apps compile", "Frontend typecheck",
         "Unit tests", "A container-backed test", "Services up and healthy", "API boots and is healthy",
         "Frontend serves", "Smoke check", "Hook self-test"]
OPTIONAL = {7, 8, 9, 10, 11}
CONFIG_KEY = {2: "deps_api", 3: "deps_web", 4: "api_compile", 5: "web_typecheck", 6: "unit_tests", 7: "testcontainers_test",
              8: "services", 9: "api_health_check", 10: "web_health_check", 11: "smoke"}
FILE = "ladder.json"
SELF_TEST = "keel guard self-test (an edit the phase forbids must be refused)"


def _custom(root: str) -> dict:
    """Commands from the project's own .keel/config.yml (not keel's defaults)."""
    if not layout.keel_file(root, ".keel/config.yml").is_file():
        return {}
    return rules.load_config(root).get("commands") or {}


def _toolchain(root: str, boxed: bool = False) -> list[str]:
    r = Path(root)
    need = ["git"]
    if boxed:
        # the stack's runtime lives in the container the commands exec into: keel needs docker, not php
        return need + ["docker"]
    if (r / "gradlew").exists() or (r / "pom.xml").exists():
        need.append("java")
    if (r / "package.json").exists():
        need.append("node")
    if (r / "pyproject.toml").exists() or (r / "setup.py").exists():
        need.append("python3")
    # keel 0.18.22 the runtimes the project's stacks name in setup.apt (php for php8.3-cli, go for golang-go)
    need += [t["program"] for t in _stack_tools(root) if t["program"] not in need]
    return need


def _stack_tools(root: str) -> list[dict]:
    from . import stack_setup

    try:
        return stack_setup.toolchain(root)
    except Exception:       # noqa: BLE001 - an unreadable stack never hides the rest of the toolchain check
        return []


def _missing(root: str, missing: list[str]) -> str:
    """Rung 1's detail: what is missing, and for a stack's runtime what keel does about it (keel installs it at start,
    or the person installs it in native mode) instead of a bare name."""
    from . import stack_setup

    by = {t["program"]: t for t in _stack_tools(root)}
    lines = ["missing: " + ", ".join(missing)]
    lines += [stack_setup.toolchain_problem(by[m]) for m in missing if m in by]
    return "\n".join(lines)


def _boxed(c: dict) -> bool:
    from . import container

    return any(isinstance(c.get(k), str) and container.exec_of(c[k]) for k in container.TEST_KEYS)


def plan(root: str, commands: dict | None = None) -> list[dict]:
    """Every rung with the command it would run (None = skipped), nothing run. `commands`: the commands to plan with
    instead of .keel/config.yml's (init's plan, before the config is written)."""
    from . import init_gates

    r = Path(root)
    c = dict(commands) if commands is not None else _custom(root)
    if not c.get("services"):
        c["services"] = init_gates.services_command(root, (rules.load_config(root) or {}).get("init"))
    boxed = _boxed(c)
    cmds: dict[int, str | None] = {n: c.get(k) for n, k in CONFIG_KEY.items()}
    if not cmds[2]:
        if (r / "gradlew").exists():
            cmds[2] = "./gradlew -q help"
        elif (r / "uv.lock").exists():
            cmds[2] = "uv sync --frozen"
    if not cmds[3] and (r / "package.json").exists():
        lock = {"pnpm-lock.yaml": "pnpm install --frozen-lockfile", "yarn.lock": "yarn install --frozen-lockfile",
                "package-lock.json": "npm ci"}
        cmds[3] = next((v for f, v in lock.items() if (r / f).exists()), None)
    if not cmds[4] and (r / "pyproject.toml").exists() and (r / "src").is_dir():
        cmds[4] = "python3 -m compileall -q src"
    if not cmds[6]:
        cmds[6] = c.get("api_test_module") or testcmd.command_for(root)
    out = [{"n": 1, "name": NAMES[0], "cmd": "check: " + ", ".join(_toolchain(root, boxed)), "status": "waiting"}]
    for n in range(2, 12):
        rung = {"n": n, "name": NAMES[n - 1], "cmd": cmds.get(n), "status": "waiting"}
        # which .keel/config.yml command this rung runs, if any: it runs in its part's folder (see run)
        key = CONFIG_KEY.get(n) if c.get(CONFIG_KEY.get(n)) else ("api_test_module" if n == 6 and c.get("api_test_module") else None)
        if key and c.get(key) == cmds.get(n):
            rung.update(key=key, configured=True)
        out.append(rung)
    out.append({"n": 12, "name": NAMES[11], "cmd": SELF_TEST, "status": "waiting"})
    setup = (rules.load_config(root) or {}).get("setup") or {}
    excluded = {int(n) for n in setup.get("ladder_exclude") or [] if str(n).isdigit()}
    unchecked = {int(n) for n in setup.get("not_checked") or [] if str(n).isdigit()}
    for rung in out:
        if rung["n"] in excluded | unchecked and rung["n"] != 12:
            rung["status"] = "skipped"
            rung["detail"] = "excluded in setup.ladder_exclude" if rung["n"] in excluded else \
                "accepted as not checked (setup.not_checked)"
        elif not rung["cmd"]:
            rung["status"] = "skipped"
            rung["detail"] = ("optional: no commands." + CONFIG_KEY[rung["n"]] + " in .keel/config.yml") if rung["n"] in OPTIONAL \
                else "no command for this stack"
    if boxed and cmds.get(8):
        out.insert(1, out.pop(next(i for i, x in enumerate(out) if x["n"] == 8)))
    return out


def previous(root: str) -> list[dict]:
    try:
        return json.loads(layout.keel_file(root, ".keel/" + FILE).read_text()).get("rungs") or []
    except (OSError, json.JSONDecodeError, AttributeError):
        return []


def save(root: str, rungs: list[dict]):
    f = layout.keel_file(root, ".keel/" + FILE, write=True)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rungs": rungs}, indent=2) + "\n")


def run(root: str, simulate: bool, runner: Callable[[str, str], tuple[int, str]], reuse: bool = False,
        progress: Callable[..., None] | None = None) -> tuple[bool, list[dict]]:
    """Run the ladder. `runner(root, cmd) -> (exit code, output)`. Returns (all required rungs passed, rungs).
    reuse (a fast init): a rung that passed last time with the same command passes again without running."""
    rungs = plan(root)
    before = previous(root)
    failed_before = {r["n"] for r in before if r.get("status") in ("fail", "fixing")}
    passed_before = {(r["n"], r.get("cmd")) for r in before if r.get("status") == "pass"} if reuse else set()
    ok = True
    for rung in rungs:
        if rung["status"] == "skipped":
            continue
        if not ok:
            rung["detail"] = "waits for the rung that failed"
            continue
        if rung["n"] in failed_before:
            rung["status"] = "fixing"
            save(root, rungs)
        if rung["n"] == 1:
            missing = [t for t in _toolchain(root, _boxed(_custom(root))) if not simulate and not shutil.which(t)]
            rung["status"], rung["detail"] = ("fail", _missing(root, missing)) if missing else ("pass", "found")
        elif (rung["n"], rung["cmd"]) in passed_before and rung["n"] != 12:
            rung["status"], rung["detail"] = "pass", "passed before with this command (fast init re-used it)"
        elif rung["n"] == 12:
            # Real in simulated mode too: it is cheap, and a guard that does not work must stop the setup.
            passed, rung["detail"] = hook.self_test(root)
            rung["status"] = "pass" if passed else "fail"
        elif simulate:
            rung["status"], rung["detail"] = "pass", "simulated"
        else:
            # a command from .keel/config.yml runs in its part's folder (backend.dir / frontend.dir), like keel v1
            rel = testcmd.dir_for_key(root, rung.get("key")) if rung.get("configured") else ""
            # 0.18.15 each command shows live on the step's job: which rung, the command, then how it ended
            label = f"rung {rung['n']}/{len(rungs)} · {rung['name']}"
            if progress:
                progress(f"{label}: $ {rung['cmd']}", tool="ladder", command=rung["cmd"])
            t0 = time.monotonic()
            code, out = runner(str(Path(root) / rel) if rel else root, rung["cmd"])
            rung["status"] = "pass" if code == 0 else "fail"
            rung["detail"] = f"exit {code}" + (f": {out.strip()[-400:]}" if code else "")
            # 0.18.17 git failed because the folder is a worktree whose repository keel cannot see: say that plainly
            hint = git.unseen_gitdir_hint(root) if code and "not a git repository" in (out or "") else None
            if hint:
                rung["detail"] += f"\n{hint}"
            if progress:
                progress(f"{label}: {'passed' if code == 0 else f'failed (exit {code})'}", tool="ladder", command=rung["cmd"],
                         ok=code == 0, ms=int((time.monotonic() - t0) * 1000), output=out.strip()[-4000:] or None)
        if rung["status"] == "fail":
            ok = False
    save(root, rungs)
    return ok, rungs
