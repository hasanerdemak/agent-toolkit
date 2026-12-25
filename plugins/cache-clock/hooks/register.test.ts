import { expect, mock, test } from 'claude-code/testing'

const NOW = 1_800_000_000_000
const MINUTE = 60_000
const HOUR = 60 * MINUTE
const LARGE = 221_000
const EXPIRED = 'Prompt cache expired, next message: about 221k tokens from scratch'
const left = (minutes: number) => `Prompt cache: ${minutes} min left, then about 221k tokens from scratch`

type Reading = { expiresAt?: number; tokens?: number; ttl?: '5m' | '1h' }

const engine = (on: any, reading: Reading | undefined, entrypoint = 'claude-vscode') => {
  const timers = { pending: 0 }
  // One plugin may hook an event once and mock.clock takes 'clock.after', so a pattern above it counts.
  on('clock.*', async (_: unknown, e: any, next: any) => {
    if (next.event !== 'clock.after') return next(e)
    timers.pending++
    try {
      return await next(e)
    } finally {
      timers.pending--
    }
  })
  const clock = mock.clock(on, { now: NOW })
  const seen = { reading, lines: [] as (string | undefined)[], loud: [] as string[], timers, clock }
  on('env.get', (_: unknown, e: any) => ({ value: e.name === 'CLAUDE_CODE_ENTRYPOINT' ? entrypoint : undefined }))
  on('session.usage', () => ({
    value: {
      startedAt: 0,
      rateLimits: [],
      context: { window: 1_000_000, tokens: seen.reading?.tokens },
      promptCache: seen.reading && {
        isWarm: (seen.reading.expiresAt ?? 0) > clock.now(),
        ttl: seen.reading.ttl ?? '1h',
        expiresAt: seen.reading.expiresAt,
      },
    },
  }))
  on('ui.status', (_: unknown, e: any) => {
    seen.lines.push(e.text)
    return { value: undefined }
  })
  on('prompt.submit', (_: unknown, e: any) => ({ text: e.text }))
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => {
    const { question } = e.questions[0]
    seen.loud.push(question)
    return { result: { questions: e.questions, answers: { [question]: 'Yes' } } }
  })
  for (const event of ['ui.toast', 'ui.notify', 'ui.log', 'command.run', 'model.complete', 'model.fork']) {
    on(event, () => {
      seen.loud.push(event)
      return { value: undefined }
    })
  }
  on('turn.start', (_: unknown, e: any) => ({ turnId: e.turnId }))
  on('turn.complete', (_: unknown, e: any) => ({ text: e.answer }))
  on('session.measure', (_: unknown, e: any) => ({ changed: e.changed }))
  on('session.state', (_: unknown, e: any) => ({ status: e.status }))
  on('session.end', () => ({ sessionId: 'abc' }))
  on('session.compact', (_: unknown, e: any) => (e.instructions === 'skip' ? { skip: 'off' } : { messages: e.messages }))
  return seen
}

const start = ($: any, agentId?: string) => $.turn.start({ text: 'x', turnId: 't', agentId })
const complete = ($: any, agentId?: string) =>
  $.turn.complete({ answer: 'ok', durationMs: 1, isAborted: false, reason: 'answer', turnId: 't', agentId })
const idle = ($: any) => $.session.state({ status: 'idle' })
const clear = ($: any) => $.session.end({ reason: 'clear', sessionId: 'abc' })
const last = (seen: { lines: unknown[] }) => seen.lines[seen.lines.length - 1]

for (const [ttl, minutes] of [['1h', 60], ['5m', 5]] as const) {
  test(`${ttl}: counts down while idle, turns to expired once, and then stays put`, async ($, on) => {
    const seen = engine(on, { expiresAt: NOW + minutes * MINUTE, tokens: LARGE, ttl })
    await complete($)
    expect(seen.lines).toEqual([left(minutes)])

    await seen.clock.advance(MINUTE)
    expect(last(seen)).toBe(left(minutes - 1))
    await seen.clock.set(NOW + minutes * MINUTE - 1)
    expect(last(seen)).toBe(left(1))
    await seen.clock.advance(1)
    expect(last(seen)).toBe(EXPIRED)

    await seen.clock.advance(3 * HOUR)
    expect(seen.lines.length).toBe(minutes + 1)
    expect(seen.lines.filter((line) => line === EXPIRED).length).toBe(1)
    expect(seen.timers.pending).toBe(0)
    expect(seen.loud).toEqual([])
  })
}

