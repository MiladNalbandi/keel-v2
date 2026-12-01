"""The Database plugin's tools in keel's own MCP server (keel2 mcp, keel_engine/mcp_server.py): through keel's api,
under keel's rules. The acting one is out of band (keel_engine/mcp_confirm.py): keel counts the rows first (a dry run),
the call returns a token at once and runs after the person's OK in keel's Inbox (#227).

#96 on a connection whose Access is private, or when Settings › Databases keeps MCP clients to "results only to you",
the api answers a query with a result id: the client gets a link to it, never the rows."""

from __future__ import annotations

import os
from urllib.parse import quote

from mcp.server.fastmcp import Context
from keel_engine.mcp_server import ApiError, KeelApi, _plugin_on, _project, refusal


ACCESS = {"none": "not offered to agents", "private": "reads whose rows go only to the person (you get a result id)",
          "read": "read only", "write_approve": "read; a change after the person's OK"}


def db_connections(api: KeelApi, project: str | None = None) -> str:
    """The connections the project uses, with where each comes from (its own or shared with every project) and what an
    agent may do there. The api leaves out those agents may not use."""
    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "db")
    rows = [d for d in api.get(f"/projects/{pid}/databases") if not d.get("overridden") and not d.get("hidden")]
    if not rows:
        return "This project has no database connection for agents (Databases)."
    label = {"postgres": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB", "sqlite": "SQLite"}
    out = []
    for d in rows:
        scope = "shared with every project" if d.get("source") == "global" else "this project's own"
        out.append(f"- {d['name']}: {label.get(d.get('driver'), d.get('driver'))}, {d.get('env')}, {scope}, "
                   f"{ACCESS.get(d.get('agent_access_effective'), 'read only')}")
    return "\n".join(out)


def db_schema(api: KeelApi, project: str | None = None, connection: str | None = None, table: str | None = None) -> str:
    from .tools import _schema_text

    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "db")
    return _schema_text(api.get(f"/projects/{pid}/db/schema", connection=connection), table or "")


def _as_tool(api: KeelApi, tool: str, client: str | None = None) -> KeelApi:
    """The api for one read tool's call, saying who asks (X-Keel-Client, X-Keel-Tool): keel's audit records a query by
    its tool and its SQL at every level (api McpAudit, keel 0.18.55)."""
    acting = getattr(api, "acting", None)
    return acting(client or getattr(api, "client", "an MCP client"), tool) if acting else api


def _client_of(ctx) -> str | None:
    try:
        params = ctx.session.client_params if ctx else None
        return params.clientInfo.name if params and params.clientInfo else None
    except Exception:  # noqa: BLE001 - only a label
        return None


def result_url(api: KeelApi, pid: str, rid: str) -> str:
    """The person's page for one private result: KEEL_PUBLIC_URL (keel2 mcp sets it), else the api's address."""
    base = (os.environ.get("KEEL_PUBLIC_URL") or api.url).rstrip("/")
    return f"{base}/#/projects/{quote(pid, safe='')}/settings/databases/results/{quote(rid, safe='')}"


def db_query(api: KeelApi, sql: str, project: str | None = None, connection: str | None = None) -> str:
    from . import private
    from .tools import query_text

    api = _as_tool(api, "keel_db_query")
    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "db")
    r = api.post(f"/projects/{pid}/db/query", {"sql": sql, "connection": connection or "", "mask": True})
    if r.get("private"):
        return private.agent_text(r, where=f"in keel, at this link (give it to them):\n{result_url(api, pid, r['id'])}")
    return query_text(r)


def db_change_precheck(api: KeelApi, sql: str, project: str | None = None, connection: str | None = None) -> str | dict | None:
    """#222 before keel asks anyone: the plugin is on, and the dry run (the api's change without `confirm`, a rolled
    back transaction) counts the rows. Its refusal (no such connection, read only, bad SQL) is the reason; else the
    card shows the rows it changes and the SQL, as the inner ask did. The count is from the dry run at ask time; a
    repeat call runs the dry run again (the rows may have changed since)."""
    pid = (_project(api, project) or {}).get("id")
    off = refusal(_plugin_on, api, pid, "db")
    if off:
        return off
    try:
        dry = api.post(f"/projects/{pid}/db/query", {"sql": sql, "connection": connection or "", "change": True})
    except ApiError as exc:
        if exc.status is not None and 400 <= exc.status < 500:
            return str(exc)
        raise
    return {"what": f"change {dry['changed']} row(s) in {dry['connection']} (counted by a dry run when keel asked)", "command": dry["sql"]}


def db_change(api: KeelApi, sql: str, project: str | None = None, connection: str | None = None) -> str:
    """The change itself: act(confirm=True) ran it after the person's OK in keel's Inbox."""
    pid = _project(api, project)["id"]
    _plugin_on(api, pid, "db")
    r = api.post(f"/projects/{pid}/db/query", {"sql": sql, "connection": connection or "", "change": True, "confirm": True})
    return f"{r['changed']} row(s) changed in {r['connection']}."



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
        def keel_db_connections(project: str | None = None) -> str:
            """Database plugin: the project's database connections (its own and the ones shared with every project), with
            the kind of database, local/test/staging/prod and what an agent may do there."""
            return guard(db_connections, api, project)

        @srv.tool(annotations=ro, structured_output=False)
        def keel_db_schema(project: str | None = None, connection: str | None = None, table: str | None = None) -> str:
            """Database plugin: the project's tables with columns, primary keys (*) and foreign keys; with `table`, one table."""
            return guard(db_schema, api, project, connection, table)

        @srv.tool(annotations=ro, structured_output=False)
        def keel_db_query(sql: str, project: str | None = None, connection: str | None = None,
                          ctx: Context | None = None) -> str:
            """Database plugin: one read-only query (SELECT, EXPLAIN, SHOW) under keel's rules: at most 200 rows and 15
            seconds; columns that hold a secret show as •••. Where the person keeps results to themselves, you get a
            result id and a link for them, not the rows."""
            return guard(db_query, _as_tool(api, "keel_db_query", _client_of(ctx)), sql, project, connection)

        return
    rx = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
    act = _acting(srv, guard)

    @srv.tool(annotations=rx, structured_output=False)
    async def keel_db_change(sql: str, project: str | None = None, connection: str | None = None, ctx: Context | None = None) -> str:
        """Database plugin: change data (INSERT, UPDATE, DELETE) on a local or test database. keel counts the rows,
        and asks the person in keel's Inbox: call again with the token after they approved it."""
        return await act(ctx, "keel_db_change", "change data in the database", db_change, api, sql, project, connection,
                         confirm=True, precheck=db_change_precheck)
