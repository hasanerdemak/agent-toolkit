import type { EngineInterface, Register } from 'claude-code'
import { gitCalls, type GitCall, type Shell } from './commands'
import { addedLines, grepLines, secretFile, secretIn, type Line } from './secrets'

type Finding = { where: string; rule: string; key: string }
type CommitArgs = { skipsHooks: boolean; isDryRun: boolean; isAll: boolean; paths: string[] }

const RISKY = /\bgit\b.*\b(add|stage|commit)\b/is
const EVERYTHING = new Set(['.', './', '.\\', '*', ':/', ':/.'])
const COMMIT_VALUES = new Set([
  '--message', '--file', '--author', '--date', '--template', '--reuse-message', '--reedit-message', '--fixup', '--squash',
  '--cleanup', '--trailer', '--pathspec-from-file',
])
const DIFF = ['diff', '-U0', '--no-color', '--no-ext-diff', '--no-textconv', '--src-prefix=a/', '--dst-prefix=b/']
const SHOWN = 5
// Windows refuses a command line above 32k characters.
const MAX_PATHS = 20_000
const STOP = 'No, stop the commit'
const COMMIT = 'Yes, commit anyway'

const STAGE_BY_NAME =
  'git-guard: staging everything at once is blocked, because files nobody looked at get committed that way. Check `git status`, then stage by name: `git add <file> <file>`.'
const KEEP_HOOKS =
  'git-guard: skipping git hooks is blocked. Run the command without `--no-verify`; if a hook fails, fix what it reports. If the user wants the hooks skipped, they can run the command themselves.'
const CHECK_FAILED = 'git-guard: its check failed, so this git command was not run. Try a simpler command, or ask the user to run it.'

// What the user let through, so a retry after a failed git hook does not ask again.
const allowed = new Set<string>()

const splitPaths = (args: string[]) => {
  const end = args.indexOf('--')
  return end < 0 ? { options: [...args], after: [] } : { options: args.slice(0, end), after: args.slice(end + 1) }
}

const readAdd = (args: string[]) => {
  const { options, after } = splitPaths(args)
  const has = (long: string, short: string) => options.some((o) => o === long || (/^-\w+$/.test(o) && o.includes(short)))
  const paths = [...options.filter((o) => !o.startsWith('-')), ...after]
  return {
    paths,
    isDryRun: has('--dry-run', 'n'),
    isForced: has('--force', 'f'),
    isEverything: has('--all', 'A') || options.includes('--no-ignore-removal') || paths.some((p) => EVERYTHING.has(p)),
  }
}

const readCommit = (args: string[]): CommitArgs => {
  const { options, after } = splitPaths(args)
  const found: CommitArgs = { skipsHooks: false, isDryRun: false, isAll: false, paths: after }
  while (options.length) {
    const option = options.shift() ?? ''
    if (!option.startsWith('-')) found.paths = [...found.paths, option]
    else if (COMMIT_VALUES.has(option)) options.shift()
    else if (option === '--no-verify') found.skipsHooks = true
    else if (option === '--dry-run') found.isDryRun = true
    else if (option === '--all') found.isAll = true
    else if (!option.startsWith('--')) {
      // Letters up to the first one that takes a value; the value is the rest of the word or the next one.
      const [, flags = '', takesNext] = /^-([^mFCctuS]*)([mFCct]$)?/.exec(option) ?? []
      if (flags.includes('n')) found.skipsHooks = true
      if (flags.includes('a')) found.isAll = true
      if (takesNext) options.shift()
    }
  }
  return found
}

const skipsHooks = ({ subcommand, args }: GitCall) =>
  subcommand === 'commit' ? readCommit(args).skipsHooks : splitPaths(args).options.includes('--no-verify')

const isAdd = ({ subcommand }: GitCall) => subcommand === 'add' || subcommand === 'stage'

