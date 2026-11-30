"""The CI/CD plugin's tools in keel's own MCP server (keel2 mcp, keel_engine/mcp_server.py): through keel's api, under
keel's rules. The re-run is out of band (keel_engine/mcp_confirm.py): the call returns a token at once and runs after the
person's OK in keel's Inbox (#227)."""

from __future__ import annotations

from mcp.server.fastmcp import Context
from keel_engine.mcp_server import ApiError, KeelApi, _plugin_on, _project, refusal


def ci_runs(api: KeelApi, project: str | None = None, branch: str | None = None) -> str:
    from .tools import runs_text

    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "ci")
    return runs_text(api.get(f"/projects/{pid}/ci/runs", branch=branch))


def ci_failure(api: KeelApi, project: str | None = None, run_id: int | None = None) -> str:
    from .tools import failure_text

    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "ci")
    if not run_id:
        failed = [r for r in api.get(f"/projects/{pid}/ci/runs") or [] if r.get("failed")]
        if not failed:
            return "No failed pipeline: they pass, or none ran yet."
        run_id = failed[0]["id"]
    return failure_text(api.get(f"/projects/{pid}/ci/runs/{int(run_id)}"))


def ci_rerun(api: KeelApi, run_id: int, project: str | None = None) -> str:
    """The re-run itself: act(confirm=True) ran it after the person's OK in keel's Inbox."""
    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "ci")
    api.post(f"/projects/{pid}/ci/runs/{int(run_id)}/rerun", {})
    return f"The failed jobs of run #{int(run_id)} run again."



def ci_precheck(api: KeelApi, run_id: int, project: str | None = None) -> str | dict | None:
    """#222 why a re-run cannot work, before keel asks anyone: the plugin is off, or keel has no GitHub token."""
    pid = (_project(api, project) or {}).get("id")
    off = refusal(_plugin_on, api, pid, "ci")
    if off:
        return off
    try:
        # the CI part's own route (only set: true | false) works at --write; /api/github stays admin
        github = api.get(f"/projects/{pid}/ci/github") or {}
    except ApiError:            # a keel api before this route cannot tell: it asks as before
        github = {}
    if not github.get("set", True):
        return "keel has no GitHub token (Settings › Connections › GitHub)."
    return {"what": f"run the failed jobs of run #{int(run_id)} again", "command": f"gh run rerun {int(run_id)} --failed"}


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
    """The read tools, or (write) the acting one."""
    from mcp.types import ToolAnnotations

    if not write:
        ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

        @srv.tool(annotations=ro, structured_output=False)
        def keel_ci_runs(project: str | None = None, branch: str | None = None) -> str:
            """CI/CD plugin: the project's newest pipeline runs on GitHub Actions (workflow, branch, result, link)."""
            return guard(ci_runs, api, project, branch)

        @srv.tool(annotations=ro, structured_output=False)
        def keel_ci_failure(project: str | None = None, run_id: int | None = None) -> str:
            """CI/CD plugin: why a run failed (failed jobs, steps and the end of the log); default the newest failed run."""
            return guard(ci_failure, api, project, run_id)

        return
    rw = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
    act = _acting(srv, guard)

    @srv.tool(annotations=rw, structured_output=False)
    async def keel_ci_rerun(run_id: int, project: str | None = None, ctx: Context | None = None) -> str:
        """CI/CD plugin: run the failed jobs of a pipeline again, after the person's OK in keel's Inbox."""
        return await act(ctx, "keel_ci_rerun", "rerun the pipeline", ci_rerun, api, run_id, project, confirm=True,
                         precheck=ci_precheck)
