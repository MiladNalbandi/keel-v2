<p align="center">
  <img src="docs/brand/keel-logo.svg" width="300" alt="keel v2">
</p>

<p align="center">
  <b>keel makes your coding agent smarter, more organized, and better at working with other agents.</b><br>
  Your agent connects to keel over MCP and gets what it needs to know about your project. keel does not control or manage your agents.
</p>

<p align="center">
  <a href="https://github.com/MiladNalbandi/keel-v2/actions/workflows/ci.yml"><img src="https://github.com/MiladNalbandi/keel-v2/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/MiladNalbandi/keel-v2/releases/latest"><img src="https://img.shields.io/github/v/release/MiladNalbandi/keel-v2?color=8b6dff&label=release" alt="Latest release"></a>
  <a href="https://github.com/MiladNalbandi/keel-v2/pkgs/container/keel-v2"><img src="https://img.shields.io/badge/docker-ghcr.io-8b6dff?logo=docker&logoColor=white" alt="Docker image"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/MiladNalbandi/keel-v2?color=8b6dff" alt="License"></a>
</p>

<p align="center">
  <a href="https://github.com/MiladNalbandi/keel-v2/releases/download/v0.18.49/keel-v2-explainer.mp4">Video</a> ·
  <a href="#start">Install</a> ·
  <a href="docs/GUIDE.md">Guide</a> ·
  <a href="https://github.com/MiladNalbandi/keel-v2/wiki">Wiki</a> ·
  <a href="#plugins">Plugins</a> ·
  <a href="https://github.com/MiladNalbandi/keel-v2/releases">Releases</a>
</p>

<p align="center">
  <a href="https://github.com/MiladNalbandi/keel-v2/releases/download/v0.18.49/keel-v2-explainer.mp4"><img src="docs/keel-video.jpg" alt="Watch the 4-minute tour of keel v2: a flow from spec to tested commits, the Inbox, Code and Code Review, KeelBot, plugins, the Supervisor, the budget, the terminal app and the phone app" width="640"></a>
  <br><sub>The 4-minute tour (MP4): start, a flow, the Inbox, Code Review, KeelBot, plugins, the Supervisor, the terminal and the phone.</sub>
</p>

<p align="center">
  <img src="docs/keel-tui.gif" alt="keel's terminal app: keel's name and logins on top, a flow started from the prompt, its agents at work, the flow rail at a gate, KeelBot answering as it writes, and a diagram of the flow" width="900">
  <br><sub><code>keel2</code>, keel's terminal app — recorded from a real run on keel's test model, not drawn. Parked since 0.37.1: it keeps working, new features land in the web app and the IDE plugins.</sub>
</p>

<p align="center">
  <img src="docs/keel-v2.gif" alt="keel v2: the budget bar, a flow waiting at a gate, the inbox, Settings › Plugins (keel core and a plugin on for this project or all projects), the database diagram, the code graph, the Wiki with a spec and its build status, the repo, and a person approving the spec" width="900">
  <br><sub>The dashboard — recorded from a real keel v2 run (Claude Haiku on a small shop project), not drawn.</sub>
</p>

## Why keel

Your agent is good at code, but it does not know *your* project: how commits look here, which rules hold, what the
architecture is, which specs are already built. keel is the place it asks.

```
 your agent wants to commit
        │  asks keel over MCP: "how do commits look in this project?"   (keel_commit_style)
        ▼
 keel answers with the project's commit style
        │
        ▼
 your agent commits that way, like everyone on the project
```

What keel gives your agent:

| | |
|---|---|
| **Project knowledge** | architecture, domain, data, integrations: what the project is and how its parts talk |
| **Code and commit style** | how code is written here (`keel_knowledge`) and how commits look (`keel_commit_style`) |
| **Rules** | what may be changed and what is off limits (`keel_rules`); keel's own flows check them before each action |
| **Wiki** | the specs and docs, with their build state |
| **Graph** | what uses what: classes, functions, routes |
| **Shared context** | several agents on one keel see the same knowledge, specs, graph and keel's flows, so less is done twice |

