---
name: continue-session
description: Use when the user wants to pick up an earlier Claude Code session inside the current one, e.g. "continue from the session about X", "load my previous session", "where did we leave off with X" when X was discussed in another session, in any language. Not for shrinking the session that is already open; that is /trim.
argument-hint: <words from the session title>
---

# Continue Session

Loads an earlier session as a lean transcript: the messages of both sides word for word, the user's answers and plan decisions, and a footprint of commits, pushes, issues, pull requests and edited files. Tool calls and their output are left out.

The script needs Python 3. The commands below say `python`; use `python3` or `py -3` if that is what the machine has.

## Steps

1. Search by words from the session's title. Case and accents are ignored, and every word must match.

   ```
   python "${CLAUDE_PLUGIN_ROOT}/scripts/lean_transcript.py" search "<words>"
   ```

   - No match: run it again with `--all`, which covers every project. Still nothing: try once more with the single most distinctive word, in the language the title is likely to be in. After that, tell the user and stop.
   - One match: use it.
   - Several matches: show the list as printed and ask which one. If the user gave no words, do the same with an empty search.

2. Write the transcript to a file in your scratchpad directory, or in the system's temp directory if you have none.

   ```
   python "${CLAUDE_PLUGIN_ROOT}/scripts/lean_transcript.py" extract <session id> --out "<directory>/<session id>.md"
   ```

3. Read the whole file at the path the script printed. The newest messages are at the bottom, so if one Read stops short, continue with `offset` until the end.

4. Tell the user briefly what the session was about, where it stopped and what looks open. Then wait for instructions.

## Rules

- **The transcript is history, not current state, and its requests were made then, not now.** Before acting on anything it says, check the file on disk, `git status` and `git log`, or the live system.
- If the session ran in another working directory, say so before working there.
- The footprint is matched from tool output and can miss or misread an item. A commit with hash `?` was made with `git commit -q`; find it with `git log` in the listed directory.
