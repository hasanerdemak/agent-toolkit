# git-guard

You can ask Claude to stage files by name and never skip a hook, and most of the time it will. This plugin stops the command when it does not.

| Command | What happens |
| --- | --- |
| `git add -A`, `--all`, `.`, `*` | Blocked. Claude is told to stage by name |
| `--no-verify`, `git commit -n` | Blocked. Claude is told to fix what the hook reports |
| A commit that contains a secret | You are asked, with the file, line and kind of secret. The secret itself is not shown |

It covers the Bash and PowerShell tools, including `git -C <path>`, `cd x && git ...` and chained commands. A commit message that only mentions `git add -A` is fine.

## What counts as a secret

- Private keys, and tokens of AWS, GitHub, GitLab, Anthropic, OpenAI, Slack, Google, Stripe, npm, Telegram and Azure Storage.
- Passwords in connection strings, unless they are a placeholder such as `${DB_PASSWORD}` or `postgres`.
- New files that usually hold secrets: `.env` and its variants (not `.env.example`), SSH keys, `.pfx`, `.p12`, `.ppk`, `.jks` and `.keystore` (not `debug.keystore`).

Only the lines a commit adds are checked. If you let a finding through, it is not asked again in that session. When nobody can answer, as in `claude -p`, the commit is blocked.

## Install

You need git and Claude Code 2.1.357 or later (tested on 2.1.357, on Windows).

```
/plugin install git-guard --marketplace hasanerdemak/agent-toolkit
```

or from a shell:

```
claude plugin marketplace add hasanerdemak/agent-toolkit
claude plugin install git-guard@agent-toolkit
```

Then restart Claude Code, or run `Developer: Reload Window` in VS Code.

## Good to know

- It prevents accidents and is not a security boundary. Commands you type yourself, git inside a script or `bash -c`, and commits made by `git merge` or `git rebase` are not checked.
- When a commit cannot be checked, it is not run. That happens when one command creates a repository and commits to it, or when the path comes from a variable set elsewhere. Claude is told to split the command or write the path out.
- A secret written and committed by the same command is not seen, because the check runs before the command does.
- Everything runs on your machine. The plugin sends nothing anywhere.

## Development

```
claude plugin test plugins/git-guard
claude plugin validate --strict plugins/git-guard
```
