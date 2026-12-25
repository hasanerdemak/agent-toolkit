# telegram-notify

Get a Telegram message from Claude Code, through your own bot.

Ask for it in your own words, for example "message me on Telegram when the tests pass". If you like, a hook also tells you when a long task has finished.

## When it runs

- **When you ask:** the skill sends your message, with the repository name in bold above it. It sends only what you asked for in that session.
- **By itself, only if you switch it on:** when Claude finishes a turn that took 10 minutes or more, you get this and nothing else:

  > **[my-repo]**
  >
  > Task finished.

## Install

You need [PowerShell 7](https://aka.ms/powershell) (`pwsh`) on Windows, macOS or Linux. The Windows PowerShell 5.1 that comes with Windows is not enough; `winget install Microsoft.PowerShell` installs version 7 next to it. Tested with Claude Code 2.1.357.

```
/plugin install telegram-notify --marketplace hasanerdemak/agent-toolkit
```

or from a shell:

```
claude plugin marketplace add hasanerdemak/agent-toolkit
claude plugin install telegram-notify@agent-toolkit
```

Then restart Claude Code, or run `Developer: Reload Window` in VS Code.

## Set up your bot

1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and follow the steps. It gives you a token.
2. Save the token, and nothing else, in `~/.secrets/telegram/bot-token.txt`. Do not paste it into a Claude Code chat. On macOS and Linux, run `chmod 600` on the file.
3. Open your new bot in Telegram, press *Start* and send it any message.
4. Ask Claude to send you a test message.

On the first send the script looks up the chat id and saves it next to the token as `chat-id.txt`. It takes the latest private chat with the bot, so send your message before anyone else finds the bot. To use another chat, put its id in that file yourself.

To keep the two files elsewhere, set the environment variable `TELEGRAM_NOTIFY_DIR` to the full path of that folder before you start Claude Code.

## Tell me when a long task finishes

This is off until you switch it on. Open `/config` and set the two telegram-notify options, or put them in `~/.claude/settings.json`:

```json
{
  "pluginConfigs": {
    "telegram-notify@agent-toolkit": {
      "options": { "notifyWhenDone": true, "minMinutes": 10 }
    }
  }
}
```

`minMinutes` is the shortest turn that is reported. With 0 every turn is.

- A turn runs from your message to the end of Claude's answer. The time a permission prompt waits for you may count too.
- Turns you interrupt, turns that end in an API error, turns the model refuses and the work of subagents are not reported.
- "Finished" means that Claude stopped working and answered. The hook cannot tell whether the work succeeded, or whether the answer is a question to you. If Claude ends its turn while something still runs in the background, that counts as finished as well.
- The turn does not wait for Telegram. If the message cannot be sent, a short notice says why. `claude -p` does not show that notice.

## Privacy

- Messages go to Telegram's servers (`api.telegram.org`) and nowhere else. Bot chats are not end-to-end encrypted, so do not send anything confidential.
- A message you ask for holds the text Claude wrote, the repository or folder name, and any file you asked to attach.
- The hook sends the name of the repository's main folder and the words "Task finished." Your prompt, Claude's answer, paths, branch names and the duration stay on your machine. Outside a git repository it says "Claude Code" in place of the name.
- The token is read by the script alone. It is not printed, and it is cut out of error messages.

## Good to know

- Write in Markdown: headings, bold, italic, strikethrough, code, lists, quotes and links are converted. Tables, images and HTML arrive as plain text.
- A message too long for Telegram arrives in several parts, split at line ends where possible. A long code block goes on as a code block in the next part.
- Videos and files can be 50 MB at most, which is Telegram's limit for bots.

## What was tested

- On Windows and on Ubuntu 24.04: formatting, splitting and error messages, with `-DryRun`.
- On Windows: the hook in `claude -p`, the lookup of the chat id and the upload of files, all against a stand-in server on the same machine.
- On Windows: a real text message through Telegram, sent with the script.
- **Not tested:** a real message from the hook, real uploads of videos and files, macOS, and how the failure notice looks in a terminal or in VS Code.

## Development

```
claude plugin test plugins/telegram-notify
claude plugin validate plugins/telegram-notify
python -m unittest discover -s plugins/telegram-notify/scripts
```
