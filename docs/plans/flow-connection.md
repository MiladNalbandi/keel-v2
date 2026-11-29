# One connection per flow (#267)

Status: plan, round 2 (round 1: changes needed, STU-177). Issue: #267. Related: #212 (a goldfish review from a gate ran
on the fake model).

## 1. Why

keel's goal: keel helps the agent the person chose; it does not take over. keel can have several connections at once:
Anthropic, OpenAI, GitHub Copilot, Vertex AI and local model servers (keel's own harness on that provider's API), and
connected MCP sessions (the person's own Claude Code or OpenCode, `keel_session_open`). When a person starts a flow
on one of them, every step of that flow must run there. Today it does not.

## 2. What happens today (reproduced)

Which model a step gets is decided per step (`runtime/compiler.py` `Compiler._model`, `runtime/thread_models.py`):

1. the budget cap's cheaper model (`model_override`, `settings.cheaper_model`),
2. the person's pick for this step of this flow (`step:<id>`, `POST /threads/{id}/models`, `keel_agent_model`),
3. a stronger model after the stall ladder or `escalate_model` (`agent_models`, `settings.stronger_model`),
4. the workflow step's `model:` name, the agent's own model (the project's Agents page), the project default,
5. a flow's last review **and a deep check** are raised to Settings › Review's final model
   (`review_config.final_model`, `compiler.py` `_model`: `final_step` or `deep_check`), which can be any provider,
6. `models.effective(None)` gives the **fake model** when nothing matched (no model in the table at all). A missing
   **key** for a real model that was found does not fall back to fake: the call fails at the provider
   (`compiler_agent.py` passes `models.key_for(...)`, which may be `None`).

The api (`api/.../flow/FlowService.kt` `buildStart`) fills `models` with the default **and every agent's own model**, so
one flow mixes providers whenever the Agents page does. Reproduction (engine test, the `feature` flow, real providers,
the runner stubbed): default `claude · sonnet`, explorer `codex · gpt-5.5`, test-author `local · qwen`. The
`agent.started` events of one flow:

```
web_check, interview, spec, explore, plan   explorer         codex  gpt-5.5
contract                                    contract-author  claude sonnet
red                                         test-author      local  qwen
```

More ways a flow leaves its connection today:

| Path | What happens | Where |
|---|---|---|
| an agent with its own model | that agent's provider | `FlowService.buildStart`, `Compiler._model` |
| a quality run's start `model` | every agent on it, whatever the rest says | `buildStart` (`model != null`) |
| a cap reached, `on_cap: cheaper` | `cheaper_model`, any provider; a start with a used-up cap starts **every** agent on it | `compiler_agent.py` budget, `buildStart` `limits.cheaper` |
| escalation, the stall ladder | `stronger_model`, any provider; the ladder's investigator is a direct agent run | `compiler_code.py` `_escalate_model`, the ladder (`_run_agent(..., "investigator")`) |
| a flow's last review, a deep check | Settings › Review's final model, any provider | `review_config.final_model` |
| a per-flow pick during the flow | any provider | `thread_models.py` |
| the suite gate's **KeelBot fix** | a KeelBot Edit turn (`flow_fix` hook) on the implementer's model and all the flow's keys | `compiler_code.py` `_keelbot_fix` |
| a goldfish review from the harness plan gate (`plan_goldfish`) | a child `design-review` flow on the parent's start `models` and **all the parent's keys**: a flow run by a connected session gets keel's API models, or the fake model when there is no key (#212) | `compiler_code.start_flow`, `service.start_child` |
| a connected-session flow | the work order goes to **whichever** connected session of the project polls first; a claim by a session that went quiet is taken over by another | `session_service.next_order`, `_waiting_for` |
| no model at all | the fake model, silently | `models.effective` |
| keys on resume / after a restart | the api sends the keys of the project's **current** default, cheaper and agent models, not the flow's | `FlowService.keysForThread` |

Only the harness flow (and the build flows it stands in for) can run on a connected session (`runner: session`); its
plan and build steps go to the session, every other model call of the flow (the goldfish child flow, the ladder's
investigator, a KeelBot fix) runs on keel's API models.

Calls that are **not** part of a flow keep their own model and are out of scope: KeelBot chats the person opens (each
chat has its model), Code Review's claim check (`ReviewJudge`), the api's start Doctor (`WorkspaceDoctor`, before the
flow starts), task picking (`task_pick.py`). The only model calls in a running flow are `compiler_agent.py`'s agent run
(every agent step, the ladder's investigator) and the `flow_fix` hook (checked: `runner_for`, `models.ask`,
`extensions.hooks` callers in `runtime/`).

## 3. What changes (summary)

1. A flow has **one connection**, picked at the start and kept in its state (4.1): one API provider (one server for
   local models), or one exact connected session.
2. Every model call of the flow (each agent step, the ladder's investigator, a KeelBot fix) and every flow it starts
   (goldfish review, a fix flow, an escalated feature) runs on it. A model of another connection is never used: the step
   gets the connection's model instead (4.3).
3. When the connection is not there (no key, no login, no server, the session is gone), the flow **stops at that call
   and says so**: "connection X is not connected". keel never switches to another connection or to the fake model by
   itself.
4. There are exactly **two** ways a flow on a connected session may use something else, and both need a **person's**
   answer that names the target connection, in every run mode (4.5): one step run on an API connection, and a goldfish
   review child flow on an API connection. Nothing else crosses the connection.
5. The connection shows on the Start drawer, the Flow page header and each step's line in the flow stream (4.7).
6. Flows at once may use different connections; each keeps its own (it lives in the flow's state, not the project).

The default does not change for a person with one connection: the flow starts on the project default model's provider,
as today.

## 4. Design

### 4.1 The connection value

The flow's state gets `connection` (set once at the start, `state.connection`; only 4.5's switches add to it):

```json
{"kind": "api", "provider": "claude", "model": {"provider": "claude", "mode": "api", "model": "sonnet"}, "label": "Anthropic · sonnet"}
{"kind": "api", "provider": "local", "endpoint": "gpu-box", "model": {"provider": "local", "mode": "api", "model": "gpu-box/qwen3"}, "label": "Local · gpu-box · qwen3"}
{"kind": "api", "provider": "fake", "why": "picked | demo | KEEL_FAKE", "model": {...FAKE}, "label": "Fake model (KEEL_FAKE=1)"}
{"kind": "session", "session": "3f9c…", "client": "Claude Code", "folder": "/…", "label": "Connected session · Claude Code"}
{"kind": "legacy", "label": "Several models (started before keel 0.42)"}
```

**Identity: what "the same connection" means.**

| Provider | One connection is | A model is on it when |
|---|---|---|
| `claude`, `codex`, `copilot`, `vertex` | the provider (one key or login, one Vertex project) | `model.provider` is the provider |
| `local` | **one server** (`endpoint`, a name in Settings › Local models) | `model.provider == "local"` and its id is `<endpoint>/<model>`, or a bare id when that server is the only one (the rule of `models/local.py` `split`) |
| `fake` | the fake model | `model.provider == "fake"` |
| a session | one session id | (no keel model runs on it) |

One function, `connections.same(connection, model)` (new `engine/keel_engine/models/connection.py`), decides it; the
api has the same rule in `ConnectionService.onConnection(connection, model)` with a shared test table (the same cases
in `tests/test_flow_connection.py` and the Kotlin test).

**The connection's model** (what a step gets when its own model is on another connection): the project default model
when it is on the connection, else the provider's first model in keel's catalog (`models/catalog.py`); for `local`, the
first model of that server.

**Readiness: one definition, used at the start and before every model call.** `ready(connection, keys) -> None | why`:

| Provider | Ready when | Not ready says |
|---|---|---|
| `claude`, `codex` | `models.key_for(provider, keys)` (a saved key or the env) | "keel has no API key for Anthropic" |
| `copilot` | a token (`key_for`), **or** the api's machine login (`keys["copilot_login"] == "machine"`, see below) | "keel has no GitHub token and this computer's GitHub login was not tested" |
| `vertex` | `keys["vertex"]` parses with a project and a region | "Vertex AI is not set up" |
| `local` | `keys["local"]` parses and has a server named `endpoint` | "keel has no local model server called gpu-box" |
| `fake` | always | — |
| session | a session with this id was seen within `CONNECTED_S` (at the start); for a waiting step, 4.4 | "the connected session Claude Code (3f9c…) is not connected" |

The api sends `keys["copilot_login"] = "machine"` when `ConnectionService` knows the machine login works (kv
`COPILOT_MACHINE_LOGIN`, the same thing `keyView` uses today), so a tokenless Copilot is ready on both sides. A call
that fails at the provider (wrong key, server down) fails the step as today: same message, no switch.

**Old flows and omitted fields.**

- A flow from before this change has no `connection`: the engine sets `{"kind": "legacy"}` at load and changes nothing
  else for it: its per-agent models, today's keys (`keysForThread`'s current set, as now) on resume, rewind and restart,
  and today's session rule. The Flow page says "Runs on: several models (started before keel 0.42)", never a provider
  it does not really use. A legacy flow with no models at all keeps today's behaviour too.
- Every **new** thread has a non-legacy connection. `Engine.start_thread` refuses (400) a body without `connection`,
  except when it can derive one: the api always sends it; a test or a plugin start without it gets the provider of
  `models.default` (an API connection, checked like any start), and with no `models.default` it is refused: "this flow
  has no connection: pass connection or a default model". `kind: legacy` in a start body is refused.
- A child of a legacy parent gets the API connection of the parent's `models.default` (refused as above when there is
  none), so legacy never spreads to new threads.
- `models.effective(None)` does **not** change (other callers, e.g. `models.ask`, keep it). The no-fake rule lives in
  the flow: `pin` (4.3) never returns `None`, so `effective` never sees it from a flow step.

### 4.2 Picking it at the start

Order in `buildStart` (the api), one place, before anything reads `models`:

1. **Resolve the connection.** An explicit `connection` wins. Without one: the provider of the start's `model` (a
   quality run) when there is one, else the project default's provider (the local default: its server). A start
   `model` **and** a `connection` that disagree are refused (400): "the model codex · gpt-5.5 is not on the connection
   Anthropic".
