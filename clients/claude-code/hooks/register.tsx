// keel inside Claude Code (#266). The session the person already uses gets keel's brief, keel's flows and gates
// beside the chat, and keel-gate before each command and file edit. keel starts no CLI and never sees the login.
//
//   Claude Code ──$.mcp.call──► keel2 mcp ──► keel
//     session.start    connect, first view, the brief, the pane, a poll every 15 s
//     prompt.compose   the brief as the last section of the system prompt (fixed for the session: the cache holds)
//     tool.check       Bash, Edit, Write, … ask keel_gate_check: deny (T3, a kept rule), ask (T2), else Claude Code's
//                      own rules; the model's answers to keel's gates are refused (only the person answers them)
//     ui.render        the status line, a band when something waits, the keel pane with Approve for a plain gate
//     /keel            open the pane · status · brief · start <flow> <request> · refresh

import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { KeelLink, KeelVerdict, KeelView } from '../types'
import {
  CHECK_MS,
  MOD_ONLY,
  PERSON_ONLY,
  POLL_MS,
  READS,
  decisionOf,
  inputOf,
  isJudged,
  newlyWaiting,
  parseVerdict,
  parseView,
  ruleWords,
  startArgs,
  statusLine,
  textOf,
  unreachable,
  waitingLine,
  type GuardMode,
} from './keel'

const PANE = 'keel'
const view = atom({ plugin: 'keel', key: 'view' } as const, null)
const link = atom({ plugin: 'keel', key: 'link' } as const, { server: null, error: null } as KeelLink)
const brief = atom({ plugin: 'keel', key: 'brief' } as const, null)
const bandHidden = atom({ plugin: 'keel', key: 'bandHidden' } as const, false)
const guardNote = atom({ plugin: 'keel', key: 'guardNote' } as const, null)

type Options = { guard?: GuardMode; client?: string }

// The module's own variables start over on a reload, when register runs again
let guard: GuardMode = 'on'
let client = 'Claude Code'
let cwd: string | null = null
let ticking: { cancel: () => void } | null = null

async function server($: EngineInterface): Promise<string | null> {
  const now = await read($, link)
  if (now.server) return now.server
  const got = await $.mcp.connect('keel')
  const next: KeelLink = got.isConnected
    ? { server: got.server, error: null }
    : { server: null, error: ('message' in got && got.message) || ('reason' in got && String(got.reason)) || 'keel2 mcp did not start' }
  await update($, link, () => next)
  return next.server
}

/** One keel tool's text, or throws when keel does not answer in `ms`. */
async function call($: EngineInterface, tool: string, args: Record<string, unknown>, ms = CHECK_MS): Promise<string> {
  const name = await server($)
  if (!name) throw new Error((await read($, link)).error || 'keel is not connected')
  const late = $.clock.sleep(ms).then(() => {
    throw new Error(`keel did not answer in ${ms / 1000} s`)
  })
  const res = await Promise.race([$.mcp.call(name, tool, args), late])
  const text = textOf(res)
  if (res.isError) throw new Error(text.slice(0, 200) || `${tool} failed`)
  return text
}

async function status($: EngineInterface): Promise<void> {
  $.ui.status(statusLine(await read($, view), (await read($, link)).error, await read($, guardNote)))
}

/** Ask keel for the view; a new waiting item is a toast; the first view's brief is the session's. */
async function refresh($: EngineInterface, quiet = false, ms = 10_000): Promise<KeelView | null> {
  const before = await read($, view)
  let next: KeelView | null = null
  try {
    next = parseView(await call($, 'keel_client_view', {}, ms))
    if (next === null) throw new Error('keel gave no view of this project')
    if ((await read($, link)).error) await update($, link, l => ({ ...l, error: null }))
  } catch (err) {
    await update($, link, l => ({ server: l.server, error: err instanceof Error ? err.message : String(err) }))
  }
  if (next) {
    const fresh = next
    await update($, view, () => fresh)
    if (fresh.project && fresh.brief && (await read($, brief)) === null) await update($, brief, () => fresh.brief)
    const added = newlyWaiting(before, fresh)
    if (!quiet && before && added.length) {
      for (const w of added.slice(0, 2)) $.ui.toast(`keel: ${w.title || 'a question'} waits for you`)
      await update($, bandHidden, () => false)
    }
  }
  await status($)
  return next
}

/**
 * Every hook that needs the view calls this first: when the session has none (a new or reset session), ask keel again
 * (unless it already failed: the poll reconnects then) and start the poll when it is not running.
 */
