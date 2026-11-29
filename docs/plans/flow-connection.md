# One connection per flow (#267)

Status: plan, round 0 (not reviewed yet). Issue: #267. Related: #212 (a goldfish review from a gate ran on the fake model).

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
5. a flow's last review is raised to Settings › Review's final model (`review_config.final_model`), which can be any
   provider,
6. `models.effective(None)` gives the **fake model** when nothing matched.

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
| a cap reached, `on_cap: cheaper` | `cheaper_model`, any provider; a start with a used-up cap starts **every** agent on it | `compiler_agent.py` budget, `buildStart` `limits.cheaper` |
| escalation, the stall ladder | `stronger_model`, any provider | `compiler_code.py` `_escalate_model` and the stall ladder (`ladder_escalated`) |
| a flow's last review | Settings › Review's final model, any provider | `review_config.final_model` |
| a per-flow pick during the flow | any provider | `thread_models.py` |
| a goldfish review from the harness plan gate (`plan_goldfish`) | a child `design-review` flow on the parent's start `models`: a flow run by a connected session gets keel's API models, or the fake model when there is no key (#212) | `compiler_code.start_flow`, `service.start_child` |
| no model at all | the fake model, silently | `models.effective` |

Only the harness flow (and the build flows it stands in for) can run on a connected session (`runner: session`); its
plan and build steps go to the session, every other agent step of the flow (today: the goldfish child flow) runs on
keel's API models.

Calls that are **not** flow steps keep their own model and are out of scope: KeelBot chats (each chat has its model),
Code Review's claim check (`ReviewJudge`), the api's start Doctor (`WorkspaceDoctor`, before the flow starts), task
picking (`task_pick.py`). No KeelBot call runs inside a flow today (checked: `models.runner_for` and `models.ask`
callers).

## 3. What changes (summary)

1. A flow has **one connection**, picked at the start and kept in its state: `api:<provider>` or `session:<id>`.
2. Every agent step of the flow, and every flow it starts (goldfish review, a fix flow, an escalated feature), runs on
   it. A model of another connection is never used: the step gets the connection's model instead (3.3).
3. When the connection is not there (no key, no server, the session is gone), the step **stops and says so**:
   "connection X is not connected". keel never switches to another connection or to the fake model by itself. The
   person may switch, with a click that names the new connection (4.4).
4. The connection shows on the Start drawer, the Flow page header and each step's line in the flow stream.
5. Flows at once may use different connections; each keeps its own (it lives in the flow's state, not the project).

The default does not change for a person with one connection: the flow starts on the project default model's provider,
as today.

## 4. Design

### 4.1 The connection value

The flow's start body and state get `connection`:

```json
{"kind": "api", "provider": "claude", "model": {"provider": "claude", "mode": "api", "model": "sonnet"}, "label": "Anthropic · sonnet"}
{"kind": "session", "session": "s-…", "client": "Claude Code", "label": "Connected session · Claude Code"}
```

- `kind: api`: keel's harness on that provider (`claude`, `codex`, `copilot`, `vertex`, `local`, or `fake` only when
  the person picked it: demo project, `allow_fake`, `KEEL_FAKE=1`). `model` is the connection's model: what a step gets
  when its own model is on another connection (3.3). Default: the project default model when it is on this provider,
  else the provider's first model in keel's catalog (`models/catalog.py`).
- `kind: session`: a connected session (`runtime/sessions.py`). Only the flows that can run on a session today offer it
  (the harness flow and the build flows it stands in for). The flow's `data.runner: session` and `session` stay as
  they are; `connection` is the one place the UI reads.
- A flow from before this change has no `connection`: the engine derives one at load (`runner: session` → the
  session; else the provider of `models.default`) and keeps today's per-agent models for it (no behaviour change for
  old flows; only new starts are pinned).

### 4.2 Picking it at the start

- **Web, Start a flow**: the "Run with" field shows for **every** flow (today: only harness-fit flows). Its options:
  each provider that is set up (the api's `ConnectionService.connections()`, `keySet` true; a local or Vertex server
  that is ready), one line per connected session (only for session-fit flows), and the fake model only on the demo
  project or after "Run with the fake model anyway". Default: the project default model's provider. The model line
  under it ("Agents use …") says the connection's model and, when some agents' own models are on another connection,
  "N agents have their own model on another connection: they run on <model> in this flow".
- **MCP**: `keel_start_flow` gets `connection` (`"claude"`, `"codex"`, `"copilot"`, `"vertex"`, `"local"`,
  `"session"`; `engine: "session"` still works and means `connection: "session"`). An unknown or not-set-up connection
  is refused with the list of the ones there are. `keel_flows` / `keel_status` show each flow's connection.
- **api**: the start request (`POST /api/projects/{pid}/threads`, the Kotlin `StartRequest` and api-py's pass-through)
  takes `connection`; `buildStart` checks it is set up (`ConnectionService`), refuses with "connection X is not
  connected" (409) when not, and sends it in `StartThread`. `keysFor` and `keysForThread` send the key of the flow's
  connection (they send every agent's provider today).
- `LocalOnly.check` (Settings › local models only) checks the connection's model, not each agent's.

### 4.3 Each step on the connection

One function, `thread_models.pin(connection, model) -> model`, is the last line of `Compiler._model` and is used by
every place that computes a step's model:

- the model `_model` found (1–5 above) is on the connection's provider → it is used as it is (an agent's own Opus for
  the spec and Sonnet for the code stay, a stronger or cheaper model on the same provider stays);
- it is on another provider → the connection's `model` is used, and the step's `agent.started` event says
  `pinned_from: "<provider> · <model>"`;
- there is none → the connection's `model` (never `FAKE`). `models.effective(None)` raises `ModelError("this flow has no
  model")` instead of returning the fake model; `KEEL_FAKE=1` keeps forcing the fake model (an explicit setting for
  tests and the demo), and the connection then says `fake (KEEL_FAKE)`.