2. **Check it is ready** (`ConnectionService.ready`, 4.1's table): refused with "connection X is not connected" (409) and
   the list of ready connections.
3. **Fake.** `refuseFake` checks the **connection**, not the models table: a `fake` connection needs `allow_fake`, the
   demo project or `fakeOnRealProjects`. `KEEL_FAKE=1` is the engine's: the engine resolves the effective connection at
   `start_thread` (`config.fake()` → `{"kind": "api", "provider": "fake", "why": "KEEL_FAKE"}`, the picked one kept as
   `asked`), so a flow that runs fake never shows a real provider.
4. **Models.** `models` keeps the default and each agent's own model (so an agent's own Opus on an Anthropic flow stays
   Opus), and a start `model` sets all of them, as today. Models on another connection stay in the table; `pin` replaces
   them per step (4.3) and the start reply lists them (the "N agents have their own model on another connection" line).
5. **Cap.** A used-up cap with `on_cap: cheaper` switches to the cheaper model only when it is on the connection;
   otherwise the start is refused with the reason ("the cheaper model is on OpenAI; this flow runs on Anthropic").
6. `LocalOnly.check` (Settings › local models only) checks the connection and its model.
7. **Keys.** `keysFor(connection)`: the key or config of the connection's provider only (+ `copilot_login`), the
   plugins' contributed keys and the MCP env as today. Sent in `StartThread` with `connection`.

