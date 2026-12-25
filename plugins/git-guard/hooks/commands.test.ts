import { expect, test } from 'claude-code/testing'
import { gitCalls, type Shell } from './commands'

const calls = (command: string, shell: Shell = 'bash', cwd = 'D:\\work') =>
  gitCalls(command, shell, cwd, 'C:\\Users\\me').map(({ subcommand, args, location }) => [
    [subcommand, ...args].join(' '),
    location.filter((part) => part !== '-C').join(' > '),
  ])

for (const [name, command, expected] of [
  ['chained commands', 'npm test && git add a.ts; git commit -m "x y"', [['add a.ts', 'D:\\work'], ['commit -m x y', 'D:\\work']]],
  ['prefixes and git.exe', 'if true; then FOO=1 sudo /usr/bin/git add a; fi; git.exe push', [['add a', 'D:\\work'], ['push', 'D:\\work']]],
  ['global options', 'git -c user.name=x --no-pager -C sub add a', [['add a', 'D:\\work > sub']]],
  ['git dir options', 'git --git-dir=x/.git --work-tree y commit', [['commit', 'D:\\work > --git-dir=x/.git > --work-tree > y']]],
  ['cd before git', 'cd app && cd src && git add a', [['add a', 'D:\\work > app > src']]],
  ['a subshell keeps its cd', '(cd app; git add a); git add b', [['add a', 'D:\\work > app'], ['add b', 'D:\\work']]],
  ['cd - and popd', 'cd app; cd -; git add a; pushd app; popd; git add b', [['add a', 'D:\\work'], ['add b', 'D:\\work']]],
  ['Git Bash and home paths', 'git -C /c/repo add a; git -C ~/repo add b; git -C "$HOME/repo" add c', [['add a', 'D:\\work > c:/repo'], ['add b', 'D:\\work > C:\\Users\\me/repo'], ['add c', 'D:\\work > C:\\Users\\me/repo']]],
  ['a variable set in the command', 'repo="/d/my repo"; git -C "$repo" add a', [['add a', 'D:\\work > d:/my repo']]],
  ['redirects', 'git add a > /dev/null 2>&1 && git push &>log', [['add a', 'D:\\work'], ['push', 'D:\\work']]],
  ['line continuation', 'git add \\\n  a \\\n  b', [['add a b', 'D:\\work']]],
  ['text that only mentions git', `echo "git add -A"; echo 'x; git add -A' # git add -A`, []],
  ['a heredoc body', "cat <<'EOF' > notes\ngit add -A\nit's\nEOF\ngit add a", [['add a', 'D:\\work']]],
  ['a heredoc message', "git commit -m \"$(cat <<'EOF'\nfix: don't run `git add -A` (ever)\nEOF\n)\" && git push", [['commit -m $(…)', 'D:\\work'], ['push', 'D:\\work']]],
  ['a command substitution', 'out=$(git add -A)', [['add -A', 'D:\\work']]],
  ['arithmetic', 'echo $((1<<2))\ngit add -A', [['add -A', 'D:\\work']]],
] as const) {
  test(`bash: ${name}`, () => {
    expect(calls(command)).toEqual(expected as any)
  })
}

for (const [name, command, expected] of [
  ['paths, call operator and assignment', '& "C:\\Git\\cmd\\git.exe" -C D:\\x add a; $out = git commit -m "a `"b`""', [['add a', 'D:\\work > D:\\x'], ['commit -m a "b"', 'D:\\work']]],
  ['a variable set in the command', '$repo = "c:\\my repo"\ngit -C $repo add a', [['add a', 'D:\\work > c:\\my repo']]],
  ['Set-Location', "Set-Location -LiteralPath 'it''s'; git add a", [['add a', "D:\\work > it's"]]],
  ['script blocks', 'if ($ok) { git add -A } else { git push }', [['add -A', 'D:\\work'], ['push', 'D:\\work']]],
  ['a here-string message', "git commit -m @'\nfix: it's not `git add -A`\n'@\ngit push", [['commit -m @', 'D:\\work'], ['push', 'D:\\work']]],
  ['redirects and continuation', 'git add a `\n  b *> $null', [['add a b', 'D:\\work']]],
] as const) {
  test(`powershell: ${name}`, () => {
    expect(calls(command, 'powershell')).toEqual(expected as any)
  })
}

test('paths stay as they are outside Windows', () => {
  expect(calls('git -C /c/repo add a', 'bash', '/work')).toEqual([['add a', '/work > /c/repo']])
})