async function ensure($: EngineInterface): Promise<void> {
  if (!(await read($, view)) && !(await read($, link)).error) await refresh($, true, CHECK_MS)
  if (!ticking) ticking = $.clock.every(POLL_MS, () => refresh($))
}

/** Approve a plain gate from the pane (the person's press). */
async function approve($: EngineInterface, threadId: string | null, id: string | null): Promise<void> {
  try {
    const said = await call($, 'keel_answer', { decision: 'approve', thread_id: threadId, question_id: id }, 30_000)
    $.ui.toast(`keel: ${said.slice(0, 120)}`)
  } catch (err) {
    $.ui.toast(`keel did not take the answer: ${err instanceof Error ? err.message : String(err)}`)
  }
  await refresh($, true)
}

/** keel-gate's answer for one call in Claude Code's terms, or null: Claude Code's own rules decide. */
async function judge(
  $: EngineInterface,
  tool: string,
  input: unknown,
): Promise<{ decision: 'deny' | 'ask'; reason: string } | null> {
  await ensure($)
  const v = await read($, view)
  if (!v?.project) return (await read($, link)).error ? unreachable(tool, guard, 'keel is not connected') : null
  let verdict: KeelVerdict
  try {
    verdict = parseVerdict(await call($, 'keel_gate_check', { tool, input: inputOf(input), cwd, project: v.project.id, client }))
    if (await read($, guardNote)) {
      await update($, guardNote, () => null)
      await status($)
    }
  } catch (err) {
    await update($, guardNote, () => (guard === 'strict' ? 'keel-gate strict: keel not answering' : 'keel-gate paused: keel not answering'))
    await status($)
    verdict = { decision: 'error', reason: err instanceof Error ? err.message : String(err) }
  }
  return decisionOf(verdict, tool, guard)
}

async function openPane($: EngineInterface): Promise<void> {
  await $.ui.open({ id: PANE, title: 'keel', focus: true })
}

async function hideBand($: EngineInterface): Promise<void> {
  await update($, bandHidden, () => true)
}