**Session connections at the start.** The start names the exact session id (`connection: {"kind": "session", "session":
"<id>"}`). The api asks the engine (`GET /sessions?project=`): the session must belong to this project and be connected
now; else 409 "the connected session … is not connected". Session-fit flows only (harness and the build flows it stands
in for); another flow with a session connection is refused (400).

- **Web, Start a flow**: the "Run with" field shows for **every** flow. Options: each ready API connection (a provider,
  or each local server), each connected session of the project by name, folder and short id (session-fit flows only),
  and the fake model only on the demo project or after "Run with the fake model anyway". Default: the project default's
  connection. The line under it says the connection's model and, when some agents' own models are on another
  connection, "N agents have their own model on another connection: they run on <model> in this flow". **A picked
  session that disconnects stays picked**: the row says "not connected", Start is disabled with that reason, and the
  form never switches to an API connection by itself (today `StartFlow.tsx` flips `runWith` back to keel).
- **MCP** `keel_start_flow` gets `connection`: `"claude"`, `"codex"`, `"copilot"`, `"vertex"`, `"local:<server>"`
  (`"local"` when there is one server), `"session"` or `"session:<id>"`. `"session"` (and the old `engine: "session"`)
  means **this MCP server's own session** when it opened one (its `state["id"]`), else the project's one connected
  session when there is exactly one, else it is refused with the sessions' names and ids. Unknown or not ready: refused
  with the list of ready connections. `keel_flows` / `keel_status` show each flow's connection.
