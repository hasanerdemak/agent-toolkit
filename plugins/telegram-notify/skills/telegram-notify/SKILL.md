---
name: telegram-notify
description: Use when the user asks, in any language, to be messaged or notified on Telegram, now or when the current task is done, e.g. "send me a telegram message", "notify me on telegram when you finish", "send this file to my telegram". Sends a text, and optionally a video or file, to the user's own chat through their own bot.
---

# Telegram Notify

Sends a message to the user's own Telegram chat through their own bot. Works from any folder.

## When to send

- Only when the user asked for it in this session: a direct request, or "tell me on Telegram when it is done" for a task in progress. Never as a side effect of other work.
- Never put a secret, token, connection string or personal data in a message or an attached file. Telegram is an external service.

## How to send

Run the script with PowerShell 7:

```
pwsh -NoProfile -File "${CLAUDE_PLUGIN_ROOT}/scripts/send.ps1" -Message "<text>"
```

- For text with several lines or quotes, write it to a temporary file first and pass `-MessageFile <path>` instead of `-Message`.
- Every message starts with its source in bold, `[<repo>]`: the top folder of the git repository of the current directory, or the folder name outside one. Pass `-Source <name>` when the user wants another label, or when that folder is a worktree with a meaningless name.
- A long message is split into several, each with the header. Code blocks and formatting carry on across the parts.
- `-VideoFile <path>` sends a video after the message, `-DocumentFile <path>` any file, unchanged. Telegram lets bots upload 50 MB at most; the script refuses a larger file before it sends anything.
- `-DryRun` prints the converted HTML and sends nothing.
- Success prints `Sent to Telegram (...)`. Anything else is a failure: report the line as it is.

## Formatting

Write the message in Markdown. Telegram has no headings or lists, so the script maps them:

| Write | Shows as |
|---|---|
| `# Title` | bold, underlined line |
| `## Section` (and deeper) | bold line |
| `**text**` | bold |
| `*text*` | italic |
| `~~text~~` | strikethrough |
| `` `code` `` | inline code |
| ```` ``` ```` fenced block | preformatted block |
| `- item` / `* item` (indent 2 spaces to nest) | `• item` |
| `1. item` | `1. item` |
| `> text` | quote block |
| `[label](https://...)` | link |
| `---` | separator line |

Anything else (tables, images, HTML) arrives as literal text, so do not use it. `<`, `>` and `&` are escaped for you.

Write in the language of the conversation and keep it readable on a phone:

- One result needs one sentence and no structure.
- For anything longer, open with the outcome, then use `##` sections or a list.
- Bold only what the eye must catch: a failure, a number, something the user has to do.
- Put identifiers, file names and commands in `` `code` ``.

## Credentials

- They live in `~/.secrets/telegram`, or in the folder that `TELEGRAM_NOTIFY_DIR` names: `bot-token.txt` and `chat-id.txt`. The script finds the chat id itself on first use and saves it there.
- Never read, print, copy or log either file. Only the script reads them.
- `Token file not found or empty`: ask the user to create a bot with @BotFather and to put its token in that file themselves, not in the chat.
- `No private chat found`: ask the user to open the bot in Telegram, press Start and send it any message, then try once more.
- `401` or `Unauthorized`: the token was revoked. Ask the user to put the new one from @BotFather in the token file.
