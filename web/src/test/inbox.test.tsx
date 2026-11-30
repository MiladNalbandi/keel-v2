// v0.4.1: the Inbox (everything waiting, across projects), notification clean-up and run modes.

import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { App } from "../App";
import { RunModeSwitch } from "../components/RunMode";
import { mcpClients, type InboxItem, type InboxView } from "../inboxApi";
import { registerSlot } from "../sdk/registry";
import { SLOTS, type InboxCardItem, type InboxCardProps } from "../sdk/slots";
import { AppProvider } from "../state";
import * as fx from "./fixtures";
import { db, FakeEventSource, server } from "./setup";

const calls = (method: string, path: string) => db.calls.filter((c) => c.method === method && c.path === path);
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();

const items = (): InboxItem[] => [
  { project_id: "ludus-engine", project_name: "ludus-engine", thread_id: "th_7f3a", flow: "Scores for players", workflow_id: "feature",
    step: "ac_gate", kind: "gate", title: "AC gate · AC-002", detail: "RED 4be12d9 · GREEN a81c3f0 · tests 2/2 pass", more: false,
    options: ["approve", "reject"], id: "q-ac2", ac: "AC-002", run_mode: "manual", since: ago(600) },
  { project_id: "platform", project_name: "platform", thread_id: "th_p1", flow: "Fix the tally queue", workflow_id: "fix",
    step: "spec_gate", kind: "clarify", title: "The explorer has 1 question", detail: "1. Who sees it?", more: false, options: ["approve"],
    labels: { approve: "Send my answers" }, id: "q-cl", run_mode: "important", since: ago(300),
    questions: [{ id: "q1", question: "Who sees the queue?", options: [{ label: "admins", recommended: true }, { label: "everyone" }] }] },
  { project_id: "platform", project_name: "platform", thread_id: "th_p2", flow: "Add retries", workflow_id: "change",
    step: "commit", kind: "dependency", title: "Approve new dependency", detail: "pyproject.toml: httpx = \">=0.27\"", more: false,
    options: ["approve", "reject"], labels: { approve: "Allow", reject: "Refuse" }, id: "q-dep", since: ago(60) },
];

function inboxServer(list: InboxItem[]) {
  const state = { list: [...list] };
  server.use(
    http.get("/api/inbox", () => HttpResponse.json({
      items: state.list, count: state.list.length, kinds: [...new Set(state.list.map((i) => i.kind))].sort(),
      projects: [...new Set(state.list.map((i) => i.project_id))].map((id) => ({ id, name: id, count: state.list.filter((i) => i.project_id === id).length })),
    } satisfies InboxView)),
    http.post("/api/inbox/:tid/act", async ({ request, params }) => {
      const body = await request.json();
      db.calls.push({ method: "POST", path: `/api/inbox/${params.tid}/act`, body });
      state.list = state.list.filter((i) => i.thread_id !== params.tid);
      return HttpResponse.json({ thread_id: params.tid, status: "running" });
    }),
  );
  return state;
}

async function openInbox() {
  location.hash = "#/inbox";
  render(<App />);
  return screen.findByRole("heading", { name: "Inbox" });
}

