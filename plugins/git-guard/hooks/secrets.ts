const TOKENS: [string, RegExp][] = [
  ['private key', /-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----/],
  ['AWS access key', /\b(?:AKIA|ASIA)(?![A-Z2-7]{9}EXAMPLE)[A-Z2-7]{16}\b/],
  ['GitHub token', /\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{80,})/],
  ['GitLab token', /\bglpat-[\w-]{20,}/],
  ['Anthropic key', /\bsk-ant-[\w-]{20,}/],
  ['OpenAI key', /\bsk-(?:(?:proj|svcacct|admin)-[\w-]{20,}|[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20})/],
  ['Slack token', /\bxox[abeoprs]-[A-Za-z0-9-]{10,}/],
  ['Slack webhook', /hooks\.slack\.com\/services\/T\w+\/B\w+\/\w{16,}/],
  ['Google API key', /\bAIza[\w-]{35}/],
  ['Stripe live key', /\b[rs]k_live_[A-Za-z0-9]{20,}/],
  ['npm token', /\bnpm_[A-Za-z0-9]{36}\b/],
  ['Telegram bot token', /\b\d{8,10}:AA[\w-]{33}(?![\w-])/],
  ['Azure storage key', /AccountKey=[A-Za-z0-9+/]{86}==/],
]

const URL_PASSWORD = /\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|amqps?|mssql|sqlserver)(?:\+\w+)?:\/\/[^\s:/@'"]*:([^\s@'"]+)@/i
const FIELD_PASSWORD = /[;"']\s*(?:Password|Pwd)\s*=\s*([^;"'\s]+)/i
const CONNECTION_FIELD = /(?:^|[;"'\s:=])(?:Server|Host|Data Source|User Id|Uid|Username)\s*=[^;]*;|;\s*(?:Server|Host|Data Source|User Id|Uid|Username)\s*=/i
const PLACEHOLDER = /^(?:[$<{%*[(].*|x+|\.+|…|your.*|change.?me|example|password|passwd|pass|secret|postgres|root|admin|guest|test|user)$/i

const SECRET_FILE = /(?:^|\/)(?:\.env(?:\.[^/]+)?|id_(?:rsa|dsa|ecdsa|ed25519)|[^/]+\.(?:pfx|p12|jks|keystore|ppk))$/i
const HARMLESS_FILE = /\.(?:example|sample|template|dist|defaults)$|(?:^|\/)debug\.keystore$/i

export const secretFile = (path: string) => SECRET_FILE.test(path) && !HARMLESS_FILE.test(path)

export const secretIn = (line: string): { rule: string; value: string } | undefined => {
  for (const [rule, pattern] of TOKENS) {
    const found = pattern.exec(line)
    if (found) return { rule, value: found[0] }
  }
  const password = URL_PASSWORD.exec(line)?.[1] ?? (CONNECTION_FIELD.test(line) ? FIELD_PASSWORD.exec(line)?.[1] : undefined)
  return password !== undefined && !PLACEHOLDER.test(password) ? { rule: 'connection string password', value: password } : undefined
}

export type Line = { path: string; line: number; text: string }

/** The lines a `git diff -U0` adds. */
export const addedLines = (diff: string): Line[] => {
  const lines: Line[] = []
  let path = ''
  let line = 0
  let inHunk = false
  for (const text of diff.split('\n')) {
    const hunk = /^@@ -\S+ \+(\d+)/.exec(text)
    if (hunk) {
      line = Number(hunk[1])
      inHunk = true
    } else if (text.startsWith('diff --git ')) inHunk = false
    else if (inHunk && text.startsWith('+')) lines.push({ path, line: line++, text: text.slice(1) })
    else if (!inHunk && text.startsWith('+++ ')) path = text.slice(4).replace(/^b\//, '').replace(/\t$/, '')
  }
  return lines
}

/** The lines `git grep -n -z -e ''` prints. */
export const grepLines = (output: string): Line[] =>
  output.split('\n').flatMap((row) => {
    const [path = '', line, ...text] = row.split('\0')
    return line === undefined ? [] : [{ path, line: Number(line), text: text.join('\0') }]
  })