export const register: Register = (on, options) => {
  const opts = (options ?? {}) as Options
  guard = opts.guard === 'strict' || opts.guard === 'off' ? opts.guard : 'on'
  client = typeof opts.client === 'string' && opts.client.trim() ? opts.client.trim() : 'Claude Code'
  cwd = null

  on('session.start', async ($, e, next) => {
    cwd = typeof e.cwd === 'string' ? e.cwd : null
    await $.command.register({
      name: 'keel',
      description: "keel: open keel's pane, or status, brief, refresh, start <flow> <request>",
      argumentHint: '[status | brief | refresh | start <flow> <request>]',
    })
    const first = await refresh($, true)
    if (first?.project) void $.ui.open({ id: PANE, title: 'keel' })
    ticking?.cancel()
    ticking = $.clock.every(POLL_MS, () => refresh($))
    return next(e)
  })

  on('session.end', async ($, e, next) => {
    ticking?.cancel()
    ticking = null
    return next(e)
  })

  // The brief: what keel gives the agent at the start, with no tool call. Fixed for the session.
  on('prompt.compose', async ($, e, next) => {
    const composed = await next(e)
    await ensure($)
    const text = await read($, brief)
    if (!text) return composed
    return { ...composed, sections: [...composed.sections, { id: 'keel:brief', text, scope: 'session' as const }] }
  })

  // Before the model's call runs: keel's gates and Inbox are the person's; the tools keel serves this mod are not the
  // model's; and keel-gate judges a command, an edit or a read. A query (no tool_use_id) and a call a plugin raised
  // (this mod's own $.mcp.call included: next.origin names it) are left to the rest of the chain.
  on('tool.check', async ($, e, next) => {
    if (!e.tool_use_id || next.origin.plugin !== 'engine') return next(e)
    if (PERSON_ONLY.test(e.tool))
      return {
        decision: 'deny',
        reason: "Only the person answers keel's gates and Inbox (keel's pane or web page). Tell them what waits and what you suggest.",
      }
    if (MOD_ONLY.test(e.tool)) return { decision: 'deny', reason: "This keel tool is for keel's Claude Code mod, not for the model." }
    if (guard === 'off' || !isJudged(e.tool)) return next(e)
    return (await judge($, e.tool, e.input)) ?? next(e)
  }).catch(($, e, next) =>
    guard === 'strict' && isJudged(e.tool) && !READS.has(e.tool)
      ? { decision: 'deny', reason: 'keel-gate (strict): the check failed, so the call is refused.' }
      : next(e),
  )

  on('command.run', { command: 'keel' }, async ($, e) => {
    const args = e.args.trim()
    if (args === '' || args === 'pane') {
      await openPane($)
      return { text: "keel's pane is open." }
    }
    if (args === 'refresh') {
      const v = await refresh($, true)
      const line = statusLine(v, (await read($, link)).error, null)
      return { text: line ? `keel: ${line}` : 'keel did not answer.' }
    }
    if (args === 'brief') {
      await ensure($)
      const text = await read($, brief)
      return { text: text ? `The brief this session's agent got from keel:\n\n${text}` : 'keel gave no brief (no keel project here).' }
    }
    if (args === 'status') {
      const v = await refresh($, true)
      if (!v?.project) return { text: v?.why || (await read($, link)).error || 'keel did not answer.' }
      const lines = [
        `${v.project.name} (${v.project.id}) · rules ${ruleWords(v.rules_mode)}`,
        ...v.flows.map(f => `  ${f.status ?? '?'}  ${f.workflow ?? '?'}  ${f.title ?? ''}${f.at ? `  at ${f.at}` : ''}`),
        v.waiting_total ? `${v.waiting_total} wait for you: ${v.waiting.map(w => w.title).join('; ')}` : 'Nothing waits for you.',
        v.url,
      ]
      return { text: lines.join('\n') }
    }
    const start = startArgs(args)
    if (start) {
      try {
        const said = await call($, 'keel_start_flow', { type: start.type, request: start.request, title: start.request.slice(0, 80) }, 60_000)
        await refresh($, true)
        return { text: said }
      } catch (err) {
        return { text: `keel did not start the flow: ${err instanceof Error ? err.message : String(err)}` }
      }
    }
    return { text: 'Usage: /keel [status | brief | refresh | start <flow> <request>]' }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const v = await read($, view)
    const line = waitingLine(v)
    if (!line || e.props.hasSurvey || (await read($, bandHidden))) return next(e)
    const { Box, Button, Text } = $.ui.resolve(e)
    return (
      <Box>
        <Text>{line} </Text>
        <Button key="keel-open" label="Open keel" onPress={() => openPane($)} />
        <Text> </Text>
        <Button key="keel-hide" label="Hide" onPress={() => hideBand($)} />
      </Box>
    )
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const v = await read($, view)
    const err = (await read($, link)).error
    if (err) {
      return (
        <Box flexDirection="column">
          <Text>keel is not connected.</Text>
          <Text dimColor>{err}</Text>
          <Text dimColor>Start keel (keel2 start), then press Refresh.</Text>
          <Button key="keel-refresh" label="Refresh" onPress={() => refresh($, true)} />
        </Box>
      )
    }
    if (!v) return <Text dimColor>Asking keel…</Text>
    if (!v.project) {
      return (
        <Box flexDirection="column">
          <Text>This folder is in no keel project.</Text>
          <Text dimColor>{v.why || 'Add it in keel (keel2 add <folder>).'}</Text>
        </Box>
      )
    }
    return (
      <Box flexDirection="column">
        <Text bold>
          {v.project.name}
          {v.project.branch ? ` · ${v.project.branch}` : ''}
        </Text>
        <Text dimColor>Rules: {ruleWords(v.rules_mode)} · keel-gate {guard}</Text>
        <Text> </Text>
        <Text bold>Waits for you ({v.waiting_total})</Text>
        {v.waiting.length === 0 && <Text dimColor>Nothing.</Text>}
        {v.waiting.map((w, i) => (
          <Box key={`w-${i}`} flexDirection="column">
            <Text>⚑ {w.title || w.kind || 'a question'}</Text>
            {w.simple ? (
              <Button key={`approve-${i}`} label="Approve" onPress={() => approve($, w.thread_id, w.id)} />
            ) : (
              <Text dimColor>Answer it in keel: {v.inbox_url}</Text>
            )}
          </Box>
        ))}
        <Text> </Text>
        <Text bold>Flows</Text>
        {v.flows.length === 0 && <Text dimColor>No flow yet. /keel start quick "what to change"</Text>}
        {v.flows.map((f, i) => (
          <Text key={`f-${i}`} dimColor={f.status !== 'running' && f.status !== 'waiting'}>
            {f.status === 'running' ? '●' : f.status === 'waiting' ? '⚑' : '○'} {f.workflow ?? '?'} · {f.title ?? ''}
            {f.at ? ` · ${f.at}` : ''}
          </Text>
        ))}
        <Text> </Text>
        <Text dimColor>{v.url}</Text>
        <Button key="keel-refresh" label="Refresh" onPress={() => refresh($, true)} />
      </Box>
    )
  })
}
