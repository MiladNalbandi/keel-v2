## ADDED Requirements

### Requirement: Part tools keep the Inbox as their gate
`keel_git_commit`, `keel_pr_create`, `keel_ci_rerun`, `keel_git_push` and `keel_db_change` SHALL be out-of-band
confirm tools: a token alone SHALL NOT run them, they SHALL make exactly one Inbox card per call, they SHALL return a
token at once instead of blocking, and they SHALL keep their Inbox card under `keel2 mcp --yes` and with
`KEEL_MCP_CONFIRM=token`. They SHALL show no form (Inbox only), so a client with forms gets the Inbox card too. A part
SHALL refuse them on a keel without part A (no `PartServer.prechecks`), never run them ungated.

#### Scenario: token alone does nothing
- **WHEN** an agent calls a part tool, gets a token and calls again with that token before the person answered
- **THEN** the call does not run and the agent reads that it still waits in keel's Inbox

#### Scenario: --yes still asks
- **WHEN** `keel2 mcp --yes` serves a part tool call
- **THEN** keel opens one Inbox card and the call does not run on its own

#### Scenario: token mode still asks
- **WHEN** `KEEL_MCP_CONFIRM=token` is set and an agent calls a part tool with its token, with or without `--yes`
- **THEN** the call does not run until the person allowed its card in keel's Inbox

### Requirement: One card per call while it waits
The engine SHALL reuse a waiting MCP question with the same project and arguments key (found and opened under one
lock) and add the asking client to it. The api SHALL answer a repeat of a call denied in the last 10 minutes with that
no, and SHALL hand back an allowed and unused question, without a new card.

#### Scenario: two MCP servers, one card
- **WHEN** two `keel2 mcp` processes make the same call at the same moment
- **THEN** keel's Inbox shows one card that names both clients

#### Scenario: a repeat of a denied call
- **WHEN** the person said no and the agent makes the same call again within 10 minutes
- **THEN** the agent reads the person's no and no new card is made

### Requirement: Single use on the api's row
An allowed MCP card SHALL let its call run once: `POST /api/plugins/asks/{qid}/take` SHALL set `used_at` atomically
only for an approved, unused MCP row answered in the last 10 minutes and answer `{taken}`; a plain read SHALL never
count as taken. `act()` SHALL run an out-of-band call only after `take` answered true. An allowed card nobody used
SHALL also run a repeat of the same call that brings no token (the card is the OK). The card's text (a db change's row
count from the dry run) is from when the card was made.

#### Scenario: the second agent
- **WHEN** two agents hold tokens for one allowed card and both call
- **THEN** one call runs and the other is told another agent already ran it

### Requirement: Cards close
A waiting MCP card SHALL close when its time ends, when every MCP server that asked it ended (`close`), and when keel
restarted: the api's `syncAtStart` for an api restart, and for an engine restart with the api still up `sync()` in the
Inbox's list and the 404 path of `asked` / `decide`. Its time SHALL end with no other MCP call: the engine ends old
cards when it lists them (`pending`) and before an answer; an answer to an ended card SHALL be refused (404), so it is
never taken. An allow nobody used SHALL end 10 minutes after the answer.

#### Scenario: the MCP server ends
- **WHEN** the only `keel2 mcp` that asked a card exits
- **THEN** the card is closed and no longer in the Inbox

#### Scenario: a client crashed
- **WHEN** a card waits 10 minutes, its client was killed and no other MCP call comes
- **THEN** the Inbox no longer lists it, and an allow given after that is refused and runs nothing

### Requirement: Check before asking
A confirm tool MAY give a precheck; a reason SHALL go back to the agent with no card and no token; a precheck that
fails itself SHALL lead to the question as before.

Prechecks (#222): `keel_db_change` (no connection), `keel_keelbot_keep` / `keel_keelbot_undo` (unknown chat, nothing
left to keep or put back), `keel_skill_import` (a link keel cannot fetch from: not http(s), no host, an unknown host, a
local or private address), `keel_skill_market_install` / `keel_stack_market_install` (a name no catalog lists),
`keel_delete_run` (the flow runs, waits or can still be resumed), `keel_restore_doc` (no stored version),
`keel_review_checkout` (a branch review), `keel_pr_create` (on the base branch), `keel_ci_rerun` (no GitHub token: it
reads `GET /api/projects/{pid}/ci/github`, which says only `set: true | false` and works at `--write`),
`keel_rule_edit` (nothing named), and the review posts (a branch review, an unknown thread, a merge of a closed pull
request). A call that fails after `take` SHALL say "keel: it was not done (…); call again to ask the person again" and
SHALL NOT run again.

#### Scenario: no database connection
- **WHEN** `keel_db_change` names a connection the project does not have
- **THEN** the agent reads why it cannot run and no card is made

#### Scenario: a precheck that fails itself
- **WHEN** keel cannot read what the precheck needs (keel down, a 5xx)
- **THEN** keel asks the person as before

### Requirement: Clear words
A no SHALL read "keel: not done, the person said no in keel's Inbox: <why>" for every tool, and the card SHALL name
the client(s) that asked and the project. A card that ended unanswered (its time, its askers, a restart) SHALL never
read as the person's no: the engine's answer keeps its `status` (`expired`, `closed`), as the api's row does, and the
agent is asked to call again.

#### Scenario: the card's time ended
- **WHEN** the agent sends its token after the card's 10 minutes, and the engine ends the card at that read
- **THEN** the agent reads that the token is no longer valid and gets a new card, never "the person said no"

#### Scenario: the card names the client
- **WHEN** Claude Code asks to push the branch of project shop
- **THEN** the card reads "Claude Code wants to push the branch (project shop)"