test('a request that moves the expiry moves the line, also when only the timer notices', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + 5 * MINUTE, tokens: LARGE, ttl: '5m' })
  await complete($)
  await seen.clock.advance(4 * MINUTE)
  expect(last(seen)).toBe(left(1))
  seen.reading = { expiresAt: NOW + 9 * MINUTE, tokens: LARGE, ttl: '5m' }
  await seen.clock.advance(MINUTE)
  expect(last(seen)).toBe(left(4))
  expect(seen.lines).not.toContain(EXPIRED)
})

test('a new reading after the expiry brings the countdown back', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW - HOUR, tokens: LARGE })
  await complete($)
  expect(last(seen)).toBe(EXPIRED)
  seen.reading = { expiresAt: NOW + HOUR, tokens: LARGE }
  await $.session.measure({ changed: ['promptCache'], context: { window: 1_000_000 }, rateLimits: [] })
  expect(last(seen)).toBe(left(60))
})

test('events that arrive together leave one timer', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + HOUR, tokens: LARGE })
  await Promise.all([complete($), idle($), complete($), idle($)])
  await idle($)
  await seen.clock.settle()
  expect(seen.timers.pending).toBe(1)
  expect(seen.lines).toEqual([left(60)])
})

test('a running turn hides the line and stops the timer, whatever is measured meanwhile', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + 5 * MINUTE, tokens: LARGE, ttl: '5m' })
  await complete($)
  await start($)
  await $.session.measure({ changed: ['promptCache'], context: { window: 1_000_000 }, rateLimits: [] })
  await seen.clock.advance(HOUR)
  expect(seen.lines).toEqual([left(5), undefined])
  expect(seen.timers.pending).toBe(0)

  seen.reading = { expiresAt: seen.clock.now() + 5 * MINUTE, tokens: LARGE, ttl: '5m' }
  await complete($)
  expect(last(seen)).toBe(left(5))
})

test('the turns of a subagent change nothing', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + HOUR, tokens: LARGE })
  await start($, 'agent-1')
  await complete($, 'agent-1')
  expect(seen.lines).toEqual([])

  await start($)
  await complete($, 'agent-1')
  expect(seen.lines).toEqual([])
  await complete($)
  await start($, 'agent-1')
  expect(seen.lines).toEqual([left(60)])
})

test('/clear takes the line down and stops the timer', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + HOUR, tokens: LARGE })
  await complete($)
  await clear($)
  await seen.clock.advance(2 * HOUR)
  expect(seen.lines).toEqual([left(60), undefined])
  expect(seen.timers.pending).toBe(0)
})

test('a compacted session drops the line until the next response', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW - HOUR, tokens: LARGE })
  await complete($)
  seen.reading = { expiresAt: NOW - HOUR }
  await idle($)
  expect(seen.lines).toEqual([EXPIRED, undefined])
})

const compact = ($: any, trigger: string, extra: object = {}) => $.session.compact({ trigger, messages: [{ role: 'user', text: 'x', toolUses: [] }], ...extra })

test('a summary written in the background hides the line until it is used', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + 5 * MINUTE, tokens: LARGE })
  await complete($)
  await compact($, 'precompute')
  await seen.clock.advance(HOUR)
  await idle($)
  expect(seen.lines).toEqual([left(5), undefined])

  await start($)
  await compact($, 'auto')
  await complete($)
  expect(last(seen)).toBe(EXPIRED)
})