Paths that switch models today:

- **cap, `on_cap: cheaper`**: the cheaper model is used only when it is on the flow's connection. Otherwise keel pauses
  and asks, as `on_cap: pause` does, and the question says why ("the cheaper model is on OpenAI; this flow runs on
  Anthropic"). The same at the start (`buildStart` `limits.cheaper`): a used-up cap whose cheaper model is on another
  connection refuses the start with that reason.
- **escalation / the stall ladder / a last review**: a stronger model on another connection is not used: the step stays
  on its pinned model and the step line says "no stronger model on <connection>".
- **a per-flow pick** (`POST /threads/{id}/models`, `keel_agent_model` with thread/step): a model of another connection
  is refused: "this flow runs on Anthropic; pick one of its models, or start a new flow on OpenAI".

### 4.4 The connection is not there

- **api connection**: before each agent step the engine checks the connection has its key or server config
  (`models.key_for(provider, ctx.keys)`; vertex/local: their config parses). Missing → the step does not call a model;
  the flow pauses with a question at the step: "Connection Anthropic is not connected: keel has no API key for it.
  Add it in Settings › Models & keys and try again, or stop the flow." Choices: **try again**, **stop the flow**. A
  call that fails at the provider (wrong key, server down) fails the step as today (the same message, no switch).
- **session connection**: today's "session gone" Inbox card stays (keep waiting / run this step on keel's harness /
  stop). Its middle choice names the connection it would use and is a person's explicit switch: "Run this step on
  Anthropic · sonnet (your API key)". It is offered only for a provider that is set up; the step's line then shows that
  connection. keel never takes it by itself.

### 4.5 Flows a flow starts

`start_child` (goldfish review, a hunt's fix flow, `escalate_to feature`) gives the child the parent's `connection`.

- Parent on an api connection: the child is pinned to it (fixes the API side of #212: the design review cannot run on
  another provider or on the fake model when the parent does not).
- Parent on a session: keel's design-review agents cannot run on a session (a goldfish must not have seen the plan, and
  the session wrote it). The plan gate's **Goldfish** choice then asks first: "The goldfish review runs keel's own
  agents. Run it on <provider · model> (your API key)?" with one option per api connection that is set up, and
  **cancel**. With no api connection set up the choice is not offered and the gate says why. Nothing starts without
  that answer (the rest of #212, the report header and fake tokens, stays in #212).

### 4.6 Showing it

- **Flow page header**: "Runs on: Anthropic · sonnet" or "Runs on: Connected session · Claude Code" (from
  `state.connection`).
- **Flow stream / step line**: each agent step's line (`agent.started`) shows its connection and model:
  "explorer · Anthropic · opus"; a pinned step adds "(its own model codex · gpt-5.5 is on another connection)".
- **MCP**: `keel_status` and `keel_flows` add `connection: <label>`.

## 5. Tests

Engine (`tests/test_flow_connection.py`, real providers with the runner stubbed, as in the reproduction):

1. **one connection**: every `agent.started` of a feature flow is on it.
2. **several connections**: agents with models on three providers, the flow on `claude` → every step on `claude`;
   an agent's own `claude · opus` stays opus; the others get the connection's model and `pinned_from`.
3. **two flows at once** on `claude` and `codex` → each flow's steps stay on its own.
4. **the selected one is not connected**: no key for the flow's provider → the first agent step pauses with "connection
   … is not connected", no model call, no other provider.
5. **cheaper / stronger / final review on another provider**: not used; the cap pauses and asks.
6. **a per-flow pick of another provider** is refused.
7. **no model** → no fake model (`effective(None)` raises); `KEEL_FAKE=1` still runs fake.
8. **child flow**: the plan gate's goldfish review on an api flow runs on the parent's connection; on a session flow it
   asks first and starts nothing without the answer.
9. **a connected MCP session**: a harness flow with `connection: session` sends plan and build to the session, calls
   no model of keel's; the session goes away → the step waits (today's Inbox card), never runs on another connection by
   itself.
10. an old flow without `connection` loads with a derived one and keeps its per-agent models.

api: `buildStart` with `connection` (set up / not set up → 409 / keys of the connection only / cheaper on another
connection refused); web: the Run with field for every flow, the Flow page header, the step line (`StartFlow`,
`FlowPage` tests); MCP: `keel_start_flow(connection=…)` refused and accepted, `keel_flows` shows it. A browser check of
the Start drawer and the Flow page (desktop and 390 px).

## 6. Parts and order

| Part | What | Who |
|---|---|---|
| A | engine: `connection` in the start body and state, `pin`, no fake fallback, not-connected pause, cap/escalation/final review/per-flow pick, child flows, session goldfish question, tests 1–10 | Starmind |
| B | api (Kotlin + api-py): `connection` in the start request, the check, keys of the connection only, cap refusal; MCP `keel_start_flow`/`keel_flows`/`keel_status` | Forge or Blaze, after A's engine contract is merged into the branch |
| C | web: Run with for every flow, Flow page header, step line; browser check | Pixel or Dash, after B |

One branch, one PR, `Closes #267`. Docs: `docs/GUIDE.md` (Start a flow), `docs/HARNESS_MODE.md` (connected session).

## 7. Open questions for Milad

1. A flow on a connected session: the goldfish review asks to run on an api connection (4.5). The other way is new work
   orders that send each goldfish stage to the session (bigger; the session is not a fresh mind). Plan: ask first.
2. Agents with their own model on another connection run on the connection's model (4.3). The other way is to refuse
   the start until the person changes those agents. Plan: run on the connection's model and say so.
