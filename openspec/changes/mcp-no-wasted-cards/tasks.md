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

## 4. Review round 1 (PR #280)
- [x] 4.1 the part tools keep their Inbox card in token mode too (tests: 5 tools × default/token × with/without `--yes`)
- [x] 4.2 the engine ends old MCP cards in `pending()` and before `answer()`; an answer to an ended card is refused
- [x] 4.3 the other prechecks of plan 3.2: KeelBot keep/undo, skill import, market installs, delete run, restore doc, review checkout
- [x] 4.4 tests: a precheck that fails itself still asks; the words after a failed call after `take`
- [x] 4.5 the parts refuse on a keel without part A (no act, or no `PartServer.prechecks`); `refusal()` reads a code
- [x] 4.6 CONTRACT, GUIDE and this spec: the card is the OK, Inbox only in token mode too, restarts, the frozen row count

## 5. Review round 2 (PR #280)
- [x] 5.1 the engine's answer keeps `status` (expired, closed); `_inbox_answer` also reads an older engine's timeout words as ended (#226)
- [x] 5.2 `keel_ci_rerun`'s precheck reads `GET /api/projects/{pid}/ci/github` (`set` only), tested through the real MCP level guard (#222)