- **api** start request (`POST /api/projects/{pid}/threads`, Kotlin `StartRequest`, api-py's pass-through) takes
  `connection` (a string as in MCP, or the object).

### 4.3 Each step on the connection

`thread_models.pin(connection, m) -> model` is the last step of `Compiler._model`
(`return models.effective(pin(connection, m))`) and so of every caller of `_model`: agent steps, the ladder's
investigator, `_keelbot_fix`.

- legacy → `m` as it is (today's behaviour, today's `None` → fake);
- `m` is on the connection (`same`) → used as it is (an agent's own Opus for the spec and Sonnet for the code stay, a
  stronger or cheaper model on the same connection stays);
- on another connection → the connection's model; the step's `agent.started` says `pinned_from: "<label of m>"`;
- `None` → the connection's model, never the fake model;
- a **session** connection and a call that is not a session step (`SESSION_AGENTS`) and not covered by a switch (4.5)
  → no model: `pin` raises `NeedsSwitch`, and the flow asks 4.5's question at that call.

The paths that switch models today:

- **cap, `on_cap: cheaper`** (during the flow): the cheaper model is used only when it is on the connection; otherwise
  keel pauses as `on_cap: pause` does (a `budget` pause: never auto-answered) and says why.
- **escalation / the stall ladder / a last review / a deep check**: a stronger or final model on another connection is
  not used: the step stays on its pinned model and the step line says "no stronger model on <connection>".
- **a per-flow pick** (`POST /threads/{id}/models`, `keel_agent_model` with thread/step): a model of another
  connection is refused (400): "this flow runs on Anthropic; pick one of its models, or start a new flow on OpenAI".

### 4.4 The connection is not there

**One guard before every model call**: `Compiler._connection_guard(model)` runs in `compiler_agent.py` before the runner
is called and in `_keelbot_fix` before the hook. It checks `ready(connection, ctx.keys)` (4.1).

- **Not ready** → no model call. The flow pauses with a `failure` pause (never auto-answered: `run_mode.SAFETY`) at
  that step: "Connection Anthropic is not connected: keel has no API key for it. Add it in Settings › Models & keys and
  try again, or stop the flow." Choices: **try again** (the api's resume sends the keys of the connection as they are
  now, so a key added meanwhile counts), **stop the flow**.
- The ladder's investigator today swallows any error ("the ladder goes on without the proposal"); a not-ready
  connection is re-raised there, so it pauses instead of being skipped.
- The suite gate's **KeelBot fix** choice: on an API connection the hook gets the pinned model and only the
  connection's keys (`keys` filtered to the connection); on a session connection the choice is not offered (KeelBot is
  keel's own agent) and the gate says why.

**A connected session** (the flow is bound to one session id):

- **Stable id.** keel's MCP server makes a random secret once per process (`state["secret"]`) and sends it with
  `keel_session_open`; the hub's session id is `sha256(secret)[:16]`. After an **engine** restart the same MCP server
  opens again (its next call gets 404, as today) with the same secret, so it gets the **same id** and the flow goes on.
  When the person restarts **their client** (a new MCP server process), it is a new session with a new id: the old
  flow keeps waiting for the old one (it is not "the same session"; the person moves it, below). An MCP server of an
  older keel without a secret gets a random id as today.
- **Hand-out** (`next_order`): a work order of a bound flow goes only to its session; a session never gets another
  session's order, and the "the other one went quiet, take it over" rule stays only for legacy flows.
- **Reports** (`keel_session_plan`, `_todo`, `_done`, through `_waiting_for`): a session that is not the flow's is
  refused (409): "This flow runs on the connected session Claude Code (3f9c…), not on this one."
- **Gone** (no sign of the flow's session for `GONE_S`, `is_gone` checks that session, not any session of the
  project): today's Inbox card stays, with these choices: **keep waiting**; **move this flow to <client> (<folder>,
  <id>)**, one per other connected session of the project (a person's answer; `state.connection` gets the new id and
  a `switches` entry); **run this step on <API connection>** (4.5a); **stop**.

### 4.5 The two exceptions for a session flow

