import { expect, test } from 'claude-code/testing'

const NOW = 1_800_000_000_000
const HOUR = 3_600_000
const YES = 'Yes, run /trim first'
const NO = 'No, send it as is'
const WINDOW = 'CLAUDE_CODE_AUTO_COMPACT_WINDOW'

type Reading = { expiresAt?: number; tokens?: number }

const engine = (
  on: any,
  { live, stored = {}, entrypoint = 'claude-vscode', answer, summary, pythons = ['python'] }: { live?: Reading; stored?: Reading; entrypoint?: string; answer?: string; summary?: object; pythons?: string[] },
) => {
  const seen = { entered: [] as any[], asked: [] as string[], windows: [] as unknown[], coreCompactions: 0 }
  on('env.get', (_: unknown, e: any) => ({
    value: e.name === 'CLAUDE_CODE_ENTRYPOINT' ? entrypoint : e.name === WINDOW ? '500000' : 'C:/Users/x',
  }))
  on('env.set', (_: unknown, e: any) => {
    seen.windows.push(e.value)
    return { value: undefined }
  })
  on('clock.now', () => ({ value: NOW }))
  on('session.id', () => ({ value: 'abc' }))
  on('session.usage', () => ({
    value: {
      startedAt: 0,
      rateLimits: [],
      context: { window: 1_000_000, tokens: live?.tokens },
      promptCache: live && { isWarm: false, ttl: '1h', expiresAt: live.expiresAt },
    },
  }))
  on('process.run', (_: unknown, e: any) => {
    const call = JSON.stringify(e)
    if (!pythons.some((p) => call.includes(`"${p}"`))) return { value: { exitCode: 9009, stdout: '', stderr: 'Python was not found' } }
    return { value: { exitCode: 0, stdout: call.includes('last-request') ? JSON.stringify(stored) : 'LEAN TRANSCRIPT', stderr: '' } }
  })
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => {
    const { question } = e.questions[0]
    seen.asked.push(question)
    if (answer === undefined) throw new Error('dismissed')
    return { result: { questions: e.questions, answers: { [question]: answer } } }
  })
  on('prompt.submit', (_: unknown, e: any) => {
    seen.entered.push(e)
    return { text: e.text }
  })
  on('session.compact', (_: unknown, e: any) => {
    seen.coreCompactions++
    return summary ?? { messages: e.messages }
  })
  return seen
}
const COLD = { expiresAt: NOW - HOUR, tokens: 221_000 }
const typed = (text: string, extra: object = {}) => ({ text, wait: false, origin: { kind: 'sdk' }, ...extra }) as any
const user = (text: string, handle: string) => ({ role: 'user', text, toolUses: [], handle })
const compact = ($: any, messages: object[], trigger = 'auto') => $.session.compact({ trigger, messages })

test('yes: /trim runs first, then the same message goes on as the engine holds it', async ($, on) => {
  const seen = engine(on, { live: COLD, answer: YES })
  const mine = user('and do this too', 'h3')
  await $.prompt.submit(typed('and do this too'))
  expect(seen.asked[0]).toContain('221k')
  expect(seen.entered.length).toBe(1)
  expect(seen.windows).toEqual(['100000'])

  const { messages } = await compact($, [user('old', 'h1'), mine])
  expect(messages.map((m: any) => m.text)).toEqual(['LEAN TRANSCRIPT', 'and do this too'])
  expect(messages[1].handle).toBe('h3')
  expect(seen.windows).toEqual(['100000', '500000'])
  expect(seen.coreCompactions).toBe(0)
})

test('yes with a slash command keeps the command and the skill text after it', async ($, on) => {
  engine(on, { live: COLD, answer: YES })
  await $.prompt.submit(typed('/humanizer text', { command: { name: 'humanizer', args: 'text' } }))
  const { messages } = await compact($, [
    user('old', 'h1'),
    user('<command-name>/humanizer</command-name>', 'h2'),
    user('Base directory for this skill', 'h3'),
  ])
  expect(messages.map((m: any) => m.handle)).toEqual([undefined, 'h2', 'h3'])
})

