// keel's Claude Code mod: the plain parts (no `$`), so tests read them directly.

import type { KeelVerdict, KeelView, KeelWaiting } from '../types'

/** The tools keel-gate judges: a shell command, a file edit, a file read or search. */
export const JUDGED = ['Bash', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'Read', 'Grep', 'Glob', 'LS'] as const
export const READS: ReadonlySet<string> = new Set(['Read', 'Grep', 'Glob', 'LS'])
const JUDGED_SET: ReadonlySet<string> = new Set(JUDGED)

export function isJudged(tool: string): boolean {
  return JUDGED_SET.has(tool)
}

/** keel's tools that answer a gate or the Inbox: only the person answers those (the pane's buttons, keel's page). */
export const PERSON_ONLY = /^mcp__.+__keel_(approve_gate|answer|edit_gate|reject_with_document)$/
/** The tools keel serves this mod, not the model. */
export const MOD_ONLY = /^mcp__.+__keel_(client_view|gate_check)$/

export const POLL_MS = 15_000
export const CHECK_MS = 5_000

export type GuardMode = 'on' | 'strict' | 'off'

type Block = { type: string; text?: string }

/** The text of an MCP result's text blocks. */
export function textOf(result: { content?: readonly Block[] } | null | undefined): string {
  return (result?.content ?? [])
    .filter(b => b.type === 'text' && typeof b.text === 'string')
    .map(b => b.text)
    .join('\n')
}

/** The JSON in a tool's text; a server that wraps a text answer as {"result": "<text>"} is read through. */
function json(text: string): unknown {
  try {
    const v: unknown = JSON.parse(text)
    if (v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 1 && 'result' in v) {
      const inner = (v as { result: unknown }).result
      return typeof inner === 'string' ? JSON.parse(inner) : inner
    }
    return v
  } catch {
    return null
  }
}

/** keel_client_view's JSON, or null (keel's own error text: "keel: …"). */
export function parseView(text: string): KeelView | null {
  const v = json(text) as KeelView | null
  if (!v || typeof v !== 'object' || !('project' in v)) return null
  return {
    ...v,
    rules_mode: v.rules_mode === 'safety-only' ? 'safety-only' : 'normal',
    flows: Array.isArray(v.flows) ? v.flows : [],
    waiting: Array.isArray(v.waiting) ? v.waiting : [],
    waiting_total: Number(v.waiting_total) || 0,
    brief: typeof v.brief === 'string' ? v.brief : '',
  }
}

/** keel_gate_check's JSON; anything else is an error (keel said no verdict). */
export function parseVerdict(text: string): KeelVerdict {
  const v = json(text) as KeelVerdict | null
  if (v && ['allow', 'ask', 'deny', 'error'].includes(v.decision)) return v
  return { decision: 'error', reason: text.slice(0, 300) || 'keel gave no verdict.' }
}

export function ruleWords(mode: KeelView['rules_mode']): string {
  return mode === 'safety-only' ? 'Safety only' : 'Normal'
}

/** The status line (Claude Code names the mod before it): `shop · Normal · 1 running · ⚑ 2 wait`, or keel's trouble. */
export function statusLine(view: KeelView | null, linkError: string | null, guardNote: string | null): string | undefined {
  if (linkError) return `not connected (${linkError.slice(0, 60)})`
  if (!view) return undefined
  if (!view.project) return 'this folder is in no keel project'
  const running = view.flows.filter(f => f.status === 'running').length
  const parts = [view.project.name || view.project.id, ruleWords(view.rules_mode)]
  if (running) parts.push(`${running} running`)
  if (view.waiting_total) parts.push(`⚑ ${view.waiting_total} wait${view.waiting_total === 1 ? 's' : ''}`)
  if (guardNote) parts.push(guardNote)
  return parts.join(' · ')
}

/** The band's words when something waits: the first item, and how many more. */
export function waitingLine(view: KeelView | null): string | null {
  if (!view?.project || !view.waiting_total) return null
  const first = view.waiting[0]
  const more = view.waiting_total - 1
  return `⚑ keel: ${first?.title || 'a question'} waits for you${more > 0 ? ` (+${more} more)` : ''}`
}

/** What waits now that did not wait before (by flow and question), for a toast. */
export function newlyWaiting(before: KeelView | null, after: KeelView | null): KeelWaiting[] {
  const seen = new Set((before?.waiting ?? []).map(w => `${w.thread_id}:${w.id ?? w.title}`))
  return (after?.waiting ?? []).filter(w => !seen.has(`${w.thread_id}:${w.id ?? w.title}`))
}

/** `/keel start <flow> <request>` → keel_start_flow's arguments; null without both. */
export function startArgs(args: string): { type: string; request: string } | null {
  const m = /^start\s+(\S+)\s+([\s\S]+)$/.exec(args.trim())
  const [, type, request] = m ?? []
  return type && request ? { type, request: request.trim() } : null
}

/** The guard's answer for a verdict, in Claude Code's terms; null: let Claude Code's own rules decide. */
export function decisionOf(
  v: KeelVerdict,
  tool: string,
  mode: GuardMode,
): { decision: 'deny' | 'ask'; reason: string } | null {
  if (v.decision === 'deny') return { decision: 'deny', reason: `keel-gate: ${v.reason || 'keel refused this call.'}` }
  if (v.decision === 'ask') return { decision: 'ask', reason: v.reason || 'keel-gate: this is hard to undo.' }
  if (v.decision === 'error') return unreachable(tool, mode, v.reason || 'keel gave no verdict')
  return null
}

/** keel could not judge: on lets the call go to Claude Code's own rules; strict refuses anything but a read. */
export function unreachable(tool: string, mode: GuardMode, why: string): { decision: 'deny'; reason: string } | null {
  if (mode !== 'strict' || READS.has(tool)) return null
  return {
    decision: 'deny',
    reason: `keel-gate (strict) could not ask keel (${why.slice(0, 120)}), so it refuses changes until keel answers.`,
  }
}

/** The input keel judges: the call's own fields, as the permission step reads them. */
export function inputOf(input: unknown): Record<string, unknown> {
  return input && typeof input === 'object' && !Array.isArray(input) ? (input as Record<string, unknown>) : {}
}
