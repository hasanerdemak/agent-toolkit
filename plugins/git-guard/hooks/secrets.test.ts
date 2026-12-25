import { expect, test } from 'claude-code/testing'
import { addedLines, grepLines, secretFile, secretIn } from './secrets'

// Put together here, so that no scanner takes this file for a leak.
const token = (...parts: string[]) => parts.join('')
const a = (n: number) => 'aB3'.repeat(n).slice(0, n)

const LEAKS: [string, string][] = [
  ['private key', token('-----BEGIN ', 'RSA PRIVATE KEY-----')],
  ['private key', token('-----BEGIN ', 'PRIVATE KEY-----')],
  ['AWS access key', token('id = AK', 'IAQ3EGRZ7KLMNOP2AB')],
  ['GitHub token', token('gh', 'p_', a(36))],
  ['GitHub token', token('github', '_pat_', a(82))],
  ['GitLab token', token('gl', 'pat-', a(20))],
  ['Anthropic key', token('KEY=sk', '-ant-api03-', a(40))],
  ['OpenAI key', token('sk', '-proj-', a(40))],
  ['Slack token', token('xo', 'xb-123456789012-', a(20))],
  ['Google API key', token('AI', 'za', a(35))],
  ['Stripe live key', token('sk', '_live_', a(24))],
  ['npm token', token('np', 'm_', a(36))],
  ['Telegram bot token', token('123456789', ':AA', a(33))],
  ['Azure storage key', token('AccountKey', '=', 'a'.repeat(86), '==')],
  ['connection string password', token('postgres://app:', 'hunter42@db.local/x')],
  ['connection string password', token('"Host=db;Username=app;Password', '=hunter42"')],
  ['connection string password', token('"Password', '=hunter42;Server=db"')],
]
for (const [rule, line] of LEAKS) {
  test(`finds: ${rule} in ${line.slice(0, 14)}`, () => {
    expect(secretIn(line)?.rule).toBe(rule)
  })
}

for (const line of [
  token('AK', 'IAIOSFODNN7EXAMPLE'),
  'postgres://postgres:postgres@localhost/dev',
  'postgres://app:${DB_PASSWORD}@db/x',
  '"Host=db;Username=app;Password=<your password>"',
  'var user = new User { Username = name, Password = dto.Password };',
  'const password = form.password',
  'https://example.com/a:b@c',
  '-----BEGIN PUBLIC KEY-----',
]) {
  test(`leaves alone: ${line.slice(0, 40)}`, () => {
    expect(secretIn(line)).toBe(undefined)
  })
}

test('knows files that hold secrets by name', () => {
  const paths = ['.env', 'api/.env.production', 'keys/id_ed25519', 'app/release.keystore', 'cert.PFX']
  expect(paths.filter(secretFile)).toEqual(paths)
  expect(['.env.example', 'env.ts', 'id_rsa.pub', 'android/app/debug.keystore', '.environment'].filter(secretFile)).toEqual([])
})

test('reads the added lines of a diff', () => {
  const diff = [
    'diff --git a/x.ts b/x.ts', '--- a/x.ts', '+++ b/x.ts', '@@ -3 +3,2 @@ fn', '-old', '+new', '+++ b/fake', '@@ -9,0 +11 @@', '+last',
    'diff --git a/y b y', '--- /dev/null', '+++ b/a b.txt\t', '@@ -0,0 +1 @@', '+one', '\\ No newline at end of file',
  ].join('\n')
  expect(addedLines(diff)).toEqual([
    { path: 'x.ts', line: 3, text: 'new' },
    { path: 'x.ts', line: 4, text: '++ b/fake' },
    { path: 'x.ts', line: 11, text: 'last' },
    { path: 'a b.txt', line: 1, text: 'one' },
  ])
})

test('reads the lines git grep prints', () => {
  expect(grepLines('a b.txt\x001\x00x:y\na b.txt\x002\x00\n')).toEqual([
    { path: 'a b.txt', line: 1, text: 'x:y' },
    { path: 'a b.txt', line: 2, text: '' },
  ])
})
