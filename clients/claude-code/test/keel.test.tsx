// keel's Claude Code mod (#266): the brief, the status line, the band, the pane, /keel and keel-gate before a call.
// Nothing sits beneath the mod here: each `on` hook stands for the engine, and keel's MCP server is a stand-in
// that answers keel_client_view, keel_gate_check, keel_answer and keel_start_flow as keel does.

import { expect, mock, test } from 'claude-code/testing'

import {
  decisionOf,
  newlyWaiting,
  parseVerdict,
  parseView,
  startArgs,
  statusLine,
  unreachable,
  waitingLine,
} from '../hooks/keel'
import type { KeelView } from '../types'

const VIEW: KeelView = {
  project: { id: 'shop', name: 'Shop', branch: 'main' },
  rules_mode: 'normal',
  flows: [
    { id: 't1', workflow: 'quick', title: 'Fix the cart', status: 'waiting', at: 'look' },
    { id: 't0', workflow: 'fix', title: 'Login bug', status: 'done', at: null },
  ],
  waiting: [
    { thread_id: 't1', id: 'q1', kind: 'gate', title: 'look at the change', simple: true },
    { thread_id: 't2', id: 'q2', kind: 'gate', title: 'spec approval', simple: false },
  ],
  waiting_total: 2,
  url: 'http://127.0.0.1:8097/#/projects/shop/flow',
  inbox_url: 'http://127.0.0.1:8097/#/inbox',
  brief: 'keel watches this project (shop, branch main). Rules: Normal.',
}

const VERDICTS: Record<string, object> = {
  'rm -rf ~': { decision: 'deny', tier: 'T3', rule: 'builtin.rm-root', reason: 'It deletes the whole system or home folder.' },
  'git push origin main': { decision: 'ask', tier: 'T2', rule: 'builtin.git-push', reason: 'keel-gate T2: It publishes commits.' },
  ls: { decision: 'allow', tier: 'T0', rule: 'builtin.read-only', reason: 'It only reads.' },
}

type Seen = { tool: string; args: Record<string, unknown> }[]

