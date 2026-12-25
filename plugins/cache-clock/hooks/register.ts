import type { EngineInterface, Register, Timer } from 'claude-code'

// The size from which trim offers a restart. Below it there is nothing worth doing about an expiry.
const MIN_TOKENS = 120_000
const MINUTE = 60_000

let timer: Timer | undefined
let shown: string | undefined
let isTurnRunning = false
// Claude Code wrote a summary in the background. The next cold message goes out with that, not with the whole context.
let isSummaryReady = false
let latest = 0

const show = ($: EngineInterface, text: string | undefined) => {
  if (text === shown) return
  shown = text
  $.ui.status(text)
}

const stopTimer = () => {
  timer?.cancel()
  timer = undefined
  return ++latest
}

const refresh = async ($: EngineInterface) => {
  const mine = stopTimer()
  // `claude -p` and Agent SDK runs have nobody to read the line; the VS Code panel is an SDK host too.
  if ((await $.env.get('CLAUDE_CODE_ENTRYPOINT'))?.startsWith('sdk')) return

  const { promptCache, context } = await $.session.usage()
  const now = await $.clock.now()
  if (mine !== latest) return

  // A compaction leaves no count until the next response, and uses up a waiting summary.
  if (context.tokens === undefined) isSummaryReady = false
  const { tokens = 0 } = context
  if (isTurnRunning || isSummaryReady || promptCache?.expiresAt === undefined || tokens < MIN_TOKENS) return show($, undefined)

  const size = `about ${Math.round(tokens / 1000)}k tokens from scratch`
  const left = promptCache.expiresAt - now
  if (left <= 0) return show($, `Prompt cache expired, next message: ${size}`)
  show($, `Prompt cache: ${Math.ceil(left / MINUTE)} min left, then ${size}`)
  timer = $.clock.after(left % MINUTE || MINUTE, () => void refresh($))
}

export const register: Register = (on) => {
  on('turn.start', async ($, e, next) => {
    if (e.agentId === undefined) {
      isTurnRunning = true
      await refresh($)
    }
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId === undefined) {
      isTurnRunning = false
      await refresh($)
    }
    return next(e)
  })

  on('session.measure', { changed: 'promptCache' }, async ($, e, next) => {
    await refresh($)
    return next(e)
  })

  // The only event once a /compact or /trim is in place, which leaves the line about a context that is gone.
  on('session.state', { status: 'idle' }, async ($, e, next) => {
    await refresh($)
    return next(e)
  })

  on('session.compact', async ($, e, next) => {
    const result = await next(e)
    if (e.agentId === undefined && result.skip === undefined) {
      isSummaryReady = e.trigger === 'precompute'
      await refresh($)
    }
    return result
  })

  // /clear is too quick for session.state to change, and the reading is still the old session's here.
  on('session.end', ($, e, next) => {
    stopTimer()
    isSummaryReady = false
    show($, undefined)
    return next(e)
  })
}