Both are a new pause kind **`connection`**: in `run_mode.PERSON` (never answered by keel in any mode, like
`final-review`), with `waiting.person: true` (the api's `requirePerson` refuses an answer from MCP or an agent). The
answer must name its target: `payload.switch_to: "claude" | "local:gpu-box" | …` (or `"session:<id>"` for a move);
an answer without it, or naming a connection that is not ready, is refused (400) and the question stays.

**a) One step on an API connection** (the gone card's "run this step on …", and `NeedsSwitch` from 4.3).

- Scope: exactly **one run of that step**. The engine records `data.session_switch = {step, to, by, at}` and
  `connection.switches += [{step, to, by, at}]`; `pin` returns the target's model for that step run only; the next step
  goes to the session again.
- Keys: the api's resume that carries the answer adds the target's keys (`keysFor(target)`), and `keysForThread` adds
  them while `data.session_switch` is set, so an engine restart in the middle of that step still has them. A saved key
  works without an env key.
- The step line says "ran on Anthropic · sonnet (you chose it; this flow runs on Connected session · Claude Code)".

**b) The goldfish review of a session flow** (the plan gate's **Goldfish** choice). A goldfish must not have seen the
plan, and the session wrote it, so the review runs keel's own agents on an API connection, only after the person says
so:

- The Goldfish choice then asks the `connection` question: "The goldfish review runs keel's own agents. Run it on
  <connection> (your API key)?", one option per ready API connection, and **cancel**. With none ready the choice is not
  offered and the gate says why.
- The child flow gets `connection = target` and **only the target's keys** (`start_child` filters the parent's keys to
  the child's connection; the api's resume with the answer supplies them, as in a). The child's own resumes use its own
  `state.connection` (`keysForThread(child)`).
- **cancel** → back to the plan gate, nothing started. The parent's next step (build) goes to the session as before.
- In `auto` mode the plan gate does not pick Goldfish by itself; if a person picks it, the `connection` question
  waits for the person like any `PERSON` pause.

### 4.6 Flows a flow starts