const scan = async ($: EngineInterface, calls: GitCall[]) => {
  const findings = new Map<string, Finding>()
  const report = (where: string, rule: string, key: string) => findings.set(key, { where, rule, key })

  const git = async (location: string[], args: string[], okCodes = [0]) => {
    const run = await $.process.run(['git', '--no-optional-locks', '-c', 'core.quotepath=off', ...location, ...args], { timeoutMs: 60_000 })
    if (!okCodes.includes(run.exitCode)) throw new Error(run.stderr.trim().split('\n')[0] || `git ${args[0]} failed`)
    if (run.isStdoutTruncated) report('more than 4 MB of changes', 'only the first part was checked', `size:${location.join(' ')}`)
    return run.stdout
  }
  const checkFiles = (output: string) => {
    const files = output.split('\0').filter(Boolean)
    for (const file of files) if (secretFile(file)) report(file, 'file that usually holds secrets', `file:${file}`)
    return files
  }
  const checkLines = (lines: Line[]) => {
    for (const { path, line, text } of lines) {
      const secret = secretIn(text)
      if (secret) report(`${path}:${line}`, secret.rule, `${path}:${secret.value}`)
    }
  }
  const checkDiff = async (location: string[], args: string[]) => {
    checkFiles(await git(location, ['diff', '--name-only', '--diff-filter=ACR', '-z', ...args]))
    checkLines(addedLines(await git(location, [...DIFF, ...args])))
  }

  const adds: GitCall[] = []
  for (const call of calls) {
    if (isAdd(call)) adds.push(call)
    if (call.subcommand !== 'commit') continue
    const commit = readCommit(call.args)
    if (commit.isDryRun) continue

    await git(call.location, ['rev-parse', '--git-dir'])
    await checkDiff(call.location, ['--cached'])
    if (commit.isAll) await checkDiff(call.location, [])
    else if (commit.paths.length) await checkDiff(call.location, ['--', ...commit.paths])

    // Nothing an earlier `git add` in the same command names is staged yet.
    for (const { location, args } of adds.splice(0)) {
      const { paths, isForced, isDryRun } = readAdd(args)
      if (isDryRun) continue
      await checkDiff(location, ['--', ...paths])
      const ignored = isForced ? [] : ['--exclude-standard']
      const untracked = checkFiles(await git(location, ['ls-files', '--others', ...ignored, '-z', '--', ...paths]))
      while (untracked.length) {
        let size = 0
        const fits = untracked.findIndex((path) => (size += path.length + 3) > MAX_PATHS)
        const batch = untracked.splice(0, fits < 0 ? untracked.length : Math.max(fits, 1))
        checkLines(grepLines(await git(location, ['--literal-pathspecs', 'grep', '--no-index', '--no-color', '-I', '-n', '-z', '-e', '', '--', ...batch], [0, 1])))
      }
    }
  }
  return [...findings.values()].filter(({ key }) => !allowed.has(key))
}

const judge = async ($: EngineInterface, command: string, shell: Shell): Promise<string | undefined> => {
  if (!/\bgit\b/i.test(command)) return
  const home = (await $.env.get('USERPROFILE')) ?? (await $.env.get('HOME')) ?? '~'
  const calls = gitCalls(command, shell, await $.session.cwd(), home)

  if (calls.some((c) => isAdd(c) && readAdd(c.args).isEverything && !readAdd(c.args).isDryRun)) return STAGE_BY_NAME
  if (calls.some(skipsHooks)) return KEEP_HOOKS
  if (!calls.some((c) => c.subcommand === 'commit')) return

  let findings: Finding[]
  try {
    findings = await scan($, calls)
  } catch (err) {
    return `git-guard: could not check this commit for secrets (${err instanceof Error ? err.message : String(err)}). Nothing in this command was run. Do the steps before the commit in a call of their own, then run \`git commit\` with the repository's path written out.`
  }
  if (!findings.length) return

  const list = findings.slice(0, SHOWN).map(({ where, rule }) => `${where} (${rule})`)
  if (findings.length > SHOWN) list.push(`and ${findings.length - SHOWN} more`)
  const answer = await $.ui
    .ask(`This commit seems to contain secrets: ${list.join(', ')}. Commit anyway?`, { header: 'git-guard', options: [STOP, COMMIT] })
    .catch(() => undefined)
  if (answer === COMMIT) {
    for (const { key } of findings) allowed.add(key)
    return
  }
  const why = answer === undefined ? 'nobody confirmed it' : answer === STOP ? 'the user stopped it' : `the user answered: ${answer}`
  return `git-guard: this commit seems to contain secrets and ${why}. Nothing in this command was run. Found: ${list.join(', ')}. Take them out of the commit, or ask the user what to do.`
}

export const register: Register = (on) => {
  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    const deny = await judge($, e.command, 'bash')
    return deny === undefined ? next(e) : { deny }
  }).catch(($, e, next) => (next.called || !RISKY.test(e.command) ? next(e) : { deny: CHECK_FAILED }))

  on('tool.call', { tool: 'PowerShell' }, async ($, e, next) => {
    const deny = await judge($, e.command, 'powershell')
    return deny === undefined ? next(e) : { deny }
  }).catch(($, e, next) => (next.called || !RISKY.test(e.command) ? next(e) : { deny: CHECK_FAILED }))
}
