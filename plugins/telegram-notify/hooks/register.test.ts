import { expect, test } from 'claude-code/testing'

const MINUTE = 60_000
const ENABLED = { options: { notifyWhenDone: true } }
const OK = { exitCode: 0, stdout: 'Sent to Telegram (1 message(s)), source: my-repo', stderr: '' }

const engine = (on: any, { root = '/home/me/my-repo' as string | null, run = async () => OK as object } = {}) => {
  const seen = { runs: [] as any[], toasts: [] as string[], completed: 0 }
  on('session.repo', () => ({ value: root === null ? null : { root, remote: null, internal: false, name: null } }))
  on('session.waitUntil', () => ({ value: undefined }))
  on('process.run', async (_: unknown, e: any) => {
    seen.runs.push(e)
    return { value: await run() }
  })
  on('ui.toast', (_: unknown, e: any) => {
    seen.toasts.push(e.text)
    return { value: undefined }
  })
  on('turn.start', (_: unknown, e: any) => ({ turnId: e.turnId }))
  on('turn.complete', (_: unknown, e: any) => {
    seen.completed++
    return { text: e.answer }
  })
  return seen
}

const turn = (extra: object = {}) =>
  ({ answer: 'PRIVATE ANSWER', durationMs: 30 * MINUTE, isAborted: false, reason: 'answer', turnId: 't1', ...extra }) as any
// The turn does not await the send and a test has no timer, so other engine events give the send time to run.
const settle = async ($: any) => {
  for (let i = 0; i < 20; i++) await $.turn.start({ text: '', turnId: 't2' })
}

test('off by default: nothing is started', async ($, on) => {
  const seen = engine(on)
  await $.turn.complete(turn())
  await settle($)
  expect(seen.runs).toEqual([])
  expect(seen.toasts).toEqual([])
  expect(seen.completed).toBe(1)
})

test('a threshold alone does not turn it on', { options: { minMinutes: 0 } }, async ($, on) => {
  const seen = engine(on)
  await $.turn.complete(turn())
  await settle($)
  expect(seen.runs).toEqual([])
})

test('a long turn sends once, with the repository name and nothing else', ENABLED, async ($, on) => {
  const seen = engine(on)
  await $.turn.complete(turn())
  await settle($)
  expect(seen.runs.length).toBe(1)
  const { argv } = seen.runs[0]
  expect(argv.slice(0, 4)).toEqual(['pwsh', '-NoProfile', '-NonInteractive', '-File'])
  expect(argv[4]).toMatch(/\/scripts\/send\.ps1$/)
  expect(argv.slice(5)).toEqual(['-Source', 'my-repo', '-Message', 'Task finished.'])
  expect(JSON.stringify(seen.runs[0])).not.toContain('PRIVATE')
  expect(seen.toasts).toEqual([])
})

for (const [name, root, source] of [
  ['a Windows path', 'C:\\Users\\me\\my-repo', 'my-repo'],
  ['a root with a trailing slash', '/home/me/my-repo/', 'my-repo'],
  ['no repository', null, 'Claude Code'],
] as const) {
  test(`source name: ${name}`, ENABLED, async ($, on) => {
    const seen = engine(on, { root })
    await $.turn.complete(turn())
    await settle($)
    expect(seen.runs[0].argv[6]).toBe(source)
  })
}

for (const [name, extra] of [
  ['just below the threshold', { durationMs: 10 * MINUTE - 1 }],
  ['a subagent', { agentId: 'a1' }],
  ['an interrupted turn', { reason: 'aborted', isAborted: true }],
  ['a turn that ended in an API error', { reason: 'error' }],
  ['a refused turn', { reason: 'refusal', refusal: { category: null, explanation: null } }],
] as const) {
  test(`nothing is started: ${name}`, ENABLED, async ($, on) => {
    const seen = engine(on)
    await $.turn.complete(turn(extra))
    await settle($)
    expect(seen.runs).toEqual([])
    expect(seen.completed).toBe(1)
  })
}

test('the threshold follows the option', { options: { notifyWhenDone: true, minMinutes: 1 } }, async ($, on) => {
  const seen = engine(on)
  await $.turn.complete(turn({ durationMs: MINUTE - 1 }))
  await $.turn.complete(turn({ durationMs: MINUTE }))
  await settle($)
  expect(seen.runs.length).toBe(1)
})

test('without pwsh there is a notice and the turn goes on', ENABLED, async ($, on) => {
  const seen = engine(on, {
    run: async () => {
      throw new Error('spawn pwsh ENOENT')
    },
  })
  const result = await $.turn.complete(turn())
  await settle($)
  expect(result.text).toBe('PRIVATE ANSWER')
  expect(seen.toasts.length).toBe(1)
  expect(seen.toasts[0]).toContain('PowerShell 7 (pwsh) could not be started')
})

test('a failing script gives its reason in the notice and the turn goes on', ENABLED, async ($, on) => {
  const seen = engine(on, { run: async () => ({ exitCode: 1, stdout: '', stderr: 'telegram-notify: Token file not found or empty: x\n' }) })
  const result = await $.turn.complete(turn())
  await settle($)
  expect(result.text).toBe('PRIVATE ANSWER')
  expect(seen.toasts).toEqual(['No Telegram message was sent. telegram-notify: Token file not found or empty: x'])
})

test('the turn does not wait for the send', ENABLED, async ($, on) => {
  let release = () => {}
  const seen = engine(on, { run: () => new Promise((resolve) => (release = () => resolve(OK))) })
  const result = await $.turn.complete(turn())
  expect(result.text).toBe('PRIVATE ANSWER')
  await settle($)
  expect(seen.runs.length).toBe(1)
  release()
})