`start_child` (goldfish review, a hunt's fix flow, `escalate_to feature`) gives the child the parent's `connection`
(an API parent: the child is pinned to it, which fixes the API side of #212), with the keys filtered to it. A session
parent: only 4.5b; the other children of a harness flow (none start today) would ask 4.5's question. A legacy parent:
4.1.

### 4.7 Showing it

- **Flow page header**: "Runs on: Anthropic · sonnet", "Runs on: Connected session · Claude Code (3f9c…)", "Runs on:
  Fake model (KEEL_FAKE=1)", or the legacy line.
- **Flow stream / step line**: each `agent.started` shows its connection and model: "explorer · Anthropic · opus"; a
  pinned step adds "(its own model codex · gpt-5.5 is on another connection)"; a switch says who chose it.
- **MCP**: `keel_status` and `keel_flows` add `connection: <label>`.

## 5. Tests

Engine (`tests/test_flow_connection.py`, real providers with a recording runner stub: each test asserts what the
**runner received** — `req.model` and `req.key` — or what the `flow_fix` hook received, not only the events):

1. **one connection**: every agent step of a feature flow is on it.
2. **several connections**: agents' models on three providers, the flow on `claude` → every runner call on `claude`
   with the Anthropic key; an agent's own `claude · opus` stays opus; the others get the connection's model and
   `pinned_from`.
3. **two flows at once** on `claude` and `codex` → each flow's calls stay on its own.
4. **not connected**: no key for the flow's provider → the first agent step pauses (`failure`, also in `auto` mode),
   no runner call; try again after the key comes with the resume → runs.
5. **tokenless Copilot**: `copilot_login: machine`, no token → ready, runs; without it → not connected.
6. **two local servers**: the flow on `local:gpu-box` → a model of `laptop/…` is pinned to gpu-box's model; gpu-box
   removed from the config on resume → not connected, never `laptop`.
7. **cheaper / stronger / final review / deep check on another provider**: not used; the cap pauses.
8. **a per-flow pick of another provider** is refused.
9. **no model** → the connection's model, never fake; `KEEL_FAKE=1` → the connection is `fake (KEEL_FAKE)`.
10. **ladder investigator and KeelBot fix**: both get the pinned model and only the connection's keys; not ready →
    pause, not skipped.
11. **API child flow**: the plan gate's goldfish on an API flow runs on the parent's connection with only its keys.
12. **session flow, goldfish**: Goldfish asks the `connection` question; `auto` mode does not answer it; an MCP/agent
    answer is refused; cancel starts nothing; an answer naming `claude` with a saved key and no env key starts the child
    on `claude` with only that key; the parent's next step goes to the session.
13. **session flow, one-step switch**: the gone card's "run this step on claude" runs that step only on claude; the next
    step goes to the session; an engine restart in the middle keeps the key.
14. **a connected MCP session**: plan and build go to the bound session, no runner call; **two sessions in one
    project**: the second session never gets the order and its report is refused (409); the bound session re-opens
    after an engine restart with the same secret → same id, the flow continues; a new MCP process (new id) → the flow
    waits, the gone card offers "move to" it; a move is a person's answer.
15. **legacy and omitted**: an old flow loads as `legacy`, keeps its per-agent models and today's keys; a new
    `start_thread` without `connection` derives the default's provider, without a default is refused; `kind: legacy`
    in a start is refused; a child of a legacy parent gets an API connection.

api (Kotlin): `buildStart` with `connection` (ready / not ready → 409 / a start `model` that disagrees → 400 / cheaper
on another connection refused / fake connection without consent refused / keys of the connection only / Copilot
machine login / a local server), a session start (other project, not connected, wrong flow), `keysForThread` for
api, session (+ a switch) and legacy, `requirePerson` on a `connection` pause; the shared `onConnection` table. MCP:
`keel_start_flow(connection=…)` refused and accepted, `"session"` resolves to its own session, the session secret
re-open. Web: the Run with field for every flow, a picked session that disconnects stays picked and blocks Start, the
Flow page header, the step line (`StartFlow`, `FlowPage` tests). A browser check of the Start drawer and the Flow page
(desktop and 390 px).

## 6. Parts and order

| Part | What | Who |
|---|---|---|
| A | engine: `connection` in the start body and state, identity + readiness (`models/connection.py`), `pin`, the guard, legacy/omitted rules, cap/escalation/final review/per-flow pick, session binding (hand-out, reports, stable id, gone card), the `connection` pause and both exceptions, child flows, tests 1–15 | Starmind |
| B | api (Kotlin + api-py): `connection` in the start request, the order in 4.2, `ready`/`onConnection`, keys of the connection only (+ switches), session start checks, `requirePerson`; MCP `keel_start_flow`/`keel_flows`/`keel_status`, the session secret | Forge or Blaze, after A's engine contract is in the branch |
| C | web: Run with for every flow (sessions by name, kept when disconnected), Flow page header, step line, the `connection` question in the Inbox; browser check | Pixel or Dash, after B |

One branch, one PR, `Closes #267`. Docs: `docs/GUIDE.md` (Start a flow), `docs/HARNESS_MODE.md` (connected session).

## 7. Open questions for Milad

1. A flow on a connected session: the goldfish review asks to run on an API connection (4.5b). The other way is new
   work orders that send each goldfish stage to the session (bigger; the session is not a fresh mind). Plan: ask first.
2. Agents with their own model on another connection run on the connection's model (4.3). The other way is to refuse
   the start until the person changes those agents. Plan: run on the connection's model and say so.

## 8. Round 1 review (STU-177) and what changed

| # | Finding | Where it is answered |
|---|---|---|
| 1 | pin the exact MCP session end to end | 4.1 (session id), 4.2 (session start check, web keeps the pick, MCP `"session"` = its own), 4.4 (stable id from a secret, hand-out, reports, gone card, move), tests 14 |
| 2 | session exceptions precise, person-only, keys | 3.4, 4.5 (`connection` pause in `PERSON`, `person: true`, `switch_to`, scope, keys on resume and restart, child keys filtered), tests 12–13 |
| 3 | one identity + readiness at start and dispatch | 4.1 (identity table, `local` = one server, readiness table, Copilot machine login), tests 5–6 |
| 4 | legacy and omitted paths | 4.1 (legacy marker, today's keys, no global `effective` change, new threads must resolve, legacy children), test 15 |
| 5 | KeelBot fix and the ladder investigator | 2, 4.3, 4.4 (one guard, re-raise in the ladder, KeelBot fix keys/model, not on a session), test 10, runner/hook assertions |
| 6 | start precedence, cheaper, forced fake | 4.2 (order 1–7, `model` vs `connection`, fake on the connection, `KEEL_FAKE` resolved at start), test 9 |
| 7 | §2 corrections | 2 (deep check; missing model vs missing key) |
