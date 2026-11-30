# keel inside Claude Code

A Claude Code mod (a plugin of function hooks) that brings keel into the Claude Code session you already use.
keel starts no CLI and never sees your Claude login: Claude Code does the work, keel adds what it knows and keeps
the calls that cannot be undone out.

```
 Claude Code (your login, your model)
 ┌──────────────────────────────────────────────┬───────────────────────┐
 │ chat                                          │ keel                  │
 │   Bash: npm test           ✔                  │  shop · main          │
 │   Bash: psql -c 'DROP …'   ✖ keel-gate T3     │  Rules: Normal        │
 │   Bash: git push           ? keel-gate T2     │  ⚑ look at the change │
 │                                               │    [ Approve ]        │
 ├───────────────────────────────────────────────┴───────────────────────┤
 │ ⚑ keel: look at the change waits for you   [ Open keel ] [ Hide ]     │
 │ keel: shop · Normal · 1 running · ⚑ 1 waits                           │
 └───────────────────────────────────────────────────────────────────────┘
        │ keel2 mcp (keel's MCP server, which the mod starts)
        ▼
      keel
```

## What it does

| Where | What |
|---|---|
| System prompt | A short **brief** from keel at the session's start (the project, the rules mode, what keel-gate does, who answers keel's gates). No tool call; it stays the same for the whole session, so the prompt cache holds. |
| Before each call | **keel-gate** judges Bash, Edit, Write, MultiEdit, NotebookEdit, Read, Grep, Glob and LS: a call that cannot be undone (T3) is refused, a hard-to-undo one (T2: a push, a deploy) asks you, and keel's safety rules apply (`.env` and other secrets, keel's keys, git settings, force push, `--no-verify`, history rewrite, immutable migrations). Anything else goes on to Claude Code's own permission rules. Every judged call is a line in keel's History (Safety & History › History, under "Claude Code"). |
| keel's gates | Only you answer them: the model's calls of `keel_approve_gate`, `keel_answer`, `keel_edit_gate` and `keel_reject_with_document` are refused. |
| Status line | `keel: shop · Normal · 1 running · ⚑ 2 wait` |
| Band | When something waits for you: its title, **Open keel**, **Hide**. A new item is also a toast. |
| keel pane | The project, the rules mode, what waits (a plain gate has **Approve**; the rest has the link to keel's Inbox), the newest flows, the link to the flow page. It refreshes every 15 seconds. |
| `/keel` | Opens the pane. `/keel status`, `/keel brief`, `/keel refresh`, `/keel start <flow> <request>` (for example `/keel start quick fix the cart total`). |

Outside keel's own flows there is no phase, so the phase rules and rule packs (a flow's) do not apply here: a call
is judged as in Safety only. keel's flows keep their own rules.

## What it looks like

Real screenshots, taken from a real Claude Code 2.1.327 session with the mod loaded against keel 0.42.0 (the model was a
scripted stand-in, so the calls are the ones the test needed; everything else is the real thing). Test report:
[docs/test-report-claude-code-mod-0.42.0.md](../../docs/test-report-claude-code-mod-0.42.0.md).

| | |
|---|---|
| The session's brief (`/keel brief`) | ![brief](../../docs/claude-code/01-session-brief.png) |
| Status line, band when something waits, and the keel pane with **Approve** | ![pane](../../docs/claude-code/02-status-line-band-pane.png) |
| `/keel status` | ![status](../../docs/claude-code/03-keel-status.png) |
| keel-gate refuses a call that cannot be undone (T3: `DROP TABLE`) | ![T3](../../docs/claude-code/04-keel-gate-t3-drop.png) |
| keel-gate asks you for a hard-to-undo call (T2: `git push`) | ![T2](../../docs/claude-code/05-keel-gate-t2-push-asks.png) |
| keel-gate refuses a `.env` read | ![env](../../docs/claude-code/06-keel-gate-env-read.png) |
| After **Approve** in the pane: the flow is running, the status line says `1 running · ⚑ 3 wait` | ![approved](../../docs/claude-code/07-pane-after-approve.png) |
| keel's History, the "Claude Code" lines (desktop) | ![history](../../docs/claude-code/08-history-claude-code-desktop.png) |
| The same on a phone (390 px) | ![history phone](../../docs/claude-code/09-history-claude-code-phone.png) |

## Install

keel must run on this computer (`keel2 start`) and `keel2` must be on the PATH. The folder you open in Claude Code
must be one of keel's projects (`keel2 add <folder>`); in any other folder the mod shows that and judges nothing.

At the prompt of a Claude Code terminal session:

```
/plugin install keel --marketplace MiladNalbandi/keel-v2
```

From a shell: `claude plugin install keel --marketplace MiladNalbandi/keel-v2`. (From a private fork, GitHub must know
you: an SSH key, or `gh auth login` then `gh auth setup-git`.)

The mod starts its own `keel2 mcp --write` server. If you already added keel with `claude mcp add keel`, Claude Code
uses that one.

## Settings

In Claude Code's config menu (or `pluginConfigs.keel` in settings):

| Setting | Values | Default |
|---|---|---|
| `guard` (keel-gate) | `on`: keel judges; when keel does not answer in 5 s, Claude Code decides and the status line says so. `strict`: while keel does not answer, changes (not reads) are refused. `off`: no check. | `on` |
| `client` (name in keel's History) | any short name | `Claude Code` |

## Develop

```bash
claude plugin validate clients/claude-code     # what the mod hooks and calls, and what the engine would refuse
claude plugin test clients/claude-code         # test/keel.test.tsx: the hooks against a stand-in keel
claude --plugin-dir clients/claude-code        # a session with the mod loaded from this folder (reloads on save)
```

keel's side: `keel_client_view` and `keel_gate_check` in `engine/keel_engine/mcp_client.py`, the check in
`engine/keel_engine/safety/client_gate.py` (tests: `engine/tests/test_client_gate.py`).