test('yes finds a short message among rows that contain it and blocks VS Code added', async ($, on) => {
  engine(on, { live: COLD, answer: YES })
  await $.prompt.submit(typed('<browser_instruction># Chrome\n\nuse it.</browser_instruction>\n\n.'))
  const { messages } = await compact($, [
    user('old.', 'h1'),
    user('<browser_instruction># Chrome\n\nuse it.</browser_instruction>.', 'h2'),
    user('Plugins plugin: trim@agent-toolkit installed. Active.', 'h3'),
  ])
  expect(messages.map((m: any) => m.handle)).toEqual([undefined, 'h2', 'h3'])
})

test('no: the message goes as is and is not asked about again', async ($, on) => {
  const seen = engine(on, { live: COLD, answer: NO })
  await $.prompt.submit(typed('one'))
  await $.prompt.submit(typed('two'))
  expect(seen.entered.length).toBe(2)
  expect(seen.asked.length).toBe(1)
  expect(seen.windows).toEqual([])
})

test('closing the dialog sends nothing and asks once more, then the next try goes through', async ($, on) => {
  const seen = engine(on, { live: COLD })
  const first: any = await $.prompt.submit(typed('go on\n\nand do this too'))
  expect(first.drop).toBe('Not sent. Send it again to see the question once more.')
  const second: any = await $.prompt.submit(typed('go on'))
  expect(second.drop).toBe('Not sent. Send the same message again and it goes as is.')
  expect(seen.asked.length).toBe(2)
  expect(seen.entered.length).toBe(0)
  await $.prompt.submit(typed('go on'))
  expect(seen.entered.length).toBe(1)
  expect(seen.asked.length).toBe(2)
})

test('falls back to the py launcher when python is only the Store alias', async ($, on) => {
  engine(on, { live: COLD, answer: YES, pythons: ['py'] })
  await $.prompt.submit(typed('hello'))
  expect((await compact($, [user('hello', 'h1')])).messages[0].text).toBe('LEAN TRANSCRIPT')
})

test('without Python the message is held back with the reason', async ($, on) => {
  const seen = engine(on, { live: COLD, answer: YES, pythons: [] })
  expect(((await $.prompt.submit(typed('hello'))) as any).drop).toContain('Python 3 was not found')
  expect(seen.windows).toEqual([])
})

test('a resumed session goes through when Python is missing', async ($, on) => {
  const seen = engine(on, { pythons: [] })
  await $.prompt.submit(typed('hello'))
  expect(seen.entered.length).toBe(1)
})

test('a resumed session is judged from its transcript', async ($, on) => {
  const seen = engine(on, { stored: { expiresAt: NOW - 5 * HOUR, tokens: 300_000 }, answer: NO })
  await $.prompt.submit(typed('hello'))
  expect(seen.asked[0]).toContain('300k')
})

test('a summary written in the background silences the dialog until it is used', async ($, on) => {
  const seen = engine(on, { live: COLD, answer: NO })
  await compact($, [user('old', 'h1')], 'precompute')
  await $.prompt.submit(typed('one'))
  expect(seen.entered.length).toBe(1)
  expect(seen.asked.length).toBe(0)
  await compact($, [user('old', 'h1')])
  await $.prompt.submit(typed('two'))
  expect(seen.asked.length).toBe(1)
})

test('a background summary that failed does not silence the dialog', async ($, on) => {
  const seen = engine(on, { live: COLD, answer: NO, summary: { skip: 'off' } })
  await compact($, [user('old', 'h1')], 'precompute')
  await $.prompt.submit(typed('one'))
  expect(seen.asked.length).toBe(1)
})

test('an ordinary compaction is left to the engine', async ($, on) => {
  const seen = engine(on, {})
  await compact($, [user('old', 'h1')])
  expect(seen.coreCompactions).toBe(1)
})

for (const [name, setup, kind] of [
  ['warm cache', { live: { expiresAt: NOW + HOUR, tokens: 400_000 } }, 'sdk'],
  ['small context', { live: { expiresAt: NOW - HOUR, tokens: 90_000 } }, 'sdk'],
  ['new or just compacted session', {}, 'sdk'],
  ['background notification', { live: COLD }, 'task-notification'],
  ['claude -p', { live: COLD, entrypoint: 'sdk-cli' }, 'sdk'],
] as const) {
  test(`goes straight through: ${name}`, async ($, on) => {
    const seen = engine(on, { ...setup, answer: YES })
    await $.prompt.submit(typed('x', { origin: { kind } }))
    expect(seen.entered.length).toBe(1)
    expect(seen.asked.length).toBe(0)
  })
}
