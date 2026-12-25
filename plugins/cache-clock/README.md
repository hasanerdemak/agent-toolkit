# cache-clock

See how long the prompt cache of a large Claude Code session still lives, before it is gone.

Claude Code keeps a session in a prompt cache for 5 minutes or an hour after each request. The first message after that processes the whole conversation again. This plugin puts one line by the prompt box while you are away from a large session:

| When | Line |
| --- | --- |
| The cache is alive | `Prompt cache: 42 min left, then about 221k tokens from scratch` |
| The cache has expired | `Prompt cache expired, next message: about 221k tokens from scratch` |

In a terminal it sits under the prompt and starts with `cache-clock:`. In the VS Code extension it sits directly above the prompt box and starts with `cache-clock plugin:`.

The line changes once a minute, also while nothing else happens. There is no popup, no dialog and no sound, and the plugin never sends a message or calls the model to keep the cache alive.

## When it shows

- The session holds at least 120k tokens. That is the size from which `trim` offers a restart; below it there is little to gain from acting before the expiry.
- No turn is running. The line goes when you send a message and comes back with the new time when Claude is done. Subagents do not change it.
- Claude Code has a reading. A new, resumed, cleared or just compacted session has none until its next response.
- Someone can read it. In `claude -p` and Agent SDK runs the plugin stays silent.

If Claude Code writes its own summary in the background while you are away, the line goes too: your next message then uses that summary and not the whole conversation.

## Together with trim

[trim](../trim) steps in after the expiry: it asks, on your next message, whether to swap the context for a lean transcript first. cache-clock covers the time before that. At the expiry only the text of its line changes, so trim's dialog is the only thing that asks you anything. Both name the same number of tokens. Each works without the other.

## Install

You need Claude Code 2.1.357 or later.

```
/plugin install cache-clock --marketplace hasanerdemak/agent-toolkit
```

or from a shell:

```
claude plugin marketplace add hasanerdemak/agent-toolkit
claude plugin install cache-clock@agent-toolkit
```

Then restart Claude Code, or run `Developer: Reload Window` in VS Code.

## Good to know

- The VS Code extension has a small clock of its own in the prompt box, with the minutes left and, when you point at it, a hint. cache-clock adds the number of tokens in plain sight, and brings the same to the terminal.
- The number is the size of the last request, so it is approximate. What you type next comes on top.
- Minutes are rounded up. "1 min left" can mean a few seconds.
- The time is Claude Code's own estimate of when the cache expires. The server can drop a cache earlier.
- Everything runs on your machine. The plugin sends nothing anywhere.

## What was tested

On Windows, with Claude Code 2.1.357 in a terminal and version 2.1.358 of the VS Code extension, in real sessions against a local stand-in for the API that reported 150k tokens:

- the countdown over a full 5 minute lifetime, the change at the expiry, and trim's dialog on the next message, on both;
- a running turn, `/compact` and `/clear`, on both;
- the start of a 1 hour lifetime, in the terminal;
- silence in `claude -p`.

Covered by automated tests only: the rest of the 1 hour countdown, subagents and the background summary. Not tested: macOS and Linux sessions, the desktop app, the mobile app, and a resumed session.

## Development

```
claude plugin test plugins/cache-clock
claude plugin validate --strict plugins/cache-clock
```
