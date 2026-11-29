## 1. Part tools (3.3 table first)
- [x] 1.1 `INBOX_EVEN_WITH_YES` and the five part tools in `OUT_OF_BAND`; `act()` asks in the Inbox for them under `--yes`
- [x] 1.2 git commit / pr create / ci rerun to `confirm=True`; git push / db change: the inner ask goes; db's dry run in a precheck
- [x] 1.3 tests per tool: a token alone does nothing, one card (not two), `--yes` still asks, a token at once

## 2. One card per call, single use, closing (3.1)
- [x] 2.1 engine `approvals`: key, clients, askers; locked find-or-open; MCP questions expire; `release(qid, asker)`
- [x] 2.2 engine `/plugins/ask` takes key, tool, op, what, client, asker; `POST /plugins/ask/{qid}/close`
- [x] 2.3 api migration (`ask_key`, `used_at`, `used_by`); `Plugins.ask()` looks up answered rows by key; `take`, `close`; `asked` with status; sync at start; McpLevels WRITE
- [x] 2.4 `act()`: precheck, lookup by key for an unknown token, `take` before running, `close` at exit
- [x] 2.5 tests: engine (reuse, two Tokens one card, restart finds by key, deny repeat, closes), api (take once and racing, read never takes, 10 min, sync closes, close only mcp)

## 3. Prechecks (3.2) and words (3.4)
- [x] 3.1 `precheck` in `act()` / `PartServer.act`; prechecks for db change, pr create, ci rerun, rule edit, review posts
- [x] 3.2 the "no" words; the card names the client(s) and project; web card shows them
- [x] 3.3 whole engine, plugins, api, web suites and the build
