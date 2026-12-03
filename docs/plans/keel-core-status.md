# keel core, step 1 (#326): what works today

Real runs on 2026-12-03, keel 0.46.0 (the release's native tarball), with two fixes from this step (#338, #339) for the
second round. Every flow ran on a **real Claude Code session** (Sonnet, `claude -p`, keel's MCP, `run="here"`): each keel
agent step was a work order the session ran as a sub-agent. A small driver answered keel's gates with an offered choice
only (the e2e "safe gate driver"). Demo data only: a tiny Python pet shop, one copy per flow.

Time is wall time of the whole run. "Session out" is the output tokens of the main Claude Code session (its sub-agents
are not counted); keel itself used 0 tokens in every run (the work is on the person's own plan).

## The flows

| Flow | Works? | Time | Gates | Session out | What broke / what we saw | Proposal |
|---|---|---|---|---|---|---|
| quick | ✅ | 3 min | 1 | – | one agent, one look, one commit | keep → **implement** block |
| implement | ✅ | 4 min | 0 | 1.1k | | merge → **implement** |
| small | ✅ | 4 min | 2 | 0.8k | round 1: tests "simulated" (#339, fixed) | merge → **plan + implement** |
| change | ✅ | 6–10 min | 5–6 | 4–5k | round 1: tests "simulated" (#339); round 2: pytest ran for real 10 times | merge → **plan + implement** |
| feature | ✅ | 25 min | 8 | 11.5k | the biggest: 128 steps, 9.8 M cached tokens read by the session | becomes the chain clarify → plan → implement × N → review → ship |
| harness | ✅ | 2.5 min | 3 | 0.3k | the cheapest build flow: one session does the job, keel checks | keep; the model for the **implement** block |
| address | ✅ | 4.5 min | 1 | 0.7k | | merge → **fix** |
| fix | ✅ | 11 min | 5 | 7.3k | | keep → **fix** block |
| diagnose | ✅ after #338 | 6 min | 1 | 4.8k | round 1: stopped at the hand-over to fix ("Where does the goldfish review run?", API key only) | merge → **fix** (its first half) |
| clarify | ✅ after #338 | 9 min | 5 | 3k | round 1: stopped at the hand-over to feature | keep → **clarify** block |
| spike | ✅ after #338 | 11 min | 2 | 4.7k | round 1: stopped at the hand-over; researchers could not fetch the web in this test | merge → **clarify** / **plan** |
| review | ✅ | 3.5 min | 1 | 1k | | keep → **review** block |
| review-pr | ✅ | 3 min | 1 | 1.1k | the branch is read only from the first line or the `branch` input, not from the request text | merge → **review** |
| design-review | ⚠️ never ends | 30 min+ | 6 | 4.6k | rounds of goldfish reviewers + a resolver with no end: the doc grew from 3 to 63 lines, the merged report's counts disagree with its groups | merge → **review** (one round, then the person) |
| ship | ✅ | 9 min | 4 | 3.6k | no GitHub token: no PR, the PR body is shown at the gate (fine) | keep → **ship** block |
| init | ✅ | 6 min | 4 | 3k | wrote no test command for a Python folder without pyproject/requirements; wrote `.keel/` into the project (store mode is not the default) | automatic (step 2, #327) |
| knowledge-refresh | ✅ | 4 min | 0 | 1.8k | | keep (runs by itself) |
| cover | ❌ no work | 1 min | 0 | – | no coverage command → "RESULT: pass" → done, no test written (#340) | merge → **implement** ("tests for existing code") |
| lint | ❌ no work | 2 min | 1 | – | no lint tool declared → "no problems" → done (#340) | merge → the checks of **review** |
| hunt | ⚠️ | 3.5 min | 4 | 0.3k | round 1: stopped at the hand-over (#338); round 2: the lenses looked only at `docs/design.md`, not `pets.py`: 0 findings | behind More |
| hunt-next | ✅ (nothing to do) | 2 min | 0 | – | ran after a hunt with 0 findings | behind More |
| plugin | ❌ wrong project | 2 min | 1 | 0.2k | assumes keel's own repo layout (plugins/, docs/plugins/); its spec gate offers only "reject" | behind More |

**18 of 22 flows finish** on a real session after the two fixes; cover and lint finish without doing the work; plugin
only fits keel's own repo; design-review does not end.

## Across every flow

1. **A hand-over stopped every chained flow on a session** (#338, fixed here): spike, clarify, diagnose and hunt asked for
   an API connection and only a person could answer. Now the next flow runs on the same session.
2. **Tests "simulated" on a session** (#339, fixed here): with the project's models still the fake demo model, keel
   simulated every test run of a session flow and said "green".
3. **The session keeps waiting after the flow is done** (#218): `keel_session_next` says "nothing yet" for 2–8 minutes
   after the end; the session learns it only from `keel_status`. Seen in every run.
4. **"Nothing to run" is called a pass** (#340): cover and lint.
5. **Many small work orders**: each tiny change takes several sub-agent round trips and 60–120 s polls; most of a short
   flow's time is waiting, not work. (Step 4, small blocks.)
6. **Usage shows "0 tokens"** for a session flow: true for keel, but people read it as "nothing happened". Show "on your
   own plan" instead.
7. **No start was refused**: a project without init gets "Run init first" and the flow still starts (design rule 1).

## The other parts

Every page of the menu and of All pages (28 pages: Home, Inbox, Flow, Code, KeelBot, Live agents, Review, Tasks, Wiki,
Add features, Settings, Help, Budget, Jobs, Doctor, Cluster, Graph, Library, Workflows, Agents, Skills, Stacks, Tools,
Rules, Quality, Database, CI, Git) opened in Chromium at desktop and phone width: no console error, no server error, no
page wider than a phone.

| Part | Tested | Result |
|---|---|---|
| KeelBot | page only | it cannot run on a connected session (only keel's own model: an API key or Copilot): #335 |
| Code Review | page only | its MCP tools (files, diff, notes, threads) let a session review; not run against a real PR here |
| Tasks, Git, Database, CI, Cluster, Wiki | pages only | open with no error; not used with real data in this step |

## Not tested

- Copilot CLI, Codex and OpenCode sessions (only Claude Code).
- A real model on keel's own harness (this test keel has no API key).
- GitHub (no token): PRs, Code Review on a real PR, CI.

## To decide with Milad

The "Proposal" column: which flows become which block (step 4, #329), and which go behind "More".
