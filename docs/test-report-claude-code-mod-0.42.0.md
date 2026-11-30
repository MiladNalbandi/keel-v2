# keel's Claude Code mod (keel 0.42.0): tested against a running keel, with real screenshots

Tested 30 Nov 2026 for [#279](https://github.com/MiladNalbandi/keel-v2/issues/279). The 0.42.0 release notes said the mod
was not tested against a full running keel yet. This is that test. Everything below is **keel 0.42.0 as released**: the
mod was installed from the marketplace, no change of mine was loaded.

The question for every feature (keel's goal): **does it help an agent work better and faster, alone and next to other
agents?** keel is a tool an agent connects to; it is not there to manage agents.

## Summary

- **The mod works against a full running keel.** Install, brief, status line, band, pane, Approve, `/keel`, keel-gate
  (T3 refused, T2 asks, `.env` refused) and the History lines all did what the README says, in a real Claude Code 2.1.327
  session.
- **keel-gate is cheap**: a check takes **about 25 ms** (direct MCP calls of `keel_gate_check`, 30 calls: median 21 ms, max
  32 ms; a second measurement by the reviewer gave medians of 24–28 ms; the first call of a cold keel can take about
  140 ms). That adds nothing a person or the model would notice. Starting the mod's MCP server takes about 1 s once per
  session.
- **For several agents**: three non-interactive (`claude -p`) Claude Code sessions on one project at the same time were all
  judged and all recorded in History (a test command allowed, `DROP TABLE` and `.env` refused), with no error.
- **4 bugs filed** ([#281](https://github.com/MiladNalbandi/keel-v2/issues/281),
  [#282](https://github.com/MiladNalbandi/keel-v2/issues/282), [#283](https://github.com/MiladNalbandi/keel-v2/issues/283),
  [#285](https://github.com/MiladNalbandi/keel-v2/issues/285)): wording, the pane, and two History labels.
- **What this test does not show** is listed at the end (a real model, the desktop surface, keel stopped in an interactive
  session, two sessions typing at once).

## How it was tested

- keel **0.42.0 from the release tarball**, native mode, own throw-away `KEEL2_HOME` and port, `KEEL_FAKE=1`. Project `shop`
  (a small git repo with three flows waiting). Milad's own keel was not touched.
- **Claude Code 2.1.327**, a real interactive session in a pseudo-terminal (150 × 40), the screen read with a terminal
  emulator and drawn to PNG in Chromium. These are the real screens, not drawn mock-ups. Each screenshot is its own fresh
  session.
- The mod **installed the documented way** (`claude plugin marketplace add MiladNalbandi/keel-v2`,
  `claude plugin install keel --marketplace MiladNalbandi/keel-v2`) and used from there. The test session had no other
  plugin that could refuse a call, so a refusal on the screenshots is keel's.
- **Model**: this box has no Claude login for a second session, so the model was a **scripted stand-in for the Anthropic API**
  (`ANTHROPIC_BASE_URL`). It makes exactly the tool calls a check needs. Claude Code, the mod, keel's MCP server, keel-gate
  and the History are all real. What this does **not** show: how a real model reacts to a refusal.
- The web part (History) in a real Chromium at 1360 px and 390 px, console errors recorded: none.

## What works

| Part | Result |
|---|---|
| Install from the marketplace | ✔ |
| The mod starts `keel2 mcp --write`, finds the project from the folder | ✔ (about 1 s at session start) |
| **Brief** in the system prompt, once at the start (read in the request the model got) | ✔ |
| **Status line** `keel: shop · Normal · 1 running · ⚑ 3 wait` | ✔ (Claude Code puts a `⚠` before plugin status text) |
| **Band** when something waits: title, `Open keel`, `Hide`; `Hide` hides it | ✔ (`Open keel` shows nothing in a terminal with no browser) |
| **keel pane**: project, rules, waits, flows, link; refreshes by itself every 15 s | ✔ (saw new waits appear with no `/keel refresh`) |
| **Approve** in the pane (a mouse press on a plain gate, `AC gate · AC-1`): the flow went on | ✔; the spec gates correctly say "Answer it in keel" |
| `/keel`, `/keel status`, `/keel brief`, `/keel refresh` | ✔ |
| `/keel start quick …` | ✘ on a keel with no model key: see "Bugs" |
| keel-gate **T3**: `sqlite3 … 'DROP TABLE orders'` refused with keel's reason | ✔ |
| keel-gate **T2**: `git push origin main` asks, with keel's reason | ✔ |
| keel-gate **secret**: reading `.env` refused | ✔ |
| keel-gate lets a normal call (`echo`, tests) through | ✔ |
| The model cannot call `keel_approve_gate` (refused: only the person answers) | ✔ |
| **History**: every judged call is a line, grouped under "Claude Code" (allowed, asked, blocked), chain intact | ✔ desktop and phone, no console errors |
| Three sessions at once on one project | ✔ all judged, all in History |
| keel stopped (non-interactive sessions): `on` lets Claude Code decide, `strict` refuses changes and not reads | ✔ as written |

## Screenshots

All in [docs/claude-code](claude-code/) and in the [mod's README](../clients/claude-code/README.md#what-it-looks-like).

1. [The session's brief](claude-code/01-session-brief.png)
2. [Status line, band and pane with Approve](claude-code/02-status-line-band-pane.png)
3. [/keel status](claude-code/03-keel-status.png)
4. [T3 refused](claude-code/04-keel-gate-t3-drop.png)
5. [T2 asks](claude-code/05-keel-gate-t2-push-asks.png)
6. [.env read refused](claude-code/06-keel-gate-env-read.png)
7. [After Approve](claude-code/07-pane-after-approve.png)
8. [History, desktop](claude-code/08-history-claude-code-desktop.png), 9. [History, phone](claude-code/09-history-claude-code-phone.png)

The History screenshots show the calls of screenshots 4–6.

## Judged by keel's goal

- **Smarter**: the brief gives the agent the project, the rules and who answers keel's gates, with no tool call and no
  change during the session, so the prompt cache holds. The pane and `/keel status` give the *person* what waits, next
  to the chat they already use.
- **More efficient**: keel-gate stops the calls that would cost the most to undo (T3), asks for the hard-to-undo ones (T2)
  and keeps secrets out of the conversation, for about 25 ms a call. The model is told once that a refusal is final, so it does
  not burn tokens trying another way (the brief and every refusal say so; with a real model this still has to be seen).
- **Next to other agents**: several sessions share one keel; each call is a History line under the client's name, so the
  person sees all of them in one place.
- **Not management**: the model cannot answer keel's gates, and keel runs nothing in the session; it only answers
  `keel_gate_check`.

## Bugs (each has its own issue)

- [#281](https://github.com/MiladNalbandi/keel-v2/issues/281) `/keel` messages say `keel: keel: …`, and `/keel start` on a keel with no model key shows the raw `POST …: 409` text and a hint (`allow_fake=true`) the person cannot use.
- [#282](https://github.com/MiladNalbandi/keel-v2/issues/282) the pane lists several waits with the same title (`spec approval` three times on screenshot 2) and no flow name.
- [#283](https://github.com/MiladNalbandi/keel-v2/issues/283) History tags Claude Code lines "Safety only" (what the README promises for calls outside flows) while the pane, status line and brief say Normal and nothing says the two fit together.
- [#285](https://github.com/MiladNalbandi/keel-v2/issues/285) History tags a refused `.env` read "T3 cannot be undone".

## Notes (not bugs)

- The task asked for a "Claude Code **filter**" in History. There is none: Claude Code lines are a group headed "Claude Code"
  (the filters are search, Decision, Tier, Kind). The screenshots search for "Claude Code".
- Installing prints "2 userConfig options not yet set" although both have defaults.
- The brief is fixed for the session by design, so `/keel brief` can say "0 waiting" while the pane shows more.
- The first flow of a project runs in the project folder, so the pane's header shows that flow's branch.
- With keel stopped, `guard: on` and `guard: strict` still let reads through (strict only refuses changes), as the README
  says; a read of a secret file is then not checked.

## Not tested, and why

- **A real model** (no second Claude login on the test box): how it reacts to a refusal and whether it really stops
  retrying.
- **Two sessions typing at the same time**: the three sessions above ran one command each, in parallel.
- **keel stopped in an interactive session**: only non-interactive sessions were run with keel stopped.
- **The desktop app and VS Code surfaces**: only the terminal surface.
- **A flow started with `/keel start`** on a keel with a real model (it is refused on the fake model, #281).

## keel's knowledge

The mod's facts (what it is, how to install, what it shows, keel-gate's T2/T3/secret rules, settings and limits) are in
[docs/claude-code/keel-knowledge.json](claude-code/keel-knowledge.json). `apply-keel-knowledge.py` puts them into a
project's keel memory (keel's own database, nothing written into the project folder); agents read them with
`keel_knowledge`. Checked on the test keel: all five facts come back from the MCP tool, and the project folder stayed clean.
