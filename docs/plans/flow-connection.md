# One connection per flow (#267)

Status: plan, round 3 + the three round-3 fixes (4.9). Milad (Nov 30): fix them and build, no round 4. Issue: #267. Related: #212 (a goldfish review from a gate ran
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
   review child flow on an API connection. A person may also move the flow to another connected session of the same
   project (4.5c). Nothing else crosses the connection, and a session or an agent can never approve its own switch.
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
{"kind": "legacy", "label": "Several models (started before keel 0.43)"}
```

**Identity: what "the same connection" means.**

| Provider | One connection is | A model is on it when |
|---|---|---|
| `claude`, `codex`, `copilot`, `vertex` | the provider (one key or login, one Vertex project) | `model.provider` is the provider |
| `local` | **one server** (`endpoint`, a name in Settings › Local models) | `model.provider == "local"` and its **canonical** id `<endpoint>/<model>` names that server (see "Local models" below) |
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

**Local models: the exact config a step gets.** `keys["local"]` holds every configured server with its credentials, and
`local.split` takes an unmatched bare id when there is one server. For a flow:

- At the start, every local model in the flow's table (the connection's model, agents' own models) gets a **canonical
  id** `<server>/<model>`: a bare id is resolved against the **whole** server list the api has (`servers.local()`), and
  only when exactly one server is configured; otherwise it is "not on the connection" and gets pinned. The canonical
  ids are what the flow keeps, so a second server added later does not change which server a bare id meant.
- **One function makes the step's keys**: `dispatch_keys(connection, ctx.keys)` returns the keys of the connection's
  provider only, and for `local` a `keys["local"]` with **only the selected server** in it. The guard (4.4) checks
  exactly this bundle, and it is the bundle the runner gets (`AgentRequest.key` and `.keys`) and the `flow_fix` hook
  gets. Nothing else of `ctx.keys` reaches a model call.
- **Precedence**: the connection's own key names (`claude`, `codex`, `copilot`, `copilot_login`, `vertex`, `local`) come
  only from `keysFor(connection)`. A plugin's contributed keys (`contributedKeys`) and the MCP env may not set them: the
  api drops such names from those maps (logged), so the bundle the guard checks is the one the runner receives.

The api sends `keys["copilot_login"] = "machine"` when `ConnectionService` knows the machine login works (kv
`COPILOT_MACHINE_LOGIN`, the same thing `keyView` uses today), so a tokenless Copilot is ready on both sides. A call
that fails at the provider (wrong key, server down) fails the step as today: same message, no switch.

**Old flows and omitted fields.**

- A flow from before this change has no `connection`: the engine sets `{"kind": "legacy"}` at load and changes nothing
  else for it: its per-agent models, today's keys (`keysForThread`'s current set, as now) on resume, rewind and restart,
  and today's session rule. The Flow page says "Runs on: several models (started before keel 0.43)", never a provider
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
   a top-level `start_thread` (4.8) (`config.fake()` → `{"kind": "api", "provider": "fake", "why": "KEEL_FAKE"}`, the picked one kept as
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

Two different things, kept apart:

- **`thread_models.pin(connection, m) -> model | SESSION`** is pure: it never raises and never asks. It is the last step
  of `Compiler._model` and of the model table (`thread_models.shown_model`, so the table, the header and the stream show
  the same model). Escalation and the stall ladder only **inspect** candidates with `connections.same()` and `pin`; an
  inspection never causes a question.
- **`Compiler._dispatch(model)`** is the one place a flow hands a model to a runner or a hook (4.4): it checks the
  connection and builds the step's keys.

`pin`:

- legacy → `m` as it is (today's behaviour, today's `None` → fake);
- `m` is on the connection (`same`) → used as it is (an agent's own Opus for the spec and Sonnet for the code stay, a
  stronger or cheaper model on the same connection stays);
- on another connection → the connection's model; the step's `agent.started` says `pinned_from: "<label of m>"`;
- `None` → the connection's model, never the fake model;
- a **session** connection → `SESSION` for every call that is not a session step (`SESSION_AGENTS`), unless an open
  switch attempt covers this step (4.5a): then the attempt's target model.

The model is never passed through `models.effective` in a non-legacy flow: whether a flow runs fake is decided once, at
the start (4.8). `effective` stays for legacy flows and the callers outside flows.

The paths that switch models today:

- **cap, `on_cap: cheaper`** (during the flow): the cheaper model is used only when it is on the connection; otherwise
  keel pauses as `on_cap: pause` does (a `budget` pause: never auto-answered) and says why.
- **escalation / the stall ladder / a last review / a deep check**: a stronger or final model on another connection is
  not used: the step stays on its pinned model and the step line says "no stronger model on <connection>".
- **a per-flow pick** (`POST /threads/{id}/models`, `keel_agent_model` with thread/step): a model of another
  connection is refused (400): "this flow runs on Anthropic; pick one of its models, or start a new flow on OpenAI".

### 4.4 The connection is not there

keel's nodes ask at most **one** question per node run, and a node that got its answer returns `goto step.id` and runs
again from its top (`session_steps.py`, the doctor in `compiler_agent.py`): a second `interrupt` in the same run would be
matched with the earlier answer on resume. The not-connected pause follows that rule.

**`_dispatch(model)`** runs right before every model call of a flow: the runner call in `compiler_agent.py` (every agent
step, a parallel call, the librarian repair, the marker re-ask, the ladder's investigator) and the hook call in
`_keelbot_fix`. It does three things:

1. `pin` gave `SESSION` with no switch → raises `NeedsSwitch`;
2. `ready(connection, dispatch_keys(...))` fails → raises `NotConnected(why)`;
3. else returns the model and its key bundle (4.1).

`NotConnected` and `NeedsSwitch` derive from **`BaseException`**, like `CancelledError` and `GraphBubbleUp`, so the
`except Exception` handlers on the way (the librarian repair, the marker re-ask, the ladder's investigator, the doctor's
crash handler, `_keelbot_fix`) cannot swallow them and go on without the call. **One** handler, in the compiler's node
wrapper (the function that runs every step kind), catches them:

- **No answer was taken yet in this node run** (the compiler counts `_ask` calls per run: `ctx.asked_in_node == 0`):
  the handler asks the pause now; it is this run's only question.
- **An answer was taken already** (the suite gate's `keelbot_fix` choice was answered, then the KeelBot call is what
  failed): the handler does not ask. It records `state.connection_wait = {step, why, kind}`, emits the note "KeelBot
  could not run: connection X is not connected", and returns `goto step.id`. The node's next run begins with that
  pause as its first and only question (a check at the top of the node wrapper, before the step's own code), so the
  suite choice is not replayed and nothing earlier is called again.
- In both cases the agent calls that finished before stay finished (`ctx.done_calls`, the doctor's existing rule:
  "try again runs only the others").

The pause:

- `NotConnected` → a `failure` pause (never auto-answered: `run_mode.SAFETY`): "Connection Anthropic is not connected:
  keel has no API key for it. Add it in Settings › Models & keys and try again, or stop the flow." Choices: **try
  again** (`goto step.id`; the api's resume sends the connection's keys as they are now, so a key added meanwhile
  counts), **stop the flow**.
- `NeedsSwitch` → 4.5a's `connection` question.

The suite gate offers `keelbot_fix` only when the connection is an API connection and ready when it asks; on a session
connection it is not offered (KeelBot is keel's own agent) and the gate says why. A call that fails **at the provider**
(wrong key, server down) is not `NotConnected`: it fails the step as today (the doctor), with no switch.

**A connected session** (the flow is bound to one session id):

- **Stable id.** keel's MCP server makes a random secret once per process (`state["secret"]`) and sends it with
  `keel_session_open`; the hub's session id is `sha256(secret)[:16]`. After an **engine** restart the same MCP server
  opens again (its next call gets 404, as today) with the same secret, so it gets the **same id** and the flow goes on.
  When the person restarts **their client** (a new MCP server process), it is a new session with a new id: the old
  flow keeps waiting for the old one; the person moves it (4.5c). An MCP server of an older keel without a secret gets
  a random id as today.
- **Hand-out** (`next_order`): a work order of a bound flow goes only to its session; the "the other one went quiet,
  take it over" rule stays only for legacy flows.
- **Gone** (no sign of the flow's session for `GONE_S`; `is_gone` checks that session, not any session of the
  project): the Inbox card offers **keep waiting**, **move this flow to <client> (<folder>, <id>)** per other connected
  session of the project (4.5c), **run this step on <API connection>** per ready API connection (4.5a), **stop**.

### 4.5 Who may answer what (the trusted paths)

Today a session's report and a person's answer reach the waiting session step the same way: `engine.resume(...,
payload)`, and the step reads `payload.report` (`session_steps.run`). So anyone who can resume the flow could send a
"report", and the gone card only changes how the wait looks. The new rules are checked **in the engine, at
`_resume`, before** the answer is accepted, any key is taken, or the wait is ended (`session_service.ended`):

| Answer to a session wait | Who may send it | Checked |
|---|---|---|
| a work order's report (plan, build, fix) | only `session_service.report`, inside the engine | `_resume(..., via={"session": sid})` is an internal argument, not part of the HTTP body; `payload.report` and `payload.gone` from `POST /threads/{tid}/resume` are refused (400 "a report comes only through keel_session_plan / keel_session_done"); `sid` must be `state.connection.session` **now** (a report that arrives after a move is refused, 409); `_waiting_for` does the same check for `todo` |
| **keep waiting**, **stop** | anyone who may answer the flow today (the Flow page, the Inbox, MCP `keel_answer`) | no target; the run mode may answer keep waiting (`auto`: a plain approve), never stop |
| **run this step on <API connection>** (4.5a), **run the goldfish review on <API connection>** (4.5b), **move to <session>** (4.5c) | a **person** only | below |

A person-only answer:

- The question is a `connection` pause: in `run_mode.PERSON` (keel never answers it, in any mode) with
  `waiting.person: true`; on the session wait, the person-only choices are listed in `waiting.person_choices`.
- The api sends `person: true` with a resume only from keel's own screens (the Flow page, the Inbox; Slack's `by:
  slack:<who>`). An MCP caller is never a person here, **at any level, admin too**: a connected session or an agent must
  not approve its own switch. The engine refuses a person-only choice without `person: true` (403 "only a person
  chooses another connection for this flow; answer it in keel").
- The answer is bound to the question: `question_id` must be the waiting one (as today), `payload.choice` must be one of
  its choices, and `payload.switch_to` must be one of the targets **listed in that question** (`question.targets`, made
  when it was asked: the ready API connections, or the other connected sessions). Anything else is refused (400) and
  the question stays. The target is checked ready again (`ready`), and only then are its keys taken.
- **cancel** / **keep waiting** need no target.

#### 4.5a One step on an API connection

- **The approval is a durable attempt.** On a valid answer, `_resume` writes it **before** launching the run, in a new
  engine table `keel_thread_switches(tid, attempt, step, to, by, question, at, state)`: `attempt` is a new id,
  `state` is `open`. This row, not the checkpoint, is the approval. The engine's `state()` shows the open attempt as
  `connection.switch = {attempt, step, to}`.
- **Keys of the attempt.** The resume that carries the answer brings the target's keys (the api adds
  `keysFor(target)` because the answer names it). The engine keeps them apart, in `self.switch_keys[tid][attempt]`,
  and `dispatch_keys` gives them only to calls of that step while the attempt is open. After a restart the api's
  `keysForThread(tid)` asks the engine for the thread's live state (`engine.thread(tid)`, not the stored projection)
  and adds `keysFor(connection.switch.to)` while a switch is open; so a restart right after the approval or in the
  middle of the step still has them. A saved key works without an env key.
- **Scope.** The attempt covers runs of that step **until it leaves the step**: a retry at the same step (the doctor's
  try again, a not-connected try again) stays in the attempt. When the step returns a `goto` to another step, the flow
  stops, or it fails, the attempt is closed (`state: done | stopped`), the engine drops its keys, and the next step goes
  to the session again.
- **Rewind** closes every open attempt of the thread (`state: rewound`) before it relaunches. An old checkpoint's data
  never opens an attempt (today's `data.session_harness` flag goes; `session_steps.run` asks the table), so a later
  visit to that step, after a rewind or a loop back, waits for the session again and needs a fresh approval.
- The step line says "ran on Anthropic · sonnet (you chose it; this flow runs on Connected session · Claude Code)".

#### 4.5b The goldfish review of a session flow

A goldfish must not have seen the plan, and the session wrote it, so the review runs keel's own agents on an API
connection, only after the person says so:

- The plan gate's **Goldfish** choice then asks the `connection` question: "The goldfish review runs keel's own agents.
  Run it on <connection> (your API key)?", one target per ready API connection, and **cancel**. With none ready the
  choice is not offered and the gate says why.
- On a valid answer the child flow is started with `connection = target` (an explicit pin: 4.8 never replaces it) and
  **only the target's keys** (`start_child` filters to `dispatch_keys(target)`; the resume with the answer brought
  them). The child's own resumes and restarts use its own `state.connection` (`keysForThread(child)`). The parent
  opens no attempt and keeps no target keys.
- **cancel** → back to the plan gate, nothing started. The parent's next step (build) goes to the session as before.
- In `auto` mode the plan gate does not pick Goldfish by itself; a picked Goldfish's `connection` question waits for the
  person like any `PERSON` pause.

#### 4.5c Move the flow to another session

- Targets: the other connected sessions of the same project. On a valid answer `state.connection.session` becomes the
  new id (`connection.moves += [{from, to, by, at}]`), the old work order is handed to the new session, and a report
  from the old one is refused from then on.

### 4.6 Flows a flow starts

`start_child` (goldfish review, a hunt's fix flow, `escalate_to feature`) gives the child the parent's `connection`
as it is (an API parent: the child is pinned to it, which fixes the API side of #212), with `dispatch_keys` of it. A
session parent: only 4.5b. A legacy parent: 4.1. A child's connection is never resolved again from settings or
`KEEL_FAKE` (4.8).

### 4.7 Showing it

- **Flow page header**: "Runs on: Anthropic · sonnet", "Runs on: Connected session · Claude Code (3f9c…)", "Runs on:
  Fake model (KEEL_FAKE=1)", or the legacy line.
- **Flow stream / step line**: each `agent.started` shows its connection and model: "explorer · Anthropic · opus"; a
  pinned step adds "(its own model codex · gpt-5.5 is on another connection)"; a switch or a move says who chose it.
- **Model table** (`thread_models.view`): each step's model is `pin(connection, shown_model(...))`, with `pinned_from`.
- **MCP**: `keel_status` and `keel_flows` add `connection: <label>`.

### 4.8 The fake model: decided once, at the start

- `KEEL_FAKE=1` is read **once**, in `Engine.start_thread` of a **top-level** flow (no `parent`): when it is set, the
  flow's connection becomes `{"kind": "api", "provider": "fake", "why": "KEEL_FAKE", "asked": <the picked one>}`.
- From then on the connection decides, not the flag: dispatch uses `pin` without `models.effective`, so a real flow
  restored while the flag is on still runs real, and a fake flow restored without it still runs fake.
- A child never reads the flag: it gets the parent's connection or, for 4.5b, the person's target.
- The api's `refuseFake` checks the connection (4.2); a `fake` connection the engine made from `KEEL_FAKE` is shown as
  such on the header, never as the provider that was asked.

### 4.9 Durable answers (round 3 fixes)

These rules replace the parts of 4.4 and 4.5a they touch.

**a) A pause remembers its action (`state.pending`).** A node never asks a connection question in the run that found
the need. It **returns** first, with `goto step.id` and

```json
"pending": {"step": "…", "wait": "<wait id, b>", "kind": "not_connected | keelbot_fix | goldfish_target | needs_switch",
            "why": "…", "inputs": {…}}