describe("inbox", () => {
  it("is first under All projects (#93), with a live badge for every project's waiting flows", async () => {
    inboxServer(items());
    await openInbox();
    const nav = screen.getByRole("navigation", { name: "Screens" });
    const link = within(nav).getByRole("link", { name: /^Inbox/ });
    expect(link).toHaveAttribute("aria-current", "page");
    expect(within(link).getByTestId("inbox-count")).toHaveTextContent("1");      // fixtures: ludus-engine waits once
    expect(screen.getByText("All projects › Inbox")).toBeInTheDocument();
    // another project starts to wait: the api sends project.changed and the badge follows
    db.projects[1].waiting = 2;
    act(() => FakeEventSource.emit("project.changed", { id: "platform" }));
    await waitFor(() => expect(within(link).getByTestId("inbox-count")).toHaveTextContent("3"));
  });

  it("lists every waiting item across projects and filters by project and kind", async () => {
    const user = userEvent.setup();
    inboxServer(items());
    await openInbox();
    expect(await screen.findAllByTestId("inbox-item")).toHaveLength(3);
    expect(screen.getByText("3 waiting")).toBeInTheDocument();
    const dep = screen.getByRole("article", { name: "Approve new dependency" });
    expect(dep).toHaveTextContent("platform");
    expect(dep).toHaveTextContent("Add retries");
    expect(dep).toHaveTextContent("new dependency");
    expect(screen.getByRole("article", { name: "The explorer has 1 question" })).toHaveTextContent("Important only");

    await user.selectOptions(screen.getByLabelText("In project"), "platform");
    expect(screen.getAllByTestId("inbox-item")).toHaveLength(2);
    expect(screen.getByText("2 of 3 waiting")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Kind"), "dependency");
    expect(screen.getAllByTestId("inbox-item")).toHaveLength(1);
    await user.selectOptions(screen.getByLabelText("In project"), "ludus-engine");
    expect(screen.queryAllByTestId("inbox-item")).toHaveLength(0);
    expect(screen.getByText("Nothing is waiting for you")).toBeInTheDocument();
  });

  it("acts inline: approve, send back with a reason, answer questions, allow a dependency", async () => {
    const user = userEvent.setup();
    inboxServer(items());
    await openInbox();
    const gate = await screen.findByRole("article", { name: "AC gate · AC-002" });
    // send back needs a reason first
    await user.click(within(gate).getByRole("button", { name: "Send back" }));
    expect(calls("POST", "/api/inbox/th_7f3a/act")).toHaveLength(0);
    const why = within(gate).getByLabelText("Why (needed to send back)");
    await waitFor(() => expect(why).toHaveFocus());
    await user.type(why, "check the error text too");
    await user.click(within(gate).getByRole("button", { name: "Send back" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_7f3a/act")[0]?.body)
      .toEqual({ decision: "reject", why: "check the error text too", id: "q-ac2" }));
    await waitFor(() => expect(screen.queryByRole("article", { name: "AC gate · AC-002" })).not.toBeInTheDocument());

    const ask = screen.getByRole("article", { name: "The explorer has 1 question" });
    await user.click(within(ask).getByRole("radio", { name: /everyone/ }));
    await user.click(within(ask).getByRole("button", { name: "Send my answers" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_p1/act")[0]?.body)
      .toEqual({ decision: "approve", id: "q-cl", payload: { answers: { q1: "everyone" } } }));

    const dep = await screen.findByRole("article", { name: "Approve new dependency" });
    await user.click(within(dep).getByRole("button", { name: "Allow" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_p2/act")[0]?.body).toEqual({ decision: "approve", id: "q-dep" }));
    expect(await screen.findByText("Nothing is waiting for you")).toBeInTheDocument();
  });

  it("shows a refused answer (the question changed) and opens the flow in its project", async () => {
    const user = userEvent.setup();
    inboxServer(items());
    server.use(http.post("/api/inbox/th_p2/act", () =>
      HttpResponse.json({ error: "This flow now asks something else", hint: "Reload the inbox and read the new question first." }, { status: 409 })));
    await openInbox();
    const dep = await screen.findByRole("article", { name: "Approve new dependency" });
    await user.click(within(dep).getByRole("button", { name: "Refuse" }));
    expect(await within(dep).findByRole("alert")).toHaveTextContent("This flow now asks something else");
    await user.click(within(dep).getByRole("button", { name: /Open flow Add retries in platform/ }));
    await waitFor(() => expect(location.hash).toBe("#/flow"));
    expect(localStorage.getItem("keel2.project")).toBe("platform");
  });

  it("says when nothing waits", async () => {
    inboxServer([]);
    await openInbox();
    expect(await screen.findByText("Nothing is waiting for you")).toBeInTheDocument();
  });

  it("shows an item of a part's own kind with the card that part put in inbox.card, and its kind's label", async () => {
    const user = userEvent.setup();
    const demo: InboxItem = { project_id: "platform", project_name: "platform", thread_id: "", flow: "Demo", workflow_id: null, step: null,
      kind: "demo-ask", title: "The demo part asks", detail: "", more: false, options: [], id: "demo-1", since: ago(30) };
    const state = inboxServer([...items(), demo]);
    const off = registerSlot<InboxCardItem>(SLOTS.inboxCard, {
      id: "demo", kinds: { "demo-ask": "demo question" },
      component: ({ item, cardKey, kindLabel, onDone }: InboxCardProps) => (
        <article aria-label={item.title} data-testid="inbox-item" data-key={cardKey} tabIndex={-1}>
          <span>{kindLabel}</span>
          <button type="button" onClick={() => { state.list = state.list.filter((i) => i.id !== item.id); void onDone("demo answered"); }}>Answer demo</button>
        </article>
      ),
    });
    try {
      await openInbox();
      const card = await screen.findByRole("article", { name: "The demo part asks" });
      expect(card).toHaveTextContent("demo question");
      expect(within(screen.getByLabelText("Kind")).getByRole("option", { name: "demo question (1)" })).toBeInTheDocument();
      expect(screen.getAllByTestId("inbox-item")).toHaveLength(4);
      await user.click(within(card).getByRole("button", { name: "Answer demo" }));
      expect(await screen.findByText("demo answered")).toBeInTheDocument();
      await waitFor(() => expect(screen.queryByRole("article", { name: "The demo part asks" })).toBeNull());
    } finally {
      off();
    }
  });
});

const permissionItem = (over: Partial<InboxItem> = {}): InboxItem => ({
  project_id: "ludus-engine", project_name: "ludus-engine", thread_id: "h_9", flow: "Raise the limit", workflow_id: null,
  step: "permission", kind: "permission", title: "KeelBot asks to run a command", detail: "rm -rf build", more: false,
  options: ["once", "always", "deny"], id: "q_7", since: ago(20),
  permission: { id: "q_7", session: "h_9", command: "rm -rf build", path: null }, ...over,
});

/** v0.16.0: the Inbox answers a command through keel's core approvals (POST /api/approvals/{id}/decide). */
function decideServer(state: { list: InboxItem[] }) {
  server.use(http.post("/api/approvals/:id/decide", async ({ request, params }) => {
    const body = (await request.json()) as { decision: string; why: string };
    db.calls.push({ method: "POST", path: `/api/approvals/${params.id}/decide`, body });
    state.list = state.list.filter((i) => i.id !== params.id);
    return HttpResponse.json({ id: params.id, status: body.decision === "deny" ? "denied" : "approved", decision: body.decision, why: body.why });
  }));
}

describe("0.18.13 named choices in the Inbox", () => {
  const stuck = (x: Partial<InboxItem> = {}): InboxItem => ({ project_id: "ludus-engine", project_name: "ludus-engine", thread_id: "th_7f3a",
    flow: "Scores for players", workflow_id: "feature", step: "verify_green", kind: "fix", title: "AC-002 is stuck at verify_green",
    detail: "failed 3 times", more: false, options: ["approve", "reject"], choices: ["retry", "skip", "stop"], id: "q-stuck", ...x });

  it("with choice_info: the choice cards, and the answer is the choice picked (not a plain approve = the first one)", async () => {
    const user = userEvent.setup();
    inboxServer([stuck({ choice_info: [
      { name: "retry", label: "Try again", description: "one more round", why: "optional", default: true },
      { name: "skip", label: "Skip it for now", description: "AC-002 goes to the end", why: "required", default: false },
      { name: "stop", label: "Stop the flow", description: "the commits stay", why: "none", default: false }] })]);
    await openInbox();
    const card = await screen.findByRole("article", { name: "AC-002 is stuck at verify_green" });
    expect(within(card).queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();      // not the old approve / reject pair
    expect(within(card).queryByRole("button", { name: "Stop the flow" })).not.toBeInTheDocument();
    expect(within(card).getByRole("radio", { name: /Try again/ })).toHaveTextContent("default");
    await user.click(within(card).getByRole("radio", { name: /Stop the flow/ }));
    await user.click(within(card).getByRole("button", { name: "Send: Stop the flow" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_7f3a/act")[0]?.body).toEqual({ decision: "approve", id: "q-stuck", payload: { choice: "stop" } }));
  });

  it("with choice_info: a choice that needs a reason is refused until it has one", async () => {
    const user = userEvent.setup();
    inboxServer([stuck({ choice_info: [
      { name: "retry", label: "Try again", description: "", why: "none", default: true },
      { name: "skip", label: "Skip it for now", description: "", why: "required", default: false }] })]);
    await openInbox();
    const card = await screen.findByRole("article", { name: "AC-002 is stuck at verify_green" });
    await user.click(within(card).getByRole("radio", { name: /Skip it for now/ }));
    await user.click(within(card).getByRole("button", { name: "Send: Skip it for now" }));
    expect(within(card).getByRole("alert")).toHaveTextContent("“Skip it for now” needs a reason");
    expect(calls("POST", "/api/inbox/th_7f3a/act")).toHaveLength(0);
    await user.type(within(card).getByLabelText("Why (needed for “Skip it for now”)"), "blocked by AC-003");
    await user.click(within(card).getByRole("button", { name: "Send: Skip it for now" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_7f3a/act")[0]?.body).toEqual(
      { decision: "approve", id: "q-stuck", why: "blocked by AC-003", payload: { choice: "skip" } }));
  });

  it("an older engine (no choice_info): a fix with choices shows its choice buttons, not Try again / Stop", async () => {
    const user = userEvent.setup();
    inboxServer([stuck()]);
    await openInbox();
    const card = await screen.findByRole("article", { name: "AC-002 is stuck at verify_green" });
    expect(within(card).queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: "skip" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_7f3a/act")[0]?.body).toEqual({ decision: "approve", id: "q-stuck", payload: { choice: "skip" } }));
  });

  it("#116 a step that crashed: \"step failed\" and keel's choices Retry the step / Stop the flow, no reason needed", async () => {
    const user = userEvent.setup();
    inboxServer([stuck({ kind: "crash", step: "commit", title: "commit failed", id: "q-crash", choices: ["retry", "stop"], choice_info: [
      { name: "retry", label: "Retry the step", description: "run this step again (after you fixed what the message says)", why: "none", default: false },
      { name: "stop", label: "Stop the flow", description: "end the flow here; its commits so far stay", why: "optional", default: false }] })]);
    await openInbox();
    const card = await screen.findByRole("article", { name: "commit failed" });
    expect(card).toHaveTextContent("step failed");
    expect(within(card).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Send back" })).not.toBeInTheDocument();
    await user.click(within(card).getByRole("radio", { name: /Stop the flow/ }));
    await user.click(within(card).getByRole("button", { name: "Send: Stop the flow" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_7f3a/act")[0]?.body).toEqual({ decision: "approve", id: "q-crash", payload: { choice: "stop" } }));
  });

  it("an escalation: keeping the change flow needs a reason (the engine refuses it without)", async () => {
    const user = userEvent.setup();
    inboxServer([stuck({ kind: "gate", title: "Escalate to a feature flow?", choices: null, step: "commit", id: "q-esc" })]);
    await openInbox();
    const card = await screen.findByRole("article", { name: "Escalate to a feature flow?" });
    expect(within(card).getByRole("button", { name: "Yes, switch to a feature flow" })).toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: "No, keep the change flow" }));
    expect(calls("POST", "/api/inbox/th_7f3a/act")).toHaveLength(0);
    await user.type(await within(card).findByLabelText("Why (needed to keep the change flow)"), "a rename only");
    await user.click(within(card).getByRole("button", { name: "No, keep the change flow" }));
    await waitFor(() => expect(calls("POST", "/api/inbox/th_7f3a/act")[0]?.body).toEqual({ decision: "reject", id: "q-esc", why: "a rename only" }));
  });
});

describe("KeelBot's commands in the Inbox", () => {
  it("a command that waits for an OK is a card: Deny with a reason answers KeelBot", async () => {
    const user = userEvent.setup();
    const state = inboxServer([permissionItem()]);
    decideServer(state);
    await openInbox();
    const card = (await screen.findAllByTestId("inbox-item"))[0];
    expect(within(card).getByText("may it run?")).toBeInTheDocument();
    expect(within(card).getByText("rm -rf build")).toBeInTheDocument();
    expect(within(card).getByText(/KeelBot · Raise the limit/)).toBeInTheDocument();
    await user.type(within(card).getByLabelText(/Why not/), "keep the build folder");
    await user.click(within(card).getByRole("button", { name: "Deny" }));
    await waitFor(() => expect(calls("POST", "/api/approvals/q_7/decide")[0]?.body)
      .toEqual({ decision: "deny", why: "keep the build folder" }));
    expect(calls("POST", "/api/projects/ludus-engine/helper/permissions/q_7")).toHaveLength(0);
    expect(await screen.findByText("Refused: KeelBot will not run it.")).toBeInTheDocument();
  });

  it("Always for this command and Allow once answer through approvals too", async () => {
    const user = userEvent.setup();
    const state = inboxServer([permissionItem(), permissionItem({ id: "q_8", thread_id: "mcp", flow: "Claude Code: push?",
      title: "Claude Code: push the branch?", detail: "push the branch", since: ago(10),
      permission: { id: "q_8", session: "mcp", command: "push the branch", path: null, clients: ["Claude Code"] } })]);
    decideServer(state);
    await openInbox();
    const keelbot = await screen.findByRole("article", { name: "KeelBot asks to run a command" });
    await user.click(within(keelbot).getByRole("button", { name: "Always for this command" }));
    await waitFor(() => expect(calls("POST", "/api/approvals/q_7/decide")[0]?.body).toEqual({ decision: "always", why: "" }));
    expect(await screen.findByText("Allowed: KeelBot runs it now.")).toBeInTheDocument();
    // keel2 mcp's acting tool: one Allow, no Always, no KeelBot chat to open
    const claude = await screen.findByRole("article", { name: "Claude Code: push the branch?" });
    expect(within(claude).queryByRole("button", { name: "Always for this command" })).toBeNull();
    await user.click(within(claude).getByRole("button", { name: "Allow" }));
    await waitFor(() => expect(calls("POST", "/api/approvals/q_8/decide")[0]?.body).toEqual({ decision: "once", why: "" }));
    expect(await screen.findByText("Allowed once: Claude Code runs it at its next call.")).toBeInTheDocument();
  });

  it("#226 an MCP card names every client that asked it", async () => {
    inboxServer([permissionItem({ id: "q_9", thread_id: "mcp", flow: "x", title: "Claude Code and opencode want to push the branch (project shop)",
      detail: "git push feat/x", since: ago(5),
      permission: { id: "q_9", session: "mcp", command: "git push feat/x", path: null, clients: ["Claude Code", "opencode", "Claude Code"] } })]);
    await openInbox();
    const card = await screen.findByRole("article", { name: "Claude Code and opencode want to push the branch (project shop)" });
    expect(within(card).getByText(/Claude Code and opencode \(keel MCP\)/)).toBeInTheDocument();
    expect(mcpClients([])).toBe("An MCP client");
  });

  const stackItem = (over: Partial<InboxItem> = {}): InboxItem => ({
    project_id: "ludus-engine", project_name: "ludus-engine", thread_id: "p_s1", flow: "stack-setup", workflow_id: null,
    step: "approval", kind: "stack-setup", title: "Run the setup commands of stack node?",
    detail: "install system packages (as root):\n  nodejs", more: false, options: ["once", "always", "deny"], id: "p_s1", since: ago(30),
    payload: { command: "install system packages (as root):\n  nodejs\nrun once, as keel's user:\n  npm ci",
      warning: "These commands come from this project's own .keel/stacks. Allow them only if you trust the project." }, ...over,
  });

  it("a stack's setup commands show as code with the warning, and Approve once answers the engine", async () => {
    const user = userEvent.setup();
    const state = inboxServer([stackItem()]);
    decideServer(state);
    await openInbox();
    const card = await screen.findByRole("article", { name: "Run the setup commands of stack node?" });
    expect(within(card).getByText("stack setup")).toBeInTheDocument();
    expect(within(card).getByText(/install system packages \(as root\)/)).toBeInTheDocument();
    expect(within(card).getByText(/npm ci/).tagName).toBe("PRE");
    expect(within(card).getByRole("note")).toHaveTextContent("Allow them only if you trust the project.");
    expect(within(card).getByRole("button", { name: "Always for these commands" })).toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: "Approve once" }));
    await waitFor(() => expect(calls("POST", "/api/approvals/p_s1/decide")[0]?.body).toEqual({ decision: "once", why: "" }));
    expect(await screen.findByText("Approved: the setup commands run now.")).toBeInTheDocument();
  });

  it("Deny on a stack's setup card refuses the commands", async () => {
    const user = userEvent.setup();
    const state = inboxServer([stackItem()]);
    decideServer(state);
    await openInbox();
    const card = await screen.findByRole("article", { name: "Run the setup commands of stack node?" });
    await user.click(within(card).getByRole("button", { name: "Deny" }));
    await waitFor(() => expect(calls("POST", "/api/approvals/p_s1/decide")[0]?.body)
      .toEqual({ decision: "deny", why: "The person said no to these setup commands." }));
    expect(await screen.findByText("Refused: the setup commands will not run.")).toBeInTheDocument();
  });

  it("an approval event on the generic channel reloads the Inbox", async () => {
    const state = inboxServer([]);
    await openInbox();
    expect(await screen.findByText("Nothing is waiting for you")).toBeInTheDocument();
    state.list = [permissionItem()];
    act(() => FakeEventSource.emit("engine", { type: "approval.asked", thread_id: "h_9", project_id: "ludus-engine",
      at: new Date().toISOString(), step: "approval", data: { id: "q_7", kind: "command", command: "rm -rf build" } }));
    expect(await screen.findByRole("article", { name: "KeelBot asks to run a command" })).toBeInTheDocument();
  });
});

describe("auto-approved info and the Flow page switch", () => {
  it("the Flow page's bar has the run mode switch next to Stop, and the gate card says what keel approved", async () => {
    const user = userEvent.setup();
    server.use(http.post("/api/threads/:tid/mode", async ({ request, params }) => {
      const body = await request.json();
      db.calls.push({ method: "POST", path: `/api/threads/${params.tid}/mode`, body });
      return HttpResponse.json({ ...db.flows["ludus-engine"].thread, run_mode: (body as { mode: string }).mode });
    }));
    const t = db.flows["ludus-engine"].thread!;
    db.flows["ludus-engine"].thread = { ...t, run_mode: "auto",
      gate_log: ["gate spec_gate approve: auto-approved (mode auto)", "ac AC-001 approve: auto-approved (mode auto)"] };
    render(<App />);
    const bar = await screen.findByRole("region", { name: "This flow" });
    const sel = within(bar).getByLabelText("Run mode");
    expect(sel).toHaveValue("auto");
    expect(within(bar).getByRole("button", { name: "Stop flow" })).toBeInTheDocument();
    const gate = screen.getByRole("region", { name: "Gate waits for you" });
    const note = within(gate).getByTestId("run-mode-note");
    expect(note).toHaveTextContent("keel approved 2 gates by itself in this flow");
    expect(note).toHaveTextContent("ac AC-001 approve: auto-approved (mode auto)");
    expect(note).toHaveTextContent("Stops when keel cannot decide");
    await user.selectOptions(sel, "manual");
    await waitFor(() => expect(calls("POST", "/api/threads/th_7f3a/mode")[0]?.body).toEqual({ mode: "manual" }));
  });

  it("an inbox item says the same: the run mode, what keel approved, why this one waits", async () => {
    const list = items();
    list[1] = { ...list[1], auto_approved: 1, last_auto: "ac AC-1 approve: auto-approved (mode important)" };
    list[2] = { ...list[2], run_mode: "auto" };
    inboxServer(list);
    await openInbox();
    const ask = await screen.findByRole("article", { name: "The explorer has 1 question" });
    expect(within(ask).getByTestId("run-mode-note")).toHaveTextContent("Important only keel approved 1 gate by itself in this flow");
    const dep = screen.getByRole("article", { name: "Approve new dependency" });
    expect(within(dep).getByTestId("run-mode-note")).toHaveTextContent("Auto Still stops here");
    expect(within(screen.getByRole("article", { name: "AC gate · AC-002" })).queryByTestId("run-mode-note")).toBeNull();   // manual
  });
});

describe("notification clean-up", () => {
  function cleanupServer() {
    server.use(
      http.delete("/api/notifications/:id", async ({ params }) => {
        db.calls.push({ method: "DELETE", path: `/api/notifications/${params.id}`, body: null });
        return HttpResponse.json({ ok: true });
      }),
      http.delete("/api/notifications", () => {
        db.calls.push({ method: "DELETE", path: "/api/notifications", body: null });
        return HttpResponse.json({ ok: true, count: 2 });
      }),
    );
  }

  it("marks one read, deletes one, and clears all after a confirm", async () => {
    const user = userEvent.setup();
    cleanupServer();
    render(<App />);
    await user.click(await screen.findByRole("button", { name: /Notifications, 1 unread/ }));
    const list = await screen.findByRole("list", { name: "Notifications" });
    await user.click(within(list).getByRole("button", { name: "Mark read: AC gate waits for you" }));
    expect(screen.queryByTestId("unread")).not.toBeInTheDocument();
    expect(calls("POST", "/api/notifications/n1/read")).toHaveLength(1);
    await user.click(within(list).getByRole("button", { name: "Delete: Lit-Check finished" }));
    expect(within(list).queryByText("Lit-Check finished")).not.toBeInTheDocument();
    expect(calls("DELETE", "/api/notifications/n2")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Clear all" }));
    expect(calls("DELETE", "/api/notifications")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Yes, clear all" }));
    expect(await screen.findByText("Nothing yet.")).toBeInTheDocument();
    expect(calls("DELETE", "/api/notifications")).toHaveLength(1);
  });

  it("a gate decided anywhere marks its notification decided and read", async () => {
    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByTestId("unread")).toHaveTextContent("1"));
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0));
    act(() => FakeEventSource.emit("notification.done", { thread_id: "th_7f3a", ids: ["n1"], read: true }));
    await waitFor(() => expect(screen.queryByTestId("unread")).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Notifications" }));
    const list = await screen.findByRole("list", { name: "Notifications" });
    expect(within(list).getByText("✓ decided")).toBeInTheDocument();
  });
});

describe("run modes", () => {
  it("Start a flow offers the modes with one line each and sends the one picked", async () => {
    const user = userEvent.setup();
    localStorage.setItem("keel2.project", "yegi");
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Start a flow" }));
    const dlg = await screen.findByRole("dialog", { name: "Start a flow" });
    const group = within(dlg).getByRole("group", { name: "Run mode" });
    expect(within(group).getByRole("radio", { name: /Manual/ })).toBeChecked();
    expect(group).toHaveTextContent("Approves every gate keel can decide");
    expect(group).toHaveTextContent("cannot edit, write or commit anything");
    await user.type(within(dlg).getByLabelText("What to build"), "Rank next to top 10");
    await user.click(within(group).getByRole("radio", { name: /Auto/ }));
    await user.click(within(dlg).getByRole("button", { name: "Start flow" }));
    await waitFor(() => expect(calls("POST", "/api/projects/yegi/flows")[0]?.body).toMatchObject({ run_mode: "auto" }));
  });

  it("0.18.28 a mode picked before the project's settings arrive stays the one sent (the flow ran in auto)", async () => {
    const user = userEvent.setup();
    localStorage.setItem("keel2.project", "yegi");
    db.overrides["yegi"] = { ...db.overrides["yegi"], run_mode: "auto" };
    let release: () => void = () => undefined;
    const late = new Promise<void>((r) => { release = r; });
    server.use(http.get("/api/projects/yegi/settings", async () => {
      await late;
      return HttpResponse.json(fx.projectSettings(db.overrides["yegi"] ?? {}));
    }));
    render(<App />);
    await user.click(await screen.findByRole("button", { name: "Start a flow" }));
    const dlg = await screen.findByRole("dialog", { name: "Start a flow" });
    const group = within(dlg).getByRole("group", { name: "Run mode" });
    await user.click(within(group).getByRole("radio", { name: /Important only/ }));
    await act(async () => { release(); await late; });
    await waitFor(() => expect(within(dlg).getByText(/The project default is auto/)).toBeInTheDocument());
    expect(within(group).getByRole("radio", { name: /Important only/ })).toBeChecked();
    await user.type(within(dlg).getByLabelText("What to build"), "ETA from the webhook");
    await user.click(within(dlg).getByRole("button", { name: "Start flow" }));
    await waitFor(() => expect(calls("POST", "/api/projects/yegi/flows")[0]?.body).toMatchObject({ run_mode: "important" }));
  });

  it("the project default comes from Settings", async () => {
    const user = userEvent.setup();
    db.overrides["ludus-engine"] = { ...db.overrides["ludus-engine"], run_mode: "important" };
    location.hash = "#/settings/general/ludus-engine";
    render(<App />);
    const sel = await screen.findByRole("group", { name: "Run mode (new flows)" });
    expect(within(sel).getByRole("button", { name: "Important only" })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(sel).getByRole("button", { name: "Read-only" }));
    await waitFor(() => expect(calls("PUT", "/api/projects/ludus-engine/settings").at(-1)?.body).toEqual({ run_mode: "readonly" }));
  });

  it("<RunModeSwitch/> changes a running flow's mode from the next gate on", async () => {
    const user = userEvent.setup();
    server.use(http.post("/api/threads/:tid/mode", async ({ request, params }) => {
      const body = await request.json();
      db.calls.push({ method: "POST", path: `/api/threads/${params.tid}/mode`, body });
      return HttpResponse.json({ thread_id: params.tid, status: "waiting", run_mode: (body as { mode: string }).mode });
    }));
    const seen: string[] = [];
    render(<AppProvider><RunModeSwitch pid="ludus-engine" threadId="th_7f3a" mode="manual" onChange={(t) => seen.push(t.run_mode ?? "")} /></AppProvider>);
    const sel = screen.getByLabelText("Run mode");
    expect(sel).toHaveValue("manual");
    expect(screen.getByText(/Stops at every gate\. Changes count from the next gate\./)).toBeInTheDocument();
    await user.selectOptions(sel, "auto");
    await waitFor(() => expect(calls("POST", "/api/threads/th_7f3a/mode")[0]?.body).toEqual({ mode: "auto" }));
    await waitFor(() => expect(seen).toEqual(["auto"]));
    expect(await screen.findByRole("status")).toHaveTextContent("Run mode: Auto, from the next gate on.");
  });
});
