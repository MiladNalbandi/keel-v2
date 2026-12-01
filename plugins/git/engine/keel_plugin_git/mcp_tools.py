"""The Git plugin's tools in keel's own MCP server (keel2 mcp, keel_engine/mcp_server.py): through keel's api, under
keel's rules. The acting ones are out of band (keel_engine/mcp_confirm.py): the call returns a token at once and runs
after the person's OK in keel's Inbox (#227: no inner ask that blocks the call)."""

from __future__ import annotations

from mcp.server.fastmcp import Context
from keel_engine.mcp_server import KeelApi, _plugin_on, _project, refusal


def git_status(api: KeelApi, project: str | None = None) -> str:
    from .tools import status_text

    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "git")
    return status_text(api.get(f"/projects/{pid}/git/status"))


def pr_status(api: KeelApi, project: str | None = None) -> str:
    from .tools import pr_text

    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "git")
    return pr_text((api.get(f"/projects/{pid}/git/pr") or {}).get("pr"))


def git_act(api: KeelApi, op: str, project: str | None = None, **body) -> str:
    """The commit, push or pull request itself: act(confirm=True) ran it after the person's OK in keel's Inbox."""
    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "git")
    r = api.post(f"/projects/{pid}/git/{op}", body)
    if op == "commit":
        return f"Committed {r['sha'][:7]} {r['subject']} ({len(r['files'])} file(s))."
    if op == "push":
        return f"Pushed {r['branch']} ({r['sha'][:7]})."
    return f"{'Updated' if r.get('updated') else 'Opened'} the pull request: {r.get('url')}"



def git_precheck(api: KeelApi, op: str, project: str | None = None, **body) -> str | dict | None:
    """#222 why the call cannot work, before keel asks anyone: the plugin is off, nothing to commit, a push of the
    base branch, a pull request from the base branch. The card shows what would run."""
    pid = (_project(api, project) or {}).get("id")
    off = refusal(_plugin_on, api, pid, "git")
    if off:
        return off
    st = api.get(f"/projects/{pid}/git/status") or {}
    branch, base = st.get("branch"), st.get("base")
    if op == "commit" and not st.get("changes"):
        return "there is nothing to commit (no uncommitted change)."
    if op == "push" and branch in ("main", "master"):
        return f"keel never pushes {branch}; work on a branch."
    if op == "pr" and branch and base and branch == base:
        return f"the project is on its base branch {base}; a pull request needs another branch."
    if op == "commit":
        return {"what": "commit", "command": f"git commit -m {body.get('message', '')!r}"}
    if op == "pr":
        return {"what": "open the pull request", "command": f"open the pull request: {body.get('title', '')}"}
    return {"what": "push the branch", "command": f"git push {branch or ''}".strip()}


TOO_OLD = ("keel: this keel cannot ask the person in its Inbox before it lets a tool {what}, so nothing was done. "
           "Update keel to the version of this plugin.")


def _acting(srv, guard):
    """keel's way to run an acting tool (keel 0.16.1: who acts, and with `confirm` the person's OK through the client
    first; PartServer.act in keel_engine/mcp_server.py). #227 this tool's own ask is gone: its gate is keel's Inbox card
    (docs/plans/mcp-fewer-oks.md part A, PartServer.prechecks). A keel without it (no act, or one before part A) would
    run it without the person's OK under --yes, so the tool refuses there; it never runs ungated."""
    act = getattr(srv, "act", None)
    part_a = act is not None and bool(getattr(srv, "prechecks", False))

    async def run(ctx, name: str, what: str, fn, *a, confirm: bool = False, precheck=None, **kw) -> str:
        if not part_a:
            if confirm or act is None:
                return TOO_OLD.format(what=what)
            return await act(ctx, name, what, fn, *a, **kw)
        return await act(ctx, name, what, fn, *a, confirm=confirm, precheck=precheck, **kw)

    return run


def register(srv, api: KeelApi, guard, write: bool) -> None:
    """The read tools, or (write) the acting ones."""
    from mcp.types import ToolAnnotations

    if not write:
        ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

        @srv.tool(annotations=ro, structured_output=False)
        def keel_git_status(project: str | None = None) -> str:
            """Git plugin: the project's branch, how far it is from the base branch and its remote, and what changed."""
            return guard(git_status, api, project)

        @srv.tool(annotations=ro, structured_output=False)
        def keel_pr_status(project: str | None = None) -> str:
            """Git plugin: the branch's pull request: state, review, CI checks and review comments."""
            return guard(pr_status, api, project)

        return
    rw = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
    rx = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
    act = _acting(srv, guard)

    @srv.tool(annotations=rw, structured_output=False)
    async def keel_git_commit(message: str, project: str | None = None, ctx: Context | None = None) -> str:
        """Git plugin: commit every change (keel's secret check, the author from keel's settings), after the person's
        OK in keel's Inbox."""
        return await act(ctx, "keel_git_commit", "commit", git_act, api, "commit", project, message=message,
                         confirm=True, precheck=git_precheck)

    @srv.tool(annotations=rx, structured_output=False)
    async def keel_git_push(project: str | None = None, ctx: Context | None = None) -> str:
        """Git plugin: push the branch (never with force, never to main or master), after the person's OK."""
        return await act(ctx, "keel_git_push", "push the branch", git_act, api, "push", project, confirm=True,
                         precheck=git_precheck)

    @srv.tool(annotations=rw, structured_output=False)
    async def keel_pr_create(title: str, body: str = "", project: str | None = None, ctx: Context | None = None) -> str:
        """Git plugin: open the branch's pull request (or update its title and body), after the person's OK."""
        return await act(ctx, "keel_pr_create", "open the pull request", git_act, api, "pr", project, title=title, body=body,
                         confirm=True, precheck=git_precheck)