**keel connects, it does not take over.** Your agent stays yours: Claude Code, Codex, OpenCode, Cursor or any MCP
client. It asks keel what it needs and keeps working its own way. The more agents use one keel, the more they gain
together.

**Connect your agent** (after [Start](#start)): **Help › Start here, step 3** shows the one line for your tool, for
example Claude Code (read level; add `--write` only if your agent should also decide gates and start flows):

```bash
claude mcp add keel -- "$(command -v keel2)" mcp
```

More: [the MCP levels and tools](docs/GUIDE.md#use-keel-from-claude-code-or-claude-desktop-mcp).

keel can also run its own flows (spec, test, code, review) with you approving the important steps: see
[How it works](#how-it-works).

## Start

You need [Docker](https://docs.docker.com/get-started/get-docker/).

**1. Install keel** (once)

```bash
curl -fsSL https://raw.githubusercontent.com/MiladNalbandi/keel-v2/main/install.sh | bash
```

**2. Start it for your project** (a git folder). Your browser opens http://localhost:8080.

```bash
keel2 start ~/path/to/your/project
```

**3. Log in:** **Connections › Set up login**, then pick Claude, Codex, GitHub Copilot, Vertex AI or a local model
(Ollama, LM Studio, vLLM).

**4. Start work:** **Flow › Start a flow**. Write what you want. Approve when keel asks you (◆).

### Or: keel desktop, no Docker (preview)

keel as an app for Linux and macOS (Apple chips). keel's engine, a small Java and a Python are inside: you only need
git. Download it from the [newest release](https://github.com/MiladNalbandi/keel-v2/releases/latest):

| Computer | File |
|---|---|
| Linux (x64) | `keel-desktop-<version>-linux-x86_64.AppImage`: make it executable (`chmod +x`), then open it |
| macOS (Apple chips) | `keel-desktop-<version>-mac-arm64.dmg`: drag keel to Applications |

The macOS app is not signed by Apple yet. The first time, macOS says it cannot check it: open **System Settings ›
Privacy & Security** and choose **Open Anyway** (or run `xattr -dr com.apple.quarantine /Applications/keel.app`).
How it works and its limits: [desktop/README.md](desktop/README.md).

## How it works

```
 you: "show each player's rank"
         │
         ▼
  1. spec     an agent writes what to build              ◆ you approve
  2. test     an agent writes a test that fails
  3. code     an agent writes code until the test passes ◆ you approve
  4. review   agents check the whole change              ◆ you approve
         │
         ▼
 done: tested commits on a new branch. keel never pushes.
```

**keel changes nothing in your project but the work.** keel keeps a project's config, rules, specs, knowledge and flow
state in its own storage, and its flow worktrees in its own folder: no `.keel` folder, no exclude lines. A project
that has a `.keel` folder from before keeps working; keel offers once to move it (and asks again before deleting the
old one). Teams that want config and rules in git turn on **Keep config and rules in the repo** in Settings. See
[where keel keeps its files](docs/GUIDE.md#where-keel-keeps-its-files-layouts).

## What you see

| Page | What it shows |
|---|---|
| **Flow** | the running flow, step by step; several flows side by side (a tab each), each on its own branch; the history of every flow |
| **Inbox** | everything that waits for you |
| **Tasks** | your tasks or Jira tickets; **Start** runs a flow for one |
| **Code · Map · Graph** | the code with Source control (branches, commit, push, pull request), the database diagram, and what uses what |
| **Code › Review** | pull requests to review: threads, line comments, and keel's check of each comment ([below](#code-review)) |
| **KeelBot** (in Code, ⌘I) | ask about the code; which workflow fits a piece of work (and start it); ask about a running flow; write a workflow of your own; fix things while a flow waits at a gate, or try an idea on its own branch |
| **Workflows** | the workflows as blocks, in folders, with how often each ran |
| **Settings › Plugins** | every plugin, on or off; **Database**, **Git**, **CI/CD** and **Code Review** also per project |
| **Quality** | how well each flow works with each model, run on small test projects; a drop shows in red |
| **Budget** | tokens and cost (a small bar shows it on top of every page) |
| **Help › Start here** | five set-up steps with what keel really sees (a project, a model, your AI tool over MCP, init, a first flow), and short guides with search; the first open shows a welcome with the tour |
| **Settings › Access** | where keel answers (this computer, Wi-Fi, Tailscale), your phones (pair one with a QR code, remove one: [below](#on-your-phone)), the AI tools that call keel over MCP, and updates |

## Plugins

keel is a small **core**. Everything else is a **plugin** that you turn on or off.

```
 keel core     flows, workflows, agents, gates, Inbox, budget, connections
   + Code      with Git, Code Review, Database, CI/CD and Cluster inside
   + KeelBot   + Graph   + Wiki   + Tasks (with Jira and GitHub Issues)
 parked        Org · Goals · Answers · Desk · Map · Record · Slack · Notify · Library · Links · Supervisor · keel Product
```

**Settings › Plugins** and **Add features** show them. The core plugins come with keel and are on. The **parked** ones
([docs/parked.md](docs/parked.md)) are in every keel too, but off until you turn them on, and they get no new features:
keel focuses on giving coding agents on any model what they need to know, and making what they did easy to read. Turn one on or off, or add
one from the **Marketplace**, and keel restarts in about 30 seconds. `keel2 start --core` starts keel with no plugin inside.

## Code Review

<p align="center">
  <img src="docs/keel-review.png" alt="keel's Code Review: a pull request's threads, one waiting for you, keel's check of the comment, and the thread inside the code" width="900">
</p>

- **Review pull requests in keel:** the list (to review, assigned, mine), files, diff, checks, threads, multi-line comments and
  a pending review you send in one go (GitHub and GitLab).
- **✦ Is the reviewer right?** keel checks a comment against the code and answers point by point ("Reviewer (ana) is
  right", "Author (you) is right", partly, "Unclear: keel could not decide") with a draft reply. One cheap call by default; the agent, model, effort and token cap are yours
  to set (Settings › Code Review threads). Nothing is posted for you.
- **✦ Address it** starts a small flow on the pull request's branch to make the change. keel never pushes.

## Supervisor

Parked ([docs/parked.md](docs/parked.md)). A plugin (off by default) that watches a project's flows like a careful colleague:

```
 flow waits at a gate ──► Supervisor reads the spec, the code, the rules and your earlier answers
                            ├─ sure     ──► answers it (or only suggests, in "shadow" mode)
                            └─ unsure, stuck or out of budget ──► calls you: an Inbox card with a short summary
```

It runs on a strong model, never raises a budget cap, and you can turn it on keel-wide, per project or per flow
(Settings › Plugins, or `/supervisor` in `keel2`).

## Flows

| Flow | Use it to |
|---|---|
| **quick** | make a tiny change (one agent, the tests, one look) |
| **implement** | write the code, then its tests; done when they pass |
| **small** | build a small feature, test-first, without the long ship part |
| **feature** | build something new |
| **change** | make a small change |
| **fix** | fix a bug (first a test that shows it) |
| **diagnose** | find a bug you cannot repeat yet |
| **review** | review your branch (it changes nothing) |
| **lint** | fix formatting and lint problems |
| **cover** | add tests for the changed lines |
| **ship** | final checks and the pull request text |
| **hunt** | look for bugs |
| **init** | set up a project for keel |

## Commands

| Command | What it does |
|---|---|
| `keel2 start [folder]` | start keel |
| `keel2` | keel in your terminal: KeelBot, flows, gates, live agents and diagrams, with `/` commands, on a full screen that scrolls (also `keel2 tui`; `--inline` without the full screen). Parked: maintained, no new features |
| `keel2 stop` | stop keel |
| `keel2 add <folder> [<folder> …]` | add more projects (each a git repo, or a folder of repos) |
| `keel2 folders` | which project folders keel has |
| `keel2 state [close]` | a state file keel v1 left in the project (it blocks commits): show it, or archive it |
| `keel2 status` | is keel running? |
| `keel2 update` | get the newest version |
| `keel2 doctor` | find problems and say how to fix them |
| `keel2 start --wifi` / `keel2 share tailscale` | use keel from your phone (pair it in Settings › Access) |
| `keel2 muxy hook` / `keel2 muxy workspace` | keel in [Muxy](https://github.com/muxy-app/muxy) (a macOS terminal): questions and flow results as Muxy notifications, a ready workspace ([more](docs/muxy.md)) |
| `keel2 help` | all commands |

**Something wrong?** Run `keel2 doctor`. It tells you what to do.

## On your phone

<p align="center">
  <img src="docs/keel-android.gif" alt="keel's Android app (demo data): the inbox, approving a spec, the flow, a pull request's threads and files, a file's diff with a review thread, and a KeelBot chat with its model picker" width="300">
</p>

Parked: it keeps working, with no new features. The Android app ([android/](android/README.md)) answers keel's questions, follows flows, reviews pull request threads and
chats with KeelBot. Start keel with `keel2 start --wifi` (your Wi-Fi), or share it with `keel2 share tailscale` (https
on your tailnet) or `keel2 share tunnel` (a public https address). Then pair the app in **Settings › Access › Pair a
phone**: scan the QR code. It talks to keel directly; nothing goes through a server of ours.
[More](docs/GUIDE.md#use-keel-from-your-phone)

## In your JetBrains IDE

The keel plugin ([jetbrains/](jetbrains/README.md), IntelliJ IDEA, PyCharm, WebStorm and the other 2024.3+ IDEs)
brings keel into the editor: review threads on the pull request's diff with "Is the reviewer right?", the questions
your flows wait at (a balloon and "keel · N questions" in the status bar), Start a flow from a selection, and KeelBot
with its changed lines marked in the editor. Build it with `cd jetbrains && ./gradlew buildPlugin`, install the zip
(Settings › Plugins › ⚙ › Install Plugin from Disk), then connect in Settings › Tools › keel: keel2 on this computer,
or a pairing code like the phone.

## In VS Code

Parked: it keeps working, with no new features (the JetBrains plugin gets them). The keel extension ([vscode/](vscode/README.md), VS Code 1.90+) has the same features as the JetBrains plugin: your
flows with their live activity (the running agents, their edits, commands and tests), the questions they wait at (a
notification and "◆ keel: 1 question" in the status bar), review threads on the pull request's changed lines in the
normal editors, Start a flow, and KeelBot (Ctrl+Alt+K on a selection). Build it with
`cd vscode && npm ci && npm run package`, install it with `code --install-extension keel-vscode-0.2.0.vsix`, then run
**keel: Connect**: keel2 on this computer, an API key, or a pairing code like the phone. [More](docs/vscode.md)

## More

- [Guide](docs/GUIDE.md): run modes, Tasks and Jira, logins, where keel keeps its files (keel's storage, export, keel v1 layouts), Docker mode,
  MCP (read, write and admin levels), native mode without Docker (`keel2 start --native`), and how to build keel yourself
- [Plugins](docs/GUIDE.md#plugins-and-the-marketplace): keel core, turning plugins on and off, installing and
  publishing a plugin
- **Rules** (Build › Rules): see every rule your agents follow, install rule packs or write your own, and watch them in the Flow's "Rules now"
- [How the parts talk](docs/CONTRACT.md)

## License

MIT, see [LICENSE](LICENSE).
