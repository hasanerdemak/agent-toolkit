# trim

Come back to a large Claude Code session cheaply after a long break.

`/trim` swaps the session's context for a lean transcript of the same conversation. Your messages and Claude's replies stay word for word; tool calls and their output go. Nothing is summarized, so there is no model call, and you carry on in the same session.

## Why

Claude Code's prompt cache expires after about an hour without a message. The first message after that processes the whole conversation again at full price. In a 400k token session on Opus 5.5, at API prices, that first message costs roughly:

| | Summary call | First message | Total |
| --- | --- | --- | --- |
| Do nothing | none | $3.20 | **$3.20** |
| `/compact` after the cache expired | $1.75 | $0.57 | **$2.32** |
| Idle compaction | $0.23 | $0.57 | **$0.80** |
| `/trim` | none | $0.54 | **$0.54** |

These are estimates based on one person's sessions. Idle compaction is Claude Code's own summary, written shortly before the cache expires; it needs a session above 200k tokens, an open session and a computer that is awake. On a subscription the same tokens count against your usage limit instead.

## When it runs

- **By itself:** when the cache has expired and the session is above 120k tokens, a dialog opens before your message is sent. *Yes* runs `/trim` and then sends your message, images included. *No* sends it as is. Closing the dialog sends nothing, and your next message brings the question back once more; close it again and the message after that goes as is.
- **By hand:** type `/trim` whenever you like.

If Claude Code has already written its own summary while you were away, the dialog stays closed and that summary is used.

## Continue an earlier session in a new one

`/trim:continue-session <words from the title>` finds an earlier session by its title and loads the same kind of lean transcript into the session you are in. Asking for it in your own words works too, for example "continue from the session about the login bug".

The search covers the current project first and every project if nothing matches. Case and accents do not matter. If several sessions match, you pick one from a list. The earlier session is not changed.

Claude runs the search and reads the transcript itself, so unlike `/trim` this does use the model: at most about 40k tokens of transcript.

## Install

You need Python 3 and Claude Code 2.1.287 or later (tested on 2.1.346, on Windows, in the VS Code extension).

```
/plugin install trim --marketplace hasanerdemak/agent-toolkit
```

or from a shell:

```
claude plugin marketplace add hasanerdemak/agent-toolkit
claude plugin install trim@agent-toolkit
```

Then restart Claude Code, or run `Developer: Reload Window` in VS Code.

## Good to know

- After the "Compacted" line you see the transcript and, if the dialog ran `/trim`, your message a second time. That is expected: Claude gets your message once, and everything above the line is out of the context. In VS Code a `<browser_instruction>` block may show up with it. The extension had attached that to your message for Claude in Chrome.
- Tool output is not carried over, so Claude may read some files again. The full log stays on disk and its path is at the top of the transcript.
- Images and documents you pasted into earlier messages are saved next to the session log, in a `trim-media` folder. The transcript names the file where each was attached, and Claude opens one with Read only when it needs it.
- The transcript starts with a list of the files changed, commits, pushes, issues and pull requests of the session.
- Skill texts and rule files do not come back, so nothing returns that the work no longer needs. After that list the transcript names the skills the session loaded and the rule files it read or Claude Code loaded for it (`SKILL.md`, `CLAUDE.md`, `AGENTS.md` and Markdown under a `.claude` folder), newest first. It tells Claude that their texts are gone, their rules still apply, and each is to be loaded again before a step it covers. `/trim:continue-session` names them as those of the earlier session.
- Very long conversations are cut at 160,000 characters, oldest messages first. A single message is cut at 8,000.
- If you would rather not have Claude Code summarize idle sessions, add `"idleCompaction": false` to `~/.claude/settings.json`. The plugin works either way.
- To run before a message, the plugin lowers Claude Code's auto-compact window for that one message. This is not an official route and an update may break it. If that happens your message still goes out and the session just stays large.
- Everything runs on your machine. The plugin sends nothing anywhere.

## Development

```
claude plugin test plugins/trim
claude plugin validate plugins/trim
python -m unittest discover -s plugins/trim/scripts
```