```

so the action and its inputs (the KeelBot text, the goldfish seed, the targets) are in the checkpoint before anything
is asked. The node wrapper checks `state.pending` for this step **at its top, before the step's own code**, and asks
its question as that run's only question. The answer is handled there, before the step body runs again:

- **stop** → END (`status: stopped`);
- **try again** → `ready` again; not ready → the same `pending` with a new wait (one question per run); ready → clear
  `pending` and **run the saved action**: `keelbot_fix` runs `_keelbot_fix` with the saved text, then the suite runs
  again (`goto step.id`); `not_connected` runs the step body (the agent calls that finished stay done, `done_calls`);
- **goldfish target**: the plan gate's Goldfish choice only writes `pending.kind = goldfish_target` (with the
  targets) and returns; the next run asks the target question. Its wait id differs from the plan gate's, and it needs
  a `switch_to` from its own target list, so the plan gate's answer can never satisfy it. **cancel** clears `pending`
  and goes back to the plan gate.

`_dispatch`'s `NotConnected` / `NeedsSwitch` are caught by the node wrapper, which only writes `pending` and returns:
the same path whether or not the node took an answer before (the suite gate's choice is not replayed: it was
consumed in the run that ended).

**b) A wait id per visit, and a switch that survives a crash.**

- **Wait id.** `question_id` names a question by step, kind and title, so it repeats on every visit. Each waiting
  question gets `wait = "<question_id>:<checkpoint id the node run started from>"` (`Engine._waiting` adds it). A new
  visit, a loop back, a rewind or a retry starts from another checkpoint, so it has another wait id. A person-only
  answer must carry the wait id it was given (`payload.wait`); another one is refused (409 "this question was asked
  again; read the new one").
- **The approval row.** `_resume` writes `keel_thread_switches(tid, attempt, wait, step, to, by, answer, at, state)`
  with `state = accepted` **before** it launches the run. The graph state is the truth of the scope: the node that
  takes the answer writes `data.switch = {attempt, step, to}` in its checkpoint; the node that leaves the step clears
  it in the checkpoint that leaves; dispatch gives the attempt's keys only while `data.switch.attempt` is the row's
  attempt.
- **Recovery after a crash.** At start-up the engine looks at every row with `state = accepted` (whatever the thread's
  status says, `waiting` too), and the thread's latest checkpoint:
  - still waiting at the row's `wait` → the answer was never consumed: the thread joins `pending` and is relaunched
    with `Command(resume=row.answer)` once the api sends its keys (as `continue_after_restart` does for running ones);
  - `data.switch.attempt == row.attempt` → in use: the row becomes `open`, the thread continues as a running one;
  - neither (the flow moved on, a rewind) → the row becomes `closed`. Rows are reconciled the same way after each node
    run. A rewind closes every row of the thread.
- The api's `continueAfterRestart` asks the engine for these threads too (`GET /threads/recover`: running ones plus
  ones with an accepted or open row), so their keys come back.

**c) A session proves who it is.** keel's MCP server makes `secret` (32 random bytes) once per process and keeps it.

- `keel_session_open {project, client, folder, secret}`: the hub stores `sha256(secret)`; the session's **id** (the
  label on screens, in lists and in `connection.session`) is `sha256("id:" + secret)[:16]`, so knowing the id gives
  nothing.
- Every session call (`next`, `todo`, `plan`, `done`) sends the secret (header `X-Keel-Session`); the engine finds the
  sender **by the secret's hash**, never by an id in the body or the path. A call without a known secret is refused
  (401 "open the session again").
- A session opened without a secret (an older keel's MCP server) can still serve legacy flows, but Start a flow and
  `keel_start_flow` do not offer it for a bound flow ("update keel's MCP server").
- After an engine restart the same MCP process opens again with the same secret, so it is the same session (same id).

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
6. **two local servers**: the flow on `local:gpu-box` → a model of `laptop/…` is pinned to gpu-box's model, and the
   runner's `keys["local"]` holds **only** gpu-box's config; gpu-box removed from the config on resume → not connected,
   never `laptop`; a flow started with a bare id while only gpu-box existed, then a second server added → still
   `gpu-box/<model>` with only gpu-box's config; a contributed key named `local` is dropped.
7. **cheaper / stronger / final review / deep check on another provider**: not used; the cap pauses; inspecting a
   stronger candidate on another connection asks nothing.
8. **a per-flow pick of another provider** is refused.
9. **no model** → the connection's model, never fake.
10. **fake decided at the start**: `KEEL_FAKE=1` at a top-level start → `fake (KEEL_FAKE)`; a real flow restarted with
    the flag on → its runner calls stay real; a fake flow restarted without it stays fake; a goldfish child targeted at
    `claude` under the flag runs on `claude`; an inherited child keeps the parent's pin.
11. **every call site pauses**: the guard fails in (a) an agent step's first call, (b) the librarian repair, (c) the
    marker re-ask, (d) the ladder's investigator, (e) the KeelBot fix after the suite gate's answer → each ends in one
    not-connected pause, no runner or hook call, none of them is skipped; in (e) the suite question is not answered
    again by the old answer, and the agents that finished before are not run again.
12. **API child flow**: the plan gate's goldfish on an API flow runs on the parent's connection with only its keys.
13. **session flow, goldfish**: Goldfish asks the `connection` question; `auto` mode does not answer it; an answer from
    MCP (write and admin level) is refused (403); a target not in the question is refused (400); cancel starts nothing;
    an answer naming `claude` with a saved key and no env key starts the child on `claude` with only that key; the
    parent keeps no target keys; the parent's next step goes to the session.
14. **session flow, one-step switch**: "run this step on claude" by a person runs that step only on claude; the same
    answer from MCP is refused; in `auto` mode the wait is answered only with keep waiting; an engine restart right
    after the approval and another in the middle of the step both keep the attempt and its key; a doctor retry at the
    same step stays in the attempt; the next step goes to the session; a rewind to before the step, and a later loop
    back to it, both wait for the session again and need a new approval.
15. **a connected MCP session**: plan and build go to the bound session, no runner call; **two sessions in one
    project**: the second session never gets the order and its report is refused (409); a `payload.report` sent to
    `POST /threads/{tid}/resume` is refused (400); the bound session re-opens after an engine restart with the same
    secret → same id, the flow continues; a new MCP process (new id) → the flow waits, the gone card offers "move to"
    it; after a person's move, a report from the old session is refused.
16. **legacy and omitted**: an old flow loads as `legacy`, keeps its per-agent models and today's keys; a new
    `start_thread` without `connection` derives the default's provider, without a default is refused; `kind: legacy`
    in a start is refused; a child of a legacy parent gets an API connection.
17. **model table**: `thread_models.view` shows the pinned model with `pinned_from`, the same as `agent.started`.
18. **durable pauses**: the KeelBot fix: not connected at the hook → `pending`, try again with the key → the hook
    **runs** with the saved text, then the suite runs; the plan gate's Goldfish answer cannot answer the target
    question (another wait id, no target); cancel goes back to the plan gate.
19. **crash after an approval**: the row is written, the engine stops before the graph takes the answer → after the
    restart the thread (status waiting) is relaunched with the saved answer and its keys; a stop after the node took it
    → it continues with the attempt; a late answer with the wait id of an earlier visit is refused.
20. **session secret**: two MCP clients of one project: B cannot poll, send todos or report for A's flow, even with
    A's id; a session without a secret is not offered for a bound flow.

api (Kotlin): `buildStart` with `connection` (ready / not ready → 409 / a start `model` that disagrees → 400 / cheaper
on another connection refused / fake connection without consent refused / keys of the connection only / Copilot
machine login / a local server), a session start (other project, not connected, wrong flow), `keysForThread` for
api, session (+ an open switch, read from the engine's live state) and legacy, `person: true` only from keel's own
screens (never MCP, any level), contributed keys cannot set a connection key name; the shared `onConnection` table. MCP:
`keel_start_flow(connection=…)` refused and accepted, `"session"` resolves to its own session, the session secret
re-open. Web: the Run with field for every flow, a picked session that disconnects stays picked and blocks Start, the
Flow page header, the step line (`StartFlow`, `FlowPage` tests). A browser check of the Start drawer and the Flow page
(desktop and 390 px).

## 6. Parts and order

| Part | What | Who |
|---|---|---|
| A | engine: `connection` in the start body and state, identity + readiness + `dispatch_keys` (`models/connection.py`), `pin`, `_dispatch` and the node wrapper's one pause, legacy/omitted rules, fake at the start, cap/escalation/final review/per-flow pick, session binding (hand-out, reports only from inside the engine, stable id, gone card, move), the `connection` pause, `keel_thread_switches`, child flows, the model table, tests 1–17 | Starmind |
| B | api (Kotlin + api-py): `connection` in the start request, the order in 4.2, `ready`/`onConnection`, keys of the connection only (+ an open switch), contributed-key precedence, session start checks, `person: true` from keel's screens only; MCP `keel_start_flow`/`keel_flows`/`keel_status`, the session secret | Forge or Blaze, after A's engine contract is in the branch |
| C | web: Run with for every flow (sessions by name, kept when disconnected), Flow page header, step line, the `connection` question in the Inbox; browser check | Pixel or Dash, after B |

One branch, one PR, `Closes #267`. Docs: `docs/GUIDE.md` (Start a flow), `docs/HARNESS_MODE.md` (connected session).

