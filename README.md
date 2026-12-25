# agent-toolkit

Things I build for working with coding agents.

## Plugins

| Plugin | What it does |
| --- | --- |
| [trim](plugins/trim) | Come back to a large Claude Code session cheaply after a long break |
| [git-guard](plugins/git-guard) | Stop Claude from staging everything, skipping git hooks or committing a secret |
| [markdown-to-pdf](plugins/markdown-to-pdf) | Turn a Markdown file into a professional PDF, with full Turkish character support |
| [cache-clock](plugins/cache-clock) | See how long the prompt cache of a large session still lives, before it is gone |
| [telegram-notify](plugins/telegram-notify) | Get a Telegram message through your own bot, when you ask or when a long task has finished |

Install a plugin from inside Claude Code:

```
/plugin install <plugin> --marketplace hasanerdemak/agent-toolkit
```

## License

[MIT](LICENSE)
