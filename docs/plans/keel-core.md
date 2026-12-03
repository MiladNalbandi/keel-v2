# keel core plan: small flows that chain, one board, your own agents

Status: agreed with Milad 2026-12-03 (umbrella issue #324). Step issues: #322 (0), #325 (5), #326 (1), #327 (2),
#328 (3), #329 (4), #330 (6), #331 (7).

## Why

keel has many flows (22 visible, `feature` alone has 92 steps), and they do not work together: they do not hand
over well, they are not synced, and a Claude Code session that uses them gets slower, not faster. Starting a flow
often stops on a refusal (uncommitted files, init first, a busy branch, the fake model, a missing connection). Rules
pause flows. The parts for "plan big work" exist three times and are parked (Goals, Org, Product).

The aim: **using keel must be easier than using Claude Code alone.** Your agent asks keel, keel gives it a small flow
that works, in its own worktree, and keel shows everything on one board before it lands.

## Goal sentence

keel is the shared control room for your coding agents: any model or session, small flows that chain, one board,
safeguards that never stop the work, and you see everything before it lands.

## Design rules (every step below follows them)

1. **Safeguards never stop a flow.** keel's safeguards stay (they are good). A rule refuses only the one dangerous
   action (delete data, secrets, force-push, writing the base branch, keel's own keys); the agent is told why and the
   better way, and goes on with everything else it can do. Process rules (phase rules: tests in RED, code in GREEN;
   spec first; frozen files) become hints, not refusals. No pause because of rules: what was refused is listed at the
   end of the flow.
2. **A worktree for every flow and every agent.** The project folder is never touched; each flow (and each agent
   working in parallel) has its own worktree and branch; keel merges back after the look. With store mode (#246) keel
   writes nothing into the project.
3. **Small flows that chain.** Each flow has one job, few steps and few tokens, and ends with "next: <flow>"
   (one yes from you or your agent). The spec and the plan are handed over; nothing is asked twice.
4. **Any connection, set per project.** A Claude subscription (through your own Claude Code session), an Anthropic
   API key, Copilot, Codex / GPT, Vertex, a local model. Flows on different connections run at the same time.
5. **Two sides, one board.** You can work in your own session and keel helps (side A), or keel plans and agents take
   the parts (side B). Both show on the same board.

## The tree: from the top to the bottom

```
 LEVEL 0  PRODUCT   "Build me an OS"                       keel Product (unparked): the big picture
             │ plan
 LEVEL 1  PHASES    boot · kernel · files · UI · apps      each phase = a Task on the board
             │ each phase → a chain of blocks
 LEVEL 2  FLOWS     clarify → plan → implement → review → ship
             │ the plan block splits the phase
 LEVEL 3  STEPS     step 1 · step 2 · step 3               agents take steps, in parallel, each in a worktree
             │
 LEVEL 4  CHANGES   code · tests · assets · commit
```

You (or your agent) can start at any level: "build an OS", "do the file system", or "fix this bug".

How a Claude Code session moves down the tree:

```
 Claude Code: "implement X"
   1. keel_plan(X)            keel's plan block (small) → the plan: phases, files, tests
   2. reads the plan          not good → keel_plan(X, note) again (or "check this plan")
   3. spawns sub-agents       each: keel_take(part) → a small block flow on the same connection
   4. keel_board              who does which part, which files, what waits for you
```

## The blocks (level 2)

| Block | Job | Ends with |
|---|---|---|
| clarify | ask the questions, write the spec | next: plan or implement |
| plan | split the work into parts (files, tests, order) | next: implement (per part) |
| implement | build one part, tests first when it can | next: review |
| fix | find and fix one bug | next: review |
| review | read the change, say what to fix | next: ship (or fix) |
| asset | make something that is not code (images, icons, sound…) | next: review |
| ship | commit in the project's style, PR, merge back | done |

- Today's big flows become chains of blocks: `feature` = clarify → plan → implement × N → review → ship.
- The old 22 flows move behind "More" (not deleted); they are removed only after the blocks have proved themselves.
- **asset**: the flow asks which of the person's connections can make it (a GPT / Codex session can make images;
  Claude can make SVG and says when another tool would be better). When none can, the part waits on the board as
  "needs an image tool"; the other parts go on. It never blocks.

## Steps (in this order)

Each step: one GitHub issue, one PR "Closes #N", tests, a real run (real model or a real Claude Code session, demo
data), checked in a real browser when it has a page, then a release.

### Step 0: every flow on your connected session (#322, PR #323) — in progress

- Any flow runs on your own Claude Code / Copilot / Codex / OpenCode session; each keel agent step is a work order
  the session runs as a sub-agent; several at once run side by side; each order goes out once.
- Done: engine, MCP, web, docs, tests, two real Claude Code runs, browser check. Left: CI green, merge, release.

### Step 5 (#325, moved up: small, used every day): connections per project, "do it here" by default

- A project's default connection can be "my connected session" (today only an API model).
- When a connected agent asks keel for work (`keel_start_flow`), the flow runs **in that agent's own session** by
  default. The other choice, "keel does it, I come back": the flow runs on the project's connection and the agent
  checks back later (`keel_status`, `keel_board`). Per call: `run="here" | "keel"`.
- Settings › Connections: "When a connected agent asks keel to do work: in its own session (default) / keel does it
  on [connection]".
- Tests: engine start defaults, MCP, web setting; a real Claude Code run without `engine=`.

### Step 1 (#326): test and sort what we have — runs done (docs/plans/keel-core-status.md)

- Real runs on the demo app, on a real model and on a real Claude Code session: every visible flow, and Code Review,
  KeelBot, Tasks, Git, Database, CI, Cluster, Wiki.
- One table in `docs/plans/keel-core-status.md`: works? · what broke · test result · keep / merge into a block /
  hide.
- Every bug found gets an issue; the blocking ones are fixed in this step.
- Decide with Milad which flows become which block.
- Found and fixed here: a hand-over on a session asked for an API key (#338); session flows' tests were simulated (#339).
  Found, for step 2: "nothing to run" is called a pass (cover, lint: #340).

### Step 1b (#335): KeelBot on your connected session

- KeelBot's model picker offers your connected session; each turn is a work order the session runs as a sub-agent (the
  #322 path); Ask mode stays read only (keel puts back changes). Milad: "KeelBot should use the subscription as well."

### Step 2 (#327): starting a flow never blocks

One start check instead of many refusals. Each problem becomes one question with fix-it choices; keel does the one
picked (the same question over MCP, so an agent gets a clear choice, not an error):

| Problem | Choices (keel does it) |
|---|---|
| uncommitted files | commit them · stash them · work with them · leave them out |
| project not set up | keel runs a short init by itself (store mode: no `.keel`) |
| branch busy (another flow or agent) | wait · stop the other one · use a new branch |
| no connection / not connected | pick one (API key, Copilot, your session) |
| fake model | say so once, with "pick a real model" |

- With rule 2 (a worktree for every flow) most of these go away: a flow in its own worktree does not care about the
  project folder's files or another flow's branch.
- Makes "a worktree of its own" the default in Start a flow and over MCP.

### Step 3 (#328): safeguards never stop the work (design rule 1)

- "Safety only" becomes the default rules mode for new projects (the strict mode stays as an option, "Normal").
- A refused action answers the agent with why and the better way; the flow goes on. The rules loop guard
  (`runtime/rules_loop.py`) stops pausing the flow; the refusals go into the flow's end summary ("keel did not allow
  3 things") and the History.
- Phase rules become hints in the agent's prompt.
- Tests: the guard still refuses each dangerous action (no safety test is removed); no rule pauses a flow.

### Step 4 (#329): small blocks that chain

- The 7 blocks above as small workflows (few steps, one gate at most: the look before it lands).
- Each ends with "next: …" (Flow page button, Inbox, MCP answer); the spec / plan is handed over (`keel_handover`
  grows into the general hand-over).
- `feature`, `change`, `small` and the other build flows become chains; the old flows go behind "More".
- Token budget per block measured on real runs (target: a block costs a fraction of today's `feature`).

### Step 6 (#330): the shared board (side A and side B)

Attached to the open session issues: #217 (agents get each other's orders), #219 (`keel_live` does not see
sessions), #218 (`keel_session_next` waits when the flow is done), #208 (a new MCP process cannot report its order).

- **6a, the board and taking parts:** `keel_board` (every item: owner, files, status, waits for you),
  `keel_take(item)`, `keel_working_on(text, files)` for work without a flow; the web board (on the Tasks page).
  Sessions see each other ("session 2 works on pets.py").
- **6b, plan → parts:** `keel_plan(goal)` writes the parts as keel Tasks (they show in Jira / GitHub when connected);
  agents take parts and run block flows, in parallel, each in its own worktree, on the same connection.
- **6c, notes between sessions:** short messages on an item ("I changed pet_line's API").

### Step 7 (#331): the tree (Product as level 0)

- keel Product comes back (unparked) as level 0: a product's phases are the board's top items.
- A phase runs as a chain of blocks; its plan block makes the steps (level 3).
- Goals and Org are retired: their useful parts live in Tasks and the board; the plugins go. keel gets smaller.

## What is not in this plan

- No new plugins. Parked plugins stay parked (except Product, which comes back as level 0).
- keel's own harness stays as it is: it is one of the connections.

## Decided

- The order: 0 → 5 → 1 → 1b → 2 → 3 → 4 → 6 → 7 (5 moved up because it is small and daily; 1b, KeelBot on the
  session, asked on 2026-12-03).
- The old flows go behind "More" (not deleted yet).
- Plan parts are keel Tasks.