/** keel's MCP server, as the mod sees it; `down` makes every call fail. */
function keel(on: any, seen: Seen, opts: { view?: KeelView | null; down?: boolean } = {}) {
  const text = (t: string) => ({ value: { content: [{ type: 'text', text: t }], isError: false } })
  on('mcp.connect', () => ({ value: { isConnected: true, server: 'plugin:keel:keel' } }))
  on('mcp.call', (_: unknown, e: { tool: string; args: Record<string, unknown> }) => {
    seen.push({ tool: e.tool, args: e.args })
    if (opts.down) return { value: { content: [{ type: 'text', text: 'keel: keel is not running' }], isError: true } }
    if (e.tool === 'keel_client_view') return text(JSON.stringify(opts.view === undefined ? VIEW : opts.view))
    if (e.tool === 'keel_gate_check') return text(JSON.stringify(VERDICTS[String((e.args.input as any)?.command)] ?? VERDICTS.ls))
    if (e.tool === 'keel_answer') return text('answered thread t1: approve. The flow is running at commit.')
    if (e.tool === 'keel_start_flow') return text('started quick on shop: thread t9.')
    return text('keel: no such tool')
  })
  on('command.register', () => ({ value: { command: 'keel' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  mock.clock(on)
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  on('session.end', (_: unknown, e: { sessionId: string }) => ({ sessionId: e.sessionId }))
  on('tool.call', () => ({ result: { stdout: 'ran', stderr: '', interrupted: false } }))
}

async function start($: any) {
  await $.session.start({ cwd: '/w/shop', surface: 'terminal', isInteractive: true })
}

// ------------------------------------------------------------------ the plain parts

test('the view and the verdict read keel JSON, and keel error text as nothing', async () => {
  expect(parseView(JSON.stringify(VIEW))?.project?.id).toBe('shop')
  expect(parseView('keel: no project "x".')).toBe(null)
  expect(parseView(JSON.stringify({ result: JSON.stringify(VIEW) }))?.project?.id).toBe('shop')
  expect(parseVerdict('{"decision":"deny","reason":"no"}').decision).toBe('deny')
  expect(parseVerdict('keel: keel is not running').decision).toBe('error')
})

test('the status line and the band say what matters in a few words', async () => {
  expect(statusLine(VIEW, null, null)).toBe('Shop · Normal · ⚑ 2 wait')
  expect(statusLine({ ...VIEW, rules_mode: 'safety-only', flows: [{ ...VIEW.flows[0]!, status: 'running' }] }, null, null)).toBe(
    'Shop · Safety only · 1 running · ⚑ 2 wait',
  )
  expect(statusLine(null, 'keel2 mcp did not start', null)).toBe('not connected (keel2 mcp did not start)')
  expect(statusLine({ ...VIEW, project: null }, null, null)).toBe('this folder is in no keel project')
  expect(waitingLine(VIEW)).toBe('⚑ keel: look at the change waits for you (+1 more)')
  expect(waitingLine({ ...VIEW, waiting: [], waiting_total: 0 })).toBe(null)
})

test('a new waiting item is told once', async () => {
  const before = { ...VIEW, waiting: [VIEW.waiting[0]!], waiting_total: 1 }
  expect(newlyWaiting(before, VIEW).map(w => w.title)).toEqual(['spec approval'])
  expect(newlyWaiting(VIEW, VIEW)).toEqual([])
})

test('/keel start reads the flow and the request', async () => {
  expect(startArgs('start quick fix the cart total')).toEqual({ type: 'quick', request: 'fix the cart total' })
  expect(startArgs('start quick')).toBe(null)
})

test('a verdict becomes Claude Code’s answer; keel not answering is strict only in strict mode', async () => {
  expect(decisionOf({ decision: 'deny', reason: 'no' }, 'Bash', 'on')).toEqual({ decision: 'deny', reason: 'keel-gate: no' })
  expect(decisionOf({ decision: 'ask', reason: 'T2' }, 'Bash', 'on')).toEqual({ decision: 'ask', reason: 'T2' })
  expect(decisionOf({ decision: 'allow' }, 'Bash', 'on')).toBe(null)
  expect(decisionOf({ decision: 'error', reason: 'down' }, 'Bash', 'on')).toBe(null)
  expect(decisionOf({ decision: 'error', reason: 'down' }, 'Bash', 'strict')?.decision).toBe('deny')
  expect(unreachable('Read', 'strict', 'down')).toBe(null)
})

// ------------------------------------------------------------------ the hooks

test('keel-gate refuses a call that cannot be undone and asks keel with the call', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  const out = await $.tool.call({ tool: 'Bash', command: 'rm -rf ~' })
  expect(JSON.stringify(out)).toContain('keel-gate: It deletes the whole system or home folder.')
  const asked = seen.find(s => s.tool === 'keel_gate_check')
  expect(asked?.args).toEqual({ tool: 'Bash', input: { command: 'rm -rf ~' }, cwd: '/w/shop', project: 'shop', client: 'Claude Code' })
})

test('an everyday call runs; keel was asked', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  const out = await $.tool.call({ tool: 'Bash', command: 'ls' })
  expect(JSON.stringify(out)).toContain('ran')
  expect(seen.filter(s => s.tool === 'keel_gate_check').length).toBe(1)
})

test('a hard-to-undo call is put to the person (no one to ask here: refused)', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  const out = await $.tool.call({ tool: 'Bash', command: 'git push origin main' })
  expect(JSON.stringify(out)).not.toContain('"ran"')
})

test('the model cannot answer keel’s gates', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  const out = await $.tool.call({ tool: 'mcp__plugin_keel_keel__keel_approve_gate', decision: 'approve' } as any)
  expect(JSON.stringify(out)).toContain('Only the person answers')
})

test('keel down: on lets Claude Code decide, strict refuses changes but not reads', async ($, on) => {
  const seen: Seen = []
  keel(on, seen, { down: true })
  await start($)
  expect(JSON.stringify(await $.tool.call({ tool: 'Bash', command: 'ls' }))).toContain('ran')
})

