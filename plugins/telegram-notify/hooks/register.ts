import type { EngineInterface, Register } from 'claude-code'

const sendFinished = async ($: EngineInterface) => {
  // For a worktree this is the main checkout, so a folder named after a branch is never sent.
  const root = (await $.session.repo())?.root
  // Outside a repository even the folder name can be personal, a home folder for example.
  const source = root?.split(/[\\/]/).findLast((part) => part !== '') ?? 'Claude Code'
  const run = await $.process
    .run(
      ['pwsh', '-NoProfile', '-NonInteractive', '-File', `${$.plugin.root}/scripts/send.ps1`, '-Source', source, '-Message', 'Task finished.'],
      { timeoutMs: 30_000 },
    )
    .catch(() => {
      throw new Error('PowerShell 7 (pwsh) could not be started, or sending took longer than 30 seconds.')
    })
  if (run.exitCode !== 0) throw new Error(run.stderr.trim().slice(-300) || `send.ps1 exited with code ${run.exitCode}.`)
}

export const register: Register = (on, options) => {
  if (options.notifyWhenDone !== true) return
  const minMs = Number(options.minMinutes) * 60_000

  on('turn.complete', ($, e, next) => {
    if (e.agentId === undefined && e.reason === 'answer' && e.durationMs >= minMs) {
      // Not awaited, so the turn never waits for Telegram. waitUntil only keeps a headless run open until it is sent.
      const sent = sendFinished($).catch((err) =>
        $.ui.toast(`No Telegram message was sent. ${err instanceof Error ? err.message : String(err)}`, { timeoutMs: 10_000 }),
      )
      $.session.waitUntil(sent, { label: 'telegram-notify' })
    }
    return next(e)
  })
}
