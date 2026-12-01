// v0.4.1 api calls: the inbox (everything waiting, across projects), notification clean-up and run modes
// (docs/CONTRACT.md, "v0.4.1: inbox, notifications, run modes").

import { del, get, post, type ChoiceInfo, type ClarifyQuestion, type ConnectionTarget, type RulesMode, type RunMode, type ThreadState } from "./api";

/** One thing that waits for a person (GET /api/inbox). */
export type InboxItem = {
  project_id: string;
  project_name: string;
  thread_id: string;
  /** the flow's title */
  flow: string;
  workflow_id: string | null;
  step: string | null;
  /** gate | clarify | fix | budget | usage | dependency */
  kind: string;
  title: string;
  /** cut to ~700 characters; `more` = the Flow page shows the rest */
  detail: string;
  more: boolean;
  /** a flow pause: approve / reject; a Helper command (kind permission): once / always / deny */
  options: ("approve" | "reject" | "once" | "always" | "deny")[];
  choices?: string[] | null;
  /** keel 0.18.13 what each choice means (same order as `choices`); missing from an older engine */
  choice_info?: ChoiceInfo[] | null;
  questions?: ClarifyQuestion[] | null;
  labels?: { approve?: string; reject?: string } | null;
  /** the question's id: sent back with the answer */
  id?: string | null;
  phase?: string | null;
  ac?: string | null;
  run_mode?: RunMode | null;
  /** gates the run mode already approved in this flow, and the last such gate-log line */
  auto_approved?: number;
  last_auto?: string | null;
  since?: string | null;
  /** v0.5.0: a task's item (kind task | jira-manual) instead of a flow's pause; the Tasks plugin's card answers it. */
  task?: InboxTask | null;
  /** v0.6.x: a command that waits for the person's OK (kind permission: KeelBot's, or keel2 mcp's acting tool);
   *  answered with inboxApi.decide. */
  permission?: { id: string; session: string; command: string; path?: string | null; clients?: string[] } | null;
  /** v0.16.0 what the api's own question carries for its card (kind plugin-install: marketplaceApi's InstallRequest);
   *  answered with inboxApi.decide (approve | deny). */
  payload?: Record<string, unknown> | null;
  /** #267 a question about the flow's connection (ThreadState.waiting's same fields) */
  wait?: string | null;
  person_choices?: ("switch" | "move")[] | null;
  targets?: ConnectionTarget[] | null;
  session?: string | null;
  /** the flow's connection in words */
  connection?: string | null;
};
/** v0.16.0: one question for a person, kept by keel's core approvals (GET /api/approvals). */
export type ApprovalStatus = "waiting" | "approved" | "denied" | "expired" | "closed";
export type Approval = {
  id: string;
  project_id: string;
  /** "command" (KeelBot), "plugin" (keel2 mcp's acting tool), or a kind the api asks itself */
  kind: string;
  source: string;
  title: string;
  detail: string;
  payload: Record<string, unknown> | null;
  status: ApprovalStatus;
  decision: string | null;
  why: string | null;
  requested_by: string | null;
  created_at: string;
  decided_at: string | null;
  decided_by: string | null;
};
export type InboxTask = {
  id: string; item_id: number; key: string | null; url: string | null; title: string; status: string; stage: string | null; pr_url: string | null;
  /** 0.18.52 also keel's proposals (start | other | later) and a KeelBot-owned ticket's review comments (reply | address | handle) */
  actions: { id: "confirm" | "send_back" | "done" | "start" | "other" | "later" | "reply" | "address" | "handle" | "pr"; label: string; needs_note: boolean }[];
};
export type InboxView = { items: InboxItem[]; count: number; kinds: string[]; projects: { id: string; name: string; count: number }[] };
export type InboxAnswer = { decision: "approve" | "reject"; why?: string; payload?: Record<string, unknown>; id?: string | null };

const e = encodeURIComponent;
const q = (params: Record<string, string | undefined>) => {
  const s = Object.entries(params).filter(([, v]) => v).map(([k, v]) => `${k}=${e(v!)}`).join("&");
  return s ? `?${s}` : "";
};

export const inboxApi = {
  list: (f: { project?: string; kind?: string } = {}) => get<InboxView>(`/inbox${q(f)}`),
  count: () => get<{ count: number; projects: Record<string, number> }>("/inbox/count"),
  /** The same resume as the Flow page; 409 when the thread now asks something else. */
  act: (tid: string, a: InboxAnswer) => post<ThreadState>(`/inbox/${e(tid)}/act`, a),
  /** From the next gate on. */
  setMode: (tid: string, mode: RunMode) => post<ThreadState>(`/threads/${e(tid)}/mode`, { mode }),
  /** 0.40 the flow's rules mode, from its next agent call. */
  setRules: (tid: string, mode: RulesMode) => post<ThreadState>(`/threads/${e(tid)}/rules`, { mode }),
  deleteNote: (id: string) => del<{ ok: boolean }>(`/notifications/${e(id)}`),
  clearNotes: () => del<{ ok: boolean; count: number }>("/notifications"),
  /** v0.16.0 approvals: waiting ones oldest first; no status = every status, newest first. */
  approvals: (f: { status?: ApprovalStatus; project?: string } = {}) => get<Approval[]>(`/approvals${q(f)}`),
  /** The person's answer to an approval; a command's: once | always (that command, for the rest of the chat) | deny. */
  decide: (id: string, decision: string, why = "") => post<Approval>(`/approvals/${e(id)}/decide`, { decision, why }),
};

/** #226 the MCP clients that asked one card, in words: "Claude Code", "Claude Code and opencode". */
export function mcpClients(clients?: string[] | null): string {
  const names = [...new Set((clients ?? []).filter(Boolean))];
  if (!names.length) return "An MCP client";
  return names.length === 1 ? names[0] : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}
