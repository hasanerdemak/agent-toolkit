export type Shell = 'bash' | 'powershell'

/** `location` holds git's own global options that pick the repository, ready to be passed on. */
export type GitCall = { subcommand: string; args: string[]; location: string[] }

type Item = string[] | '(' | ')'

const PREFIXES = new Set(['!', '{', 'then', 'do', 'else', 'elif', 'if', 'while', 'until', 'time', 'sudo', 'command', 'env', 'exec', 'nohup'])
const GO_BACK = new Set(['popd', 'pop-location'])
const CHANGE_DIR = new Set(['cd', 'chdir', 'pushd', 'set-location', 'push-location', 'sl'])
const LOCATION_OPTIONS = new Set(['-C', '--git-dir', '--work-tree'])
const OTHER_VALUE_OPTIONS = new Set(['-c', '--namespace', '--config-env', '--exec-path', '--super-prefix'])

/**
 * Splits a shell command into its simple commands, in order, with quotes removed. Heredocs, here-strings and
 * comments are dropped, and variables assigned in the same command are filled in; any other stays as written.
 */
export const parse = (source: string, shell: Shell, home: string): Item[] => {
  const isBash = shell === 'bash'
  const escape = isBash ? '\\' : '`'
  const text = source.replace(/\r\n/g, '\n')
  const vars = new Map([['HOME', home]])
  const items: Item[] = []
  let at = 0
  let heredocs: { end: string; tabs: boolean }[] = []

  const skipHeredocs = () => {
    for (const { end, tabs } of heredocs) {
      while (at < text.length) {
        const stop = text.indexOf('\n', at)
        const line = text.slice(at, stop < 0 ? undefined : stop)
        at = stop < 0 ? text.length : stop + 1
        if ((tabs ? line.replace(/^\t+/, '') : line) === end) break
      }
    }
    heredocs = []
  }

  const variable = () => {
    const found = /^\$(?:\{(\w+)\}|(\w+))/.exec(text.slice(at, at + 200))
    if (!found) return text.charAt(at++)
    at += found[0].length
    return vars.get(found[1] ?? found[2] ?? '') ?? found[0]
  }

  const substitution = () => {
    const end = isBash && text.startsWith('$((', at) ? text.indexOf('))', at) : -1
    if (end >= 0) at = end + 2
    else {
      at += 2
      commands(true)
    }
    return '$(…)'
  }

  const doubleQuoted = () => {
    let value = ''
    at++
    while (at < text.length && text[at] !== '"') {
      if (text[at] === escape) {
        const next = text[at + 1] ?? ''
        // Bash keeps a backslash that escapes nothing, as in "C:\repo".
        value += isBash && !'"\\$`\n'.includes(next) ? escape + next : next
        at += 2
      } else if (text.startsWith('$(', at)) value += substitution()
      else value += text[at] === '$' ? variable() : text[at++]
    }
    at++
    return value
  }

  const singleQuoted = () => {
    let value = ''
    at++
    while (at < text.length) {
      if (text[at] !== "'") value += text[at++]
      else if (!isBash && text[at + 1] === "'") {
        value += "'"
        at += 2
      } else break
    }
    at++
    return value
  }

  const commands = (nested: boolean) => {
    let words: string[] = []
    let word: string | undefined
    let isTarget = false

    const endWord = () => {
      if (word !== undefined && !isTarget) words.push(word)
      if (word !== undefined) isTarget = false
      word = undefined
    }
    const endCommand = () => {
      endWord()
      isTarget = false
      if (words.length) items.push(words)
      if (isBash) {
        for (const w of words) {
          const set = /^(\w+)=(.*)$/s.exec(w)
          if (!set) break
          vars.set(set[1] ?? '', set[2] ?? '')
        }
      } else {
        const [name = '', equals, value, ...more] = words
        if (equals === '=' && value !== undefined && !more.length && /^\$\w+$/.test(name)) vars.set(name.slice(1), value)
      }
      words = []
    }

    while (at < text.length) {
      const c = text.charAt(at)
      const hereString = isBash ? null : /^@(['"])[ \t]*\n/.exec(text.slice(at, at + 100))
      if (hereString) {
        const end = text.indexOf(`\n${hereString[1]}@`, at + hereString[0].length - 1)
        at = end < 0 ? text.length : end + 3
        word = (word ?? '') + '@'
      } else if (c === escape) {
        if (text[at + 1] !== '\n') word = (word ?? '') + (text[at + 1] ?? '')
        at += 2
      } else if (c === "'") word = (word ?? '') + singleQuoted()
      else if (c === '"') word = (word ?? '') + doubleQuoted()
      else if (c === '#' && word === undefined) {
        const end = text.indexOf('\n', at)
        at = end < 0 ? text.length : end
      } else if (text.startsWith('$(', at) || (!isBash && text.startsWith('@(', at))) word = (word ?? '') + substitution()
      else if (c === '$') {
        // The name on the left of a PowerShell assignment is not a use of the variable.
        const target = !isBash && word === undefined && !words.length ? /^\$(\w+)(?=\s*=)/.exec(text.slice(at, at + 200)) : null
        if (target) {
          word = target[0]
          at += target[0].length
          endWord()
        } else word = (word ?? '') + variable()
      } else if (isBash && /^<<-?(?!<)/.test(text.slice(at, at + 4)) && text[at - 1] !== '<') {
        const start = /^<<(-?)[ \t]*(?:'([^']*)'|"([^"]*)"|\\?([^\s;&|<>()]+))/.exec(text.slice(at, at + 200))
        endWord()
        if (start) heredocs.push({ end: start[2] ?? start[3] ?? start[4] ?? '', tabs: start[1] === '-' })
        at += start ? start[0].length : 2
      } else if (c === '<' || c === '>') {
        if (word !== undefined && (/^\d$/.test(word) || (!isBash && word === '*'))) word = undefined
        endWord()
        while ('<>&|'.includes(text[at] ?? ' ')) at++
        isTarget = true
      } else if (c === '&' && text[at + 1] === '>') at++
      else if (c === '\n') {
        endCommand()
        at++
        skipHeredocs()
      } else if (c === ' ' || c === '\t') {
        endWord()
        at++
      } else if (';|&'.includes(c) || (isBash ? c === '`' : c === '{' || c === '}')) {
        endCommand()
        at++
      } else if (c === '(') {
        endCommand()
        at++
        items.push('(')
        commands(true)
        items.push(')')
      } else if (c === ')') {
        endCommand()
        at++
        if (nested) return
      } else if (!isBash && c === '=' && words.length === 1 && word === undefined) {
        word = '='
        at++
        endWord()
      } else {
        word = (word ?? '') + c
        at++
      }
    }
    endCommand()
  }

  commands(false)
  return items
}

/** Every git call in the command, each with the directory it would run in, `cd` before it included. */
export const gitCalls = (source: string, shell: Shell, cwd: string, home: string): GitCall[] => {
  const isWindows = /^[a-z]:/i.test(cwd)
  const native = (path: string) => {
    const expanded = path.replace(/^~(?=$|[\\/])/, home)
    return isWindows ? expanded.replace(/^\/([a-z])(?=$|\/)/i, '$1:/').replace(/^([a-z]:)\/\//i, '$1/') : expanded
  }
  const calls: GitCall[] = []
  const outer: string[][] = []
  let here = ['-C', native(cwd)]
  let before = here

  for (const item of parse(source, shell, home)) {
    if (item === '(') outer.push(here)
    else if (item === ')') here = outer.pop() ?? here
    else {
      let i = item[1] === '=' ? 2 : 0
      while (PREFIXES.has(item[i] ?? '') || /^\w+=/.test(item[i] ?? '')) i++
      const program = (item[i] ?? '').toLowerCase()
      const rest = item.slice(i + 1)

      if (CHANGE_DIR.has(program) || GO_BACK.has(program)) {
        const to = GO_BACK.has(program) ? '-' : (rest.find((w) => w === '-' || !w.startsWith('-')) ?? home)
        const next = to === '-' ? before : [...here, '-C', native(to)]
        before = here
        here = next
      } else if (/(^|[\\/])git(\.exe)?$/.test(program)) {
        const location = [...here]
        let word = rest.shift()
        for (; word?.startsWith('-'); word = rest.shift()) {
          if (LOCATION_OPTIONS.has(word)) location.push(word, native(rest.shift() ?? ''))
          else if (OTHER_VALUE_OPTIONS.has(word)) rest.shift()
          else if (/^--(git-dir|work-tree)=/.test(word)) location.push(word)
        }
        if (word !== undefined) calls.push({ subcommand: word, args: rest, location })
      }
    }
  }
  return calls
}
