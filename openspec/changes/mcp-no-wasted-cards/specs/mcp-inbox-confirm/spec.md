## ADDED Requirements

### Requirement: Part tools keep the Inbox as their gate
`keel_git_commit`, `keel_pr_create`, `keel_ci_rerun`, `keel_git_push` and `keel_db_change` SHALL be out-of-band
confirm tools: a token alone SHALL NOT run them, they SHALL make exactly one Inbox card per call, they SHALL return a
token at once instead of blocking, and they SHALL keep their Inbox card under `keel2 mcp --yes`.

#### Scenario: token alone does nothing
- **WHEN** an agent calls a part tool, gets a token and calls again with that token before the person answered
- **THEN** the call does not run and the agent reads that it still waits in keel's Inbox

#### Scenario: --yes still asks
- **WHEN** `keel2 mcp --yes` serves a part tool call
- **THEN** keel opens one Inbox card and the call does not run on its own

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
count as taken. `act()` SHALL run an out-of-band call only after `take` answered true.

#### Scenario: the second agent
- **WHEN** two agents hold tokens for one allowed card and both call
- **THEN** one call runs and the other is told another agent already ran it

### Requirement: Cards close
A waiting MCP card SHALL close when its time ends, when every MCP server that asked it ended (`close`), and when keel
restarted (`ApprovalService.sync()` at start); an allow nobody used SHALL end 10 minutes after the answer.

#### Scenario: the MCP server ends
- **WHEN** the only `keel2 mcp` that asked a card exits
- **THEN** the card is closed and no longer in the Inbox

### Requirement: Check before asking
A confirm tool MAY give a precheck; a reason SHALL go back to the agent with no card and no token; a precheck that
fails itself SHALL lead to the question as before.

#### Scenario: no database connection
- **WHEN** `keel_db_change` names a connection the project does not have
- **THEN** the agent reads why it cannot run and no card is made

### Requirement: Clear words
A no SHALL read "keel: not done, the person said no in keel's Inbox: <why>" for every tool, and the card SHALL name
the client(s) that asked and the project.

#### Scenario: the card names the client
- **WHEN** Claude Code asks to push the branch of project shop
- **THEN** the card reads "Claude Code wants to push the branch (project shop)"