test('a summary dropped with its session does not hide the next one', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + HOUR, tokens: LARGE })
  await compact($, 'precompute')
  await clear($)
  seen.reading = { expiresAt: NOW + HOUR, tokens: LARGE }
  await complete($)
  expect(seen.lines).toEqual([left(60)])
})

test('a summary used up by a compaction another plugin answered does not hide the line for good', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + HOUR, tokens: LARGE })
  await compact($, 'precompute')
  seen.reading = { expiresAt: NOW + HOUR }
  await idle($)
  seen.reading = { expiresAt: NOW + HOUR, tokens: LARGE }
  await complete($)
  expect(seen.lines).toEqual([left(60)])
})

test("a summary that failed, or a subagent's, does not hide the line", async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + HOUR, tokens: LARGE })
  await complete($)
  await compact($, 'precompute', { instructions: 'skip' })
  await compact($, 'precompute', { agentId: 'agent-1' })
  await idle($)
  expect(seen.lines).toEqual([left(60)])
})

test('the line starts at 120k tokens', async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + HOUR, tokens: 119_999 })
  await complete($)
  expect(seen.lines).toEqual([])
  seen.reading = { expiresAt: NOW + HOUR, tokens: 120_000 }
  await complete($)
  expect(seen.lines).toEqual(['Prompt cache: 60 min left, then about 120k tokens from scratch'])
})

// The kit loads nothing from outside this folder, so this repeats what trim does and in which order.
const trim = {
  name: 'trim',
  register(on: any) {
    on('prompt.submit', async ($: any, e: any, next: any) => {
      const { promptCache } = await $.session.usage()
      if (promptCache.expiresAt <= (await $.clock.now())) await $.ui.ask('trim?', ['Yes', 'No'])
      return next(e)
    })
    on('session.compact', () => ({ messages: [{ role: 'user', text: 'LEAN TRANSCRIPT', toolUses: [] }] }))
  },
}

test('with trim: its dialog is the only thing raised after the expiry, and the line follows the smaller session', { plugins: [trim] }, async ($, on) => {
  const seen = engine(on, { expiresAt: NOW + 5 * MINUTE, tokens: LARGE, ttl: '5m' })
  await complete($)
  await seen.clock.advance(HOUR)
  expect(last(seen)).toBe(EXPIRED)
  expect(seen.loud).toEqual([])

  const lines = seen.lines.length
  await $.prompt.submit({ text: 'back', wait: false, origin: { kind: 'composer' } } as any)
  expect(seen.loud).toEqual(['trim?'])
  expect(seen.lines.length).toBe(lines)

  await start($)
  await compact($, 'auto')
  seen.reading = { expiresAt: seen.clock.now() + 5 * MINUTE, tokens: 40_000, ttl: '5m' }
  await complete($)
  await idle($)
  await seen.clock.advance(HOUR)
  expect(seen.lines.slice(lines)).toEqual([undefined])
  expect(seen.loud).toEqual(['trim?'])
})

test('with trim: /trim by hand after the expiry takes the line down', { plugins: [trim] }, async ($, on) => {
  const seen = engine(on, { expiresAt: NOW - HOUR, tokens: LARGE })
  await complete($)
  await compact($, 'manual')
  seen.reading = { expiresAt: NOW - HOUR }
  await idle($)
  expect(seen.lines).toEqual([EXPIRED, undefined])
})

for (const [name, reading, entrypoint] of [
  ['no reading yet', undefined, 'cli'],
  ['nothing cached', { tokens: LARGE }, 'cli'],
  ['claude -p', { expiresAt: NOW + 5 * MINUTE, tokens: LARGE }, 'sdk-cli'],
  ['an Agent SDK run', { expiresAt: NOW - HOUR, tokens: LARGE }, 'sdk-ts'],
] as const) {
  test(`stays silent: ${name}`, async ($, on) => {
    const seen = engine(on, reading, entrypoint)
    await start($)
    await complete($)
    await idle($)
    await seen.clock.advance(2 * HOUR)
    expect(seen.lines).toEqual([])
    expect(seen.timers.pending).toBe(0)
    expect(seen.loud).toEqual([])
  })
}
