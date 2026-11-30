## Why

Over MCP every call of an out-of-band tool puts a new card in keel's Inbox, and many of those cards are wasted: a
repeat call or a wrong token adds another card and no card is ever closed (#221), keel asks before it finds the call
cannot work (#222), a "no" reads like "still waiting" and the card does not say which agent asked (#226), and the part
tools block the call up to 10 minutes while keel's own tools answer at once (#227). This is part A of the reviewed plan
`docs/plans/mcp-fewer-oks.md` (sections 3.1-3.4, and the part A lines of 7, 8 and 10), issue #250.

## What Changes

- The part tools `keel_git_commit`, `keel_pr_create`, `keel_ci_rerun`, `keel_git_push` and `keel_db_change` move to
  `act(confirm=True)` and `OUT_OF_BAND`, and keep their Inbox card under `keel2 mcp --yes` (`INBOX_EVEN_WITH_YES`).
  Their inner blocking ask (`_ask_person`) is removed: they return a token at once like keel's own tools. The gateway's
  write tools keep their blocking ask (left out of part A, plan 3.3).
- One card per call: the card's key is `(project, Tokens.key)`; the engine reuses a waiting question with the same
  project and key under its lock and adds the second client to the card. The api's `Plugins.ask()` first looks up
  answered rows by key (a recent "no", an unused "allow").
- Single use on the api's approvals row: `used_at`, `POST /api/plugins/asks/{qid}/take` (atomic, `source = mcp` only),
  `POST /api/plugins/asks/{qid}/close`; both on the MCP WRITE level. `act()` runs an out-of-band call only after
  `take` said true.
- A card closes when its time ends, when every `keel2 mcp` that asked it ends, and when keel restarts
  (`ApprovalService.sync()` at start). An allow nobody used ends after 10 minutes (status `expired`).
- `precheck`: a confirm tool may say why a call cannot work before any card or token (#222).
- Clear words: a "no" is "keel: not done, the person said no in keel's Inbox: <why>"; the card names the client(s)
  and the project (#226).
- Not in this change: part B (kinds, scopes, OKs, Settings), the gateway row of 3.3.

## Capabilities

### New Capabilities
- `mcp-inbox-confirm`: how an out-of-band MCP call is confirmed in keel's Inbox: one card per call, single use, when a
  card closes, prechecks, the part tools' gate and the words the agent and the person read.

### Modified Capabilities

## Impact

- engine: `keel_engine/mcp_confirm.py`, `mcp_server.py` (`act()`), `approvals.py`, `app.py` (`/plugins/ask`, close).
- plugins: git, ci, db `mcp_tools.py` (no inner ask, prechecks), review (prechecks where cheap).
- api: migration (approvals `ask_key`, `used_at`, `used_by`), `Plugins.ask()`, `ApprovalService` (`take`, `close`,
  start sync, `asked` with status), `McpLevels.WRITE`, `ApprovalInboxSource` (clients on the card).
- web: the MCP permission card names its client(s).