## 7. Open questions for Milad

1. A flow on a connected session: the goldfish review asks to run on an API connection (4.5b). The other way is new
   work orders that send each goldfish stage to the session (bigger; the session is not a fresh mind). Plan: ask first.
2. Agents with their own model on another connection run on the connection's model (4.3). The other way is to refuse
   the start until the person changes those agents. Plan: run on the connection's model and say so.

## 8. Review rounds and what changed

Round 1 (STU-177, commit f450fc03):

| # | Finding | Where it is answered |
|---|---|---|
| 1 | pin the exact MCP session end to end | 4.1 (session id), 4.2 (session start check, web keeps the pick, MCP `"session"` = its own), 4.4 (stable id from a secret, hand-out, reports, gone card, move), tests 14 |
| 2 | session exceptions precise, person-only, keys | 3.4, 4.5 (`connection` pause in `PERSON`, `person: true`, `switch_to`, scope, keys on resume and restart, child keys filtered), tests 12–13 |
| 3 | one identity + readiness at start and dispatch | 4.1 (identity table, `local` = one server, readiness table, Copilot machine login), tests 5–6 |
| 4 | legacy and omitted paths | 4.1 (legacy marker, today's keys, no global `effective` change, new threads must resolve, legacy children), test 15 |
| 5 | KeelBot fix and the ladder investigator | 2, 4.3, 4.4 (one guard, re-raise in the ladder, KeelBot fix keys/model, not on a session), test 10, runner/hook assertions |
| 6 | start precedence, cheaper, forced fake | 4.2 (order 1–7, `model` vs `connection`, fake on the connection, `KEEL_FAKE` resolved at start), test 9 |
| 7 | §2 corrections | 2 (deep check; missing model vs missing key) |

Round 2 (STU-178, commit d683b705):

| # | Finding | Where it is answered |
|---|---|---|
| 1 | bound session and person approval at the resume boundary | 4.5 (the table: reports only through `session_service.report` with an internal `via`, `payload.report` refused on the HTTP resume, the session checked against the connection **now**; person-only choices with `person: true` from keel's screens only, bound to the question's id, choice and listed targets, checked before keys are taken or the wait ends; keep waiting / stop / cancel without a target), 4.5c, tests 13–15 |
| 2 | durable one-step approval, keys per attempt, rewind | 4.5a (`keel_thread_switches` written in `_resume` before the launch, attempt keys kept apart, the api reads the engine's live state after a restart, scope until the step is left, rewind closes attempts, old checkpoint data never opens one), test 14 |
| 3 | forced fake decided at the start, kept to dispatch | 4.3 (no `effective` in non-legacy flows), 4.6, 4.8, test 10 |
| 4 | the pause reachable at every call site, one question per node run | 4.3 (`pin` pure, inspection apart from dispatch), 4.4 (`_dispatch`, `BaseException` errors, one handler in the node wrapper, `connection_wait` for a node that already took an answer), test 11 |
| 5 | the exact local config | 4.1 "Local models" (canonical ids at the start, `dispatch_keys` with only the selected server, the guard checks the runner's bundle, contributed keys cannot set connection key names), test 6 |
| 6 | the model table | 4.7, test 17 |

Round 3 (STU-179, commit c4de5a08): 3 blockers, answered in 4.9 (a: durable continuation, b: recovery and the wait id
per visit, c: the session secret) and tests 18–20. Point 4 (settle in the build) is checked in the build: Flow page
and Inbox take `person` from the request identity, MCP admin cannot approve, the engine refuses outside reports, the
gone card uses the engine's target list. Milad (Nov 30): build it, no round 4. Section 7: the proposals are used.