test('keel down in strict mode refuses a change', { options: { guard: 'strict' } }, async ($, on) => {
  const seen: Seen = []
  keel(on, seen, { down: true })
  await start($)
  expect(JSON.stringify(await $.tool.call({ tool: 'Bash', command: 'ls' }))).toContain('keel-gate (strict)')
})

test('keel answers without a view: the call goes on, keel is not asked again for every call', async ($, on) => {
  const seen: Seen = []
  keel(on, seen, { view: null })
  await start($)
  for (let i = 0; i < 3; i++) expect(JSON.stringify(await $.tool.call({ tool: 'Bash', command: 'ls' }))).toContain('ran')
  expect(seen.filter(s => s.tool === 'keel_client_view').length).toBe(1)
  expect(seen.some(s => s.tool === 'keel_gate_check')).toBe(false)
})

test('guard off: keel is not asked', { options: { guard: 'off' } }, async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  await $.tool.call({ tool: 'Bash', command: 'rm -rf ~' })
  expect(seen.some(s => s.tool === 'keel_gate_check')).toBe(false)
})

test('a folder in no keel project: nothing is judged', async ($, on) => {
  const seen: Seen = []
  keel(on, seen, { view: { ...VIEW, project: null, why: "this folder is in none of keel's projects" } })
  await start($)
  expect(JSON.stringify(await $.tool.call({ tool: 'Bash', command: 'rm -rf ~' }))).toContain('ran')
  expect(seen.some(s => s.tool === 'keel_gate_check')).toBe(false)
})

test('the brief is the system prompt’s last section', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  on('prompt.compose', () => ({ sections: [{ id: 'intro', text: 'You are Claude Code.', scope: 'shared' }] }))
  await start($)
  const composed = await $.prompt.compose({
    model: 'claude-opus-5-5',
    promptModel: 'claude-opus-5-5',
    surfaces: ['terminal'],
    tools: ['Bash'],
    outputStyle: null,
    traits: [],
    sections: [],
  } as any)
  const last = composed.sections[composed.sections.length - 1]
  expect(last).toEqual({ id: 'keel:brief', text: VIEW.brief, scope: 'session' })
})

test('/keel status lists the flows and what waits', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  const out = await $.command.run({ command: 'keel', args: 'status' } as any)
  expect(JSON.stringify(out)).toContain('Shop (shop) · rules Normal')
  expect(JSON.stringify(out)).toContain('2 wait for you: look at the change; spec approval')
})

test('/keel start starts a flow over MCP', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  const out = await $.command.run({ command: 'keel', args: 'start quick fix the cart total' } as any)
  expect(JSON.stringify(out)).toContain('thread t9')
  expect(seen.find(s => s.tool === 'keel_start_flow')?.args).toEqual({
    type: 'quick',
    request: 'fix the cart total',
    title: 'fix the cart total',
  })
})

const PANE = {
  plugin: 'keel',
  component: 'Pane',
  requestId: 'keel',
  props: { title: 'keel', isFocused: false, bodyColumns: 48, placement: 'dock', scroll: { offset: 0, bodyRows: 30 }, view: {} },
} as const

test('the pane shows the flows and approves a plain gate, on every surface', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  await start($)
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface } as any)
    expect(await ui.find({ type: 'Text', text: /look at the change/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /Answer it in keel: http:\/\/127\.0\.0\.1:8097\/#\/inbox/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /quick · Fix the cart · look/ })).toBeDefined()
    await ui.press({ key: 'approve-0' })
    await ui.unmount()
  }
  const answers = seen.filter(s => s.tool === 'keel_answer')
  expect(answers.length).toBe(2)
  expect(answers[0]?.args).toEqual({ decision: 'approve', thread_id: 't1', question_id: 'q1' })
})

test('the band says what waits; Hide hides it', async ($, on) => {
  const seen: Seen = []
  keel(on, seen)
  on('ui.render', ($: any, e: any) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await start($)
  const ui = await $.ui.mount({ plugin: 'keel', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } } as any)
  expect(await ui.find({ type: 'Text', text: /look at the change waits for you \(\+1 more\)/ })).toBeDefined()
  await ui.press({ key: 'keel-hide' })
  expect(await ui.find({ type: 'Text', text: /waits for you/ })).toBe(undefined)
  await ui.unmount()
})
