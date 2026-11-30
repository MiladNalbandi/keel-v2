"""#266 keel-gate for an agent keel did not start: a Claude Code session with keel's mod (clients/claude-code) asks keel
before each tool call, and keel answers here.

    agent's tool call ──► the mod (tool.check) ──► keel_gate_check ──► check() ──► allow | ask | deny
                                                                     └──► line()  ──► the project's History

Outside keel's own flows there is no phase, so the phase rules, lanes and rule packs (a flow's) do not apply: the call
is judged as in Safety only (rules.SAFETY_ONLY), which keeps the rules that protect data, secrets and keel itself
(rules.SAFETY_KEEP: .env files, keel's keys and rule files, git settings, force push, --no-verify, history rewrite,
immutable migrations, secrets written into files) and keel-gate's T3, which nothing switches off there. On top of the
rules, the call's safety tier (safety.judge):

    T0, T1   allow   the client's own permission rules decide next
    T2       ask     hard to undo (a push, a deploy, a command hidden in base64): the person is asked
    T3       deny    cannot be undone: refused, always (the refusal says so)

Stdlib only, plus keel_engine.rules and keel_engine.hook's decide (the same check keel's own agents get).
"""

from __future__ import annotations

import os
import re

from .. import rules
from . import Tier, judge, refusal

CLIENT = "Claude Code"
# the tools keel judges: Claude Code's own names (codex and opencode name theirs differently; hook.normalize reads them)
JUDGED = ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Read", "Grep", "Glob", "LS")
_T3_RULE = re.compile(r"so keel never runs it \(([\w.-]+), T3\)")
_KINDS = {"Read": "read", "Write": "write", "Edit": "edit", "MultiEdit": "edit", "NotebookEdit": "edit"}


def _cwd(root: str, cwd: str | None) -> str:
    """The folder the command runs in: the client's, when it is a folder; else the project's."""
    return cwd if isinstance(cwd, str) and cwd and os.path.isdir(cwd) else root


def check(root: str, tool: str, ti: dict, cwd: str | None = None) -> dict:
    """keel's verdict on one call: {decision, tier, rule, reason, judged, rules}. `judged` is False for a tool keel
    does not judge (the client's own rules decide)."""
    if tool not in JUDGED or not isinstance(ti, dict):
        return {"decision": "allow", "tier": None, "rule": None, "reason": None, "judged": False,
                "rules": rules.SAFETY_ONLY}
    from ..hook import decide

    where = _cwd(root, cwd)
    ctx = {"root": root, "phase": "none", "rules_mode": rules.SAFETY_ONLY, "_cwd": where}
    try:
        refused = decide(tool, ti, ctx)
    except Exception as exc:  # noqa: BLE001 - a check that fails refuses a change and lets a read through
        refused = None if tool in ("Read", "Grep", "Glob", "LS") else f"keel could not check this call ({type(exc).__name__})."
    risk = judge(tool, ti, where)
    tier = f"T{int(risk.tier)}" if risk is not None else None
    if refused:
        t3 = _T3_RULE.search(refused)
        return {"decision": "deny", "tier": "T3" if t3 else tier, "rule": t3.group(1) if t3 else "keel-rules",
                "reason": refused, "judged": True, "rules": rules.SAFETY_ONLY}
    if risk is not None and risk.tier >= Tier.T3:
        # keel-gate's T3 is never run, also where no rule refused it (a read keel's rules let through)
        return {"decision": "deny", "tier": tier, "rule": risk.rule, "reason": refusal(risk), "judged": True,
                "rules": rules.SAFETY_ONLY}
    if risk is not None and risk.tier >= Tier.T2:
        why = risk.reason + (f" {risk.undo}" if risk.undo else "")
        return {"decision": "ask", "tier": tier, "rule": risk.rule, "reason": f"keel-gate {tier}: {why}",
                "judged": True, "rules": rules.SAFETY_ONLY}
    return {"decision": "allow", "tier": tier, "rule": risk.rule if risk is not None else None,
            "reason": risk.reason if risk is not None else None, "judged": True, "rules": rules.SAFETY_ONLY}


def _subject(tool: str, ti: dict) -> tuple[str, str | None]:
    """(the line's text, its path): the command for Bash, the pattern for a search, else the file."""
    path = str(ti.get("file_path") or ti.get("notebook_path") or ti.get("path") or "") or None
    if tool == "Bash":
        return str(ti.get("command") or "")[:2000], None
    if tool in ("Grep", "Glob"):
        return str(ti.get("pattern") or "")[:500], path
    return path or "", path


def line(verdict: dict, tool: str, ti: dict, client: str = CLIENT, at: str | None = None) -> dict | None:
    """The History line of one judged call (safety/recorder.py's format, source "client"), or None when keel did not
    judge it. The line says what keel decided; whether the call then ran is the client's."""
    if not verdict.get("judged"):
        return None
    from ..events import now

    text, path = _subject(tool, ti)
    action = str(verdict.get("decision") or "allow")
    return {"at": at or now(), "thread": None, "step": "", "agent": str(client or CLIENT)[:60],
            "rules": verdict.get("rules"), "source": "client", "kind": _KINDS.get(tool, "tool"), "tool": tool,
            "server": None, "text": text, "path": path, "action": action, "ok": action != "deny",
            "tier": verdict.get("tier"), "rule": verdict.get("rule"),
            "reason": (str(verdict.get("reason"))[:1000] if verdict.get("reason") else None), "undo": None}
