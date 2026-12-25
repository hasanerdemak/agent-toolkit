import { expect, test } from 'claude-code/testing'

const STOP = 'No, stop the commit'
const COMMIT = 'Yes, commit anyway'
const SECRET = ['gh', 'p_', 'aB3'.repeat(12)].join('')
const diffOf = (path: string, line: string) => `diff --git a/${path} b/${path}\n--- a/${path}\n+++ b/${path}\n@@ -0,0 +7 @@\n+${line}\n`

type Repo = { staged?: string; unstaged?: string; untracked?: Record<string, string>; added?: string[]; fails?: string; answer?: string; hasNoCwd?: boolean }

const engine = (on: any, { staged = '', unstaged = '', untracked = {}, added = [], fails, answer, hasNoCwd }: Repo = {}) => {
  const seen = { ran: [] as string[], asked: [] as string[], git: [] as string[][] }
  on('env.get', () => ({ value: 'C:\\Users\\me' }))
  on('session.cwd', () => {
    if (hasNoCwd) throw new Error('gone')
    return { value: 'D:\\work' }
  })
  on('process.run', (_: unknown, e: any) => {
    const argv: string[] = e.argv
    seen.git.push(argv)
    const out = (stdout: string, exitCode = 0, stderr = '') => ({
      value: { exitCode, stdout, stderr, isStdoutTruncated: false, isStderrTruncated: false },
    })
    if (fails) return out('', 128, fails)
    if (argv.includes('ls-files')) return out(Object.keys(untracked).join('\0'))
    if (argv.includes('grep')) return out(Object.entries(untracked).map(([path, text]) => `${path}\x001\0${text}\n`).join(''))
    if (argv.includes('--name-only')) return out(argv.includes('--cached') ? added.join('\0') : '')
    if (argv.includes('diff')) return out(argv.includes('--cached') ? staged : unstaged)
    return out('.git')
  })
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => {
    const { question } = e.questions[0]
    seen.asked.push(question)
    if (answer === undefined) throw new Error('dismissed')
    return { result: { questions: e.questions, answers: { [question]: answer } } }
  })
  for (const tool of ['Bash', 'PowerShell']) {
    on('tool.call', { tool }, (_: unknown, e: any) => {
      seen.ran.push(e.command)
      return { result: { stdout: '', stderr: '', interrupted: false } }
    })
  }
  return seen
}
const run = ($: any, command: string, tool = 'Bash') => $.tool.call({ tool, command })

for (const command of [
  'git add -A', 'git add --all', 'git add .', 'git add -- .', 'git add *', 'git add -fA', 'git -C x add . && git commit -m x', 'git stage ./',
]) {
  test(`blocks staging everything: ${command}`, async ($, on) => {
    const seen = engine(on)
    expect((await run($, command)).deny).toContain('stage by name')
    expect(seen.ran).toEqual([])
  })
}

for (const command of ['git commit --no-verify -m x', 'git commit -nm x', 'git commit -anm x', 'git push --no-verify', 'git merge --no-verify x']) {
  test(`blocks skipping hooks: ${command}`, async ($, on) => {
    const seen = engine(on)
    expect((await run($, command)).deny).toContain('skipping git hooks')
    expect(seen.ran).toEqual([])
  })
}

for (const command of [
  'git add a.ts src/', 'git add -u', 'git add -n .', 'git push -n', 'git status', 'npm test',
  'git commit -m "docs: ban git add -A and --no-verify"', 'git commit -m --no-verify', 'git commit -mn', 'git commit -F - -- a.ts',
]) {
  test(`lets through: ${command}`, async ($, on) => {
    const seen = engine(on)
    expect((await run($, command)).deny).toBe(undefined)
    expect(seen.ran).toEqual([command])
    expect(seen.asked).toEqual([])
  })
}

test('PowerShell is guarded too', async ($, on) => {
  const seen = engine(on)
  expect((await run($, '$r = "D:\\x"; git -C $r add -A', 'PowerShell')).deny).toContain('stage by name')
  expect(seen.ran).toEqual([])
})

test('a staged secret asks, names the place and never the value', async ($, on) => {
  const seen = engine(on, { staged: diffOf('src/api.ts', `key = "${SECRET}"`), answer: STOP })
  const { deny } = await run($, 'git commit -m x')
  expect(seen.asked[0]).toContain('src/api.ts:7 (GitHub token)')
  expect(deny).toContain('the user stopped it')
  expect(seen.asked[0] + deny).not.toContain(SECRET)
  expect(seen.ran).toEqual([])
})

test('no one to ask means no commit', async ($, on) => {
  const seen = engine(on, { added: ['.env'] })
  expect((await run($, 'git commit -m x')).deny).toContain('nobody confirmed it')
  expect(seen.ran).toEqual([])
})

test('an approved finding is not asked again', async ($, on) => {
  const seen = engine(on, { staged: diffOf('test/key.ts', SECRET), answer: COMMIT })
  await run($, 'git commit -m x')
  await run($, 'git commit -m x')
  expect(seen.asked.length).toBe(1)
  expect(seen.ran.length).toBe(2)
})

test('add and commit in one command checks what is not staged yet', async ($, on) => {
  const seen = engine(on, { untracked: { 'new.ts': SECRET, '.env': 'A=1' }, answer: STOP })
  await run($, 'git add new.ts .env && git commit -m x')
  expect(seen.asked[0]).toContain('new.ts:1 (GitHub token)')
  expect(seen.asked[0]).toContain('.env (file that usually holds secrets)')
})

test('commit -a and commit with paths check unstaged changes', async ($, on) => {
  const seen = engine(on, { unstaged: diffOf('a.ts', SECRET), answer: STOP })
  await run($, 'git commit -am x')
  await run($, 'git commit a.ts -m x')
  expect(seen.asked.length).toBe(2)
})

test('the commit is checked in the repository it runs in', async ($, on) => {
  const seen = engine(on)
  await run($, 'cd /d/other && git -C sub commit -m x')
  for (const argv of seen.git) expect(argv.join(' ')).toContain('-C D:\\work -C d:/other -C sub')
})

test('a commit that cannot be checked is not run', async ($, on) => {
  const seen = engine(on, { fails: 'fatal: not a git repository' })
  expect((await run($, 'git init && git add a && git commit -m x')).deny).toContain('fatal: not a git repository')
  expect(seen.ran).toEqual([])
})

test('a broken guard stops git commands and nothing else', async ($, on) => {
  const seen = engine(on, { hasNoCwd: true })
  expect((await run($, 'git commit -m x')).deny).toContain('its check failed')
  await run($, 'git status')
  expect(seen.ran).toEqual(['git status'])
})
