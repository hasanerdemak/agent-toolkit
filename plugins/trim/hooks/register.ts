import type { EngineInterface, PromptSubmitInput, Register, SessionMessage } from 'claude-code'

const NAME = 'trim'
const MARK = `__${NAME}__`
const PYTHONS = [['python3'], ['python'], ['py', '-3']]
// A restart still carries about 85k tokens of instructions and transcript, so below this it saves too little.
const MIN_TOKENS = 120_000
const TYPED = new Set(['composer', 'bridge', 'sdk'])
const NO_WARNING = new Set([NAME, 'compact', 'clear'])
const TRIM_FIRST = `Yes, run /${NAME} first`
const SEND_AS_IS = 'No, send it as is'

let warnedFor: number | undefined
// A closed dialog and one that cannot open look alike, so the question comes back only once.
let dismissedFor: number | undefined
// The session that holds a summary Claude Code wrote in the background. Its next cold message goes out with that instead.
let summaryReadyIn: string | undefined
let pending: { prompt: PromptSubmitInput; transcript: string; window: string | undefined } | undefined

const runScript = async ($: EngineInterface, args: string[], timeoutMs: number) => {
  for (const python of PYTHONS) {
    const run = await $.process
      .run([...python, `${$.plugin.root}/scripts/lean_transcript.py`, ...args], { timeoutMs })
      .catch(() => undefined)
    if (run?.exitCode === 0) return run.stdout
    // The script itself fails with 1 or 2. Any other code is a missing Python: the Store alias, or `py` with no version installed.
    if (run?.exitCode === 1 || run?.exitCode === 2) throw new Error(`could not extract the transcript. ${run.stderr.trim().slice(-300)}`)
  }
  throw new Error('Python 3 was not found, or the script timed out')
}

const leanTranscript = async ($: EngineInterface) => {
  const transcript = await runScript($, ['extract', await $.session.id()], 120_000)
  if (transcript.trim() === '') throw new Error('the transcript came out empty')
  return transcript
}

const lastRequest = async ($: EngineInterface): Promise<{ expiresAt?: number; tokens?: number }> => {
  const { promptCache, context } = await $.session.usage()
  if (promptCache?.expiresAt !== undefined) return { expiresAt: promptCache.expiresAt, tokens: context.tokens }
  // A resumed session has no reading before its first response, which is exactly the one to warn about.
  return runScript($, ['last-request', await $.session.id()], 10_000).then(JSON.parse, () => ({}))
}

// VS Code adds blocks of its own (open file, browser instructions) to what was typed, and blocks are joined differently here and there.
const typedPart = (text: string) =>
  text.replace(/<(system-reminder|browser_instruction|ide_opened_file|ide_selection)>.*?<\/\1>/gs, '').replace(/\s+/g, '')

const fromPrompt = (messages: readonly SessionMessage[], { text, command }: PromptSubmitInput) => {
  const findLast = (matches: (text: string) => boolean) =>
    messages.findLastIndex((m) => m.role === 'user' && !m.toolResults?.length && matches(m.text))
  const mine = typedPart(text)
  let at = command ? findLast((t) => t.includes(`<command-name>/${command.name}<`)) : findLast((t) => typedPart(t) === mine)
  if (at < 0 && !command && mine !== '') at = findLast((t) => typedPart(t).includes(mine))
  return at < 0 ? [] : messages.slice(at)
}

const takePending = async ($: EngineInterface) => {
  const taken = pending
  pending = undefined
  if (taken) await $.env.set('CLAUDE_CODE_AUTO_COMPACT_WINDOW', taken.window)
  return taken
}

export const register: Register = (on) => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: NAME,
      description: "Swap this session's context for a lean transcript and carry on in the same window",
    })
    return next(e)
  })

  // $.session.compact is refused in VS Code, and a command hook may not await /compact, so it is queued after this returns.
  on('command.run', { command: NAME }, ($) => {
    void $.clock
      .sleep(300)
      .then(() => $.command.run({ command: 'compact', args: MARK }))
      .catch((err) => $.ui.toast(`/${NAME} failed: ${String(err)}`))
    return { text: 'Swapping the context for a lean transcript. You can carry on after the "Compacted" line.' }
  })

  on('prompt.submit', async ($, e, next) => {
    if (!TYPED.has(e.origin.kind) || e.isMeta || e.turnId !== undefined || NO_WARNING.has(e.command?.name ?? '')) return next(e)
    // `claude -p` and Agent SDK runs have nobody to read the warning; the VS Code panel is an SDK host too.
    if ((await $.env.get('CLAUDE_CODE_ENTRYPOINT'))?.startsWith('sdk')) return next(e)

    if (summaryReadyIn !== undefined && summaryReadyIn === (await $.session.id())) return next(e)

    const { expiresAt, tokens = 0 } = await lastRequest($)
    if (expiresAt === undefined || expiresAt === warnedFor || tokens < MIN_TOKENS || expiresAt > (await $.clock.now())) return next(e)

    warnedFor = expiresAt
    const size = `about ${Math.round(tokens / 1000)}k tokens`
    const answer = await $.ui
      .ask(`The prompt cache has expired, so this message will process ${size} from scratch. Run /${NAME} before your message?`, {
        header: 'Cold cache',
        options: [TRIM_FIRST, SEND_AS_IS],
      })
      .catch(() => undefined)
    if (answer === SEND_AS_IS) return next(e)
    if (answer === undefined && dismissedFor !== expiresAt) {
      dismissedFor = expiresAt
      warnedFor = undefined
      return { drop: 'Not sent. Send it again to see the question once more.' }
    }

    let problem = ''
    if (answer === TRIM_FIRST) {
      try {
        // No compaction may start while a prompt is held. The lowered window makes the engine start its own
        // right after the prompt enters and before the model is called; session.compact below answers it.
        pending = {
          prompt: e,
          transcript: await leanTranscript($),
          window: await $.env.get('CLAUDE_CODE_AUTO_COMPACT_WINDOW'),
        }
        await $.env.set('CLAUDE_CODE_AUTO_COMPACT_WINDOW', '100000')
        return next(e)
      } catch (err) {
        await takePending($)
        problem = `/${NAME} failed: ${String(err)} `
      }
    }

    return { drop: `${problem}Not sent. Send the same message again and it goes as is.` }
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId === undefined && (await takePending($))) $.ui.log(`/${NAME} could not run before this message, the session carried on as it was.`)
    return next(e)
  })

  on('session.compact', async ($, e, next) => {
    if (pending && e.agentId === undefined) {
      if (e.trigger === 'precompute') return { skip: `/${NAME} is waiting` }
      const taken = await takePending($)
      const kept = taken ? fromPrompt(e.messages, taken.prompt) : []
      if (!taken || kept.length === 0) return { skip: `/${NAME}: your message was not found in the conversation, the session carries on as it was.` }
      return { messages: [{ role: 'user', text: taken.transcript, toolUses: [] }, ...kept] }
    }
    if (e.instructions?.trim() !== MARK) {
      const result = await next(e)
      if (e.agentId === undefined && result.skip === undefined) {
        summaryReadyIn = e.trigger === 'precompute' ? await $.session.id() : undefined
      }
      return result
    }
    summaryReadyIn = undefined
    return { messages: [{ role: 'user', text: await leanTranscript($), toolUses: [] }] }
  }).catch(($, e, next) =>
    // Falling through would run a real compaction, which sends the whole old context to the model.
    e.instructions?.trim() === MARK
      ? { skip: `/${NAME}: ${next.error.message}. The session is unchanged.` }
      : next(e),
  )
}
