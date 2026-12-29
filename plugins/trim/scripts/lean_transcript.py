import argparse
import base64
import hashlib
import json
import mmap
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

PROJECTS = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
DROP_TAGS = re.compile(
    r"<(system-reminder|browser_instruction|ide_opened_file|local-command-stdout|local-command-stderr|local-command-caveat)>.*?</\1>",
    re.S,
)
TASK_NOTE = re.compile(r"<task-notification>.*?</task-notification>", re.S)
TITLE_TAIL = 262144
NOTE_RESULT_MAX = 600
BACKGROUND_SHOWN = 5
SKIP_TYPE = re.compile(r'\{"type":"(?!user"|assistant"|system")')
SELF_MARK = "# Lean transcript of this session"
EARLIER_MARK = "# Lean transcript of an earlier session"
CURRENT_SESSION = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
SELF_COMMANDS = re.compile(r"^/(?:trim:)?trim(?![\w:-])|^/compact __trim__")
MEDIA_DIR = "trim-media"
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "application/pdf": "pdf", "text/plain": "txt"}
DOCS_SHOWN = 30
INSTRUCTION_NAMES = {"skill.md", "claude.md", "agents.md"}
READ_CMD = re.compile(r"^\s*(?:cat|head|tail|less|more|type|get-content|gc|sed\s+-n)\s", re.I)
MD_PATH = re.compile(r"\"([^\"]+\.md)\"|'([^']+\.md)'|([^\s\"'|;&<>()]+\.md)\b", re.I)


def last_string_value(mm, key):
    pos = mm.rfind(b'"' + key + b'":"')
    if pos < 0:
        return None
    start = pos + len(key) + 3
    try:
        value, _ = json.JSONDecoder().raw_decode(mm[start : start + 2000].decode("utf-8", "ignore"))
        return value
    except ValueError:
        return None


def first_prompt(path):
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for i, line in enumerate(fh):
            if i > 400:
                break
            if '"type":"user"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            text = user_text(o)
            if text:
                return text.replace("\n", " ")[:80]
    return "(untitled)"


def title_of(path):
    size = path.stat().st_size
    if size == 0:
        return None
    with open(path, "rb") as fh:
        # Claude Code re-appends the title entries as the session grows, so they sit in the tail.
        fh.seek(max(0, size - TITLE_TAIL))
        tail = fh.read()
        title = last_string_value(tail, b"customTitle") or last_string_value(tail, b"aiTitle")
        if title or size <= TITLE_TAIL:
            return title or last_string_value(tail, b"summary")
        with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            return last_string_value(mm, b"customTitle") or last_string_value(mm, b"aiTitle") or last_string_value(mm, b"summary")


def fold(text):
    """Case and accents are ignored; the dotless i has no decomposition of its own."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def cmd_search(args):
    words = fold(args.query).split()
    dirs = [p for p in PROJECTS.iterdir() if p.is_dir()]
    encoded = re.sub(r"[^a-zA-Z0-9]", "-", os.getcwd()).lower()
    here = [p for p in dirs if p.name.lower() == encoded]
    if here and not args.all:
        dirs = here
    found = []
    for path in (f for d in dirs for f in d.glob("*.jsonl")):
        if path.stem == CURRENT_SESSION or path.stat().st_size == 0:
            continue
        title = title_of(path) or first_prompt(path)
        if all(w in fold(title) for w in words):
            found.append((path.stat().st_mtime, title, path))
    if not found:
        print("No matching session.")
        return
    found.sort(key=lambda f: f[0], reverse=True)
    for i, (mtime, title, path) in enumerate(found[: args.limit], 1):
        when = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        project = f" | {path.parent.name}" if dirs is not here else ""
        print(f"{i}. {title} | {when} | {path.stem}{project}")
    if len(found) > args.limit:
        print(f"... and {len(found) - args.limit} more. Use more words to narrow it down.")


def task_note(m):
    def tag(name):
        found = re.search(rf"<{name}>(.*?)</{name}>", m.group(0), re.S)
        return found.group(1).strip() if found else ""

    result = tag("result")
    if len(result) > NOTE_RESULT_MAX:
        result = result[:NOTE_RESULT_MAX] + " …[shortened]"
    return f"[Background notification | {tag('status') or '?'}] {tag('summary')}" + (f"\n{result}" if result else "")


def user_text(o):
    if o.get("isMeta") or o.get("isSidechain"):
        return ""
    content = o.get("message", {}).get("content")
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        parts = [b.get("text", "") for b in content if b.get("type") == "text"]
    else:
        return ""
    text = TASK_NOTE.sub(task_note, DROP_TAGS.sub("", "\n".join(parts))).strip()
    cmd = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
    if cmd:
        cmd_args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        text = f"{cmd.group(1).strip()} {cmd_args.group(1).strip() if cmd_args else ''}".strip()
    return text


ASK_BOILERPLATE = re.compile(
    r"^(?:Your questions have been answered|The user answered): |"
    r"\.? (?:You can now continue with these answers in mind|Read the answers carefully)\b.*$",
    re.S,
)
REJECTED = "The user doesn't want to proceed with this tool use"
REJECT_REASON = re.compile(r"the user said:\s*(.+?)(?:\n\nNote:|$)", re.S)


def decision_turns(o, uses):
    """What the user decided through a tool: question answers, plan verdicts and refused calls."""
    content = o.get("message", {}).get("content")
    for b in content if isinstance(content, list) else []:
        if b.get("type") != "tool_result":
            continue
        name, inp = uses.get(b.get("tool_use_id"), ("", {}))
        res = result_text(b).strip()
        if res.startswith(REJECTED):
            # The same text covers a call stopped with Esc mid-run, which is no verdict on it.
            if "stopped while running" in res:
                continue
            reason = REJECT_REASON.search(res)
            if name == "ExitPlanMode":
                what = inp.get("plan") or "(plan text not in the log)"
            elif name == "AskUserQuestion":
                what = "\n".join(q.get("question", "") for q in inp.get("questions") or [])
            else:
                what = first_line(str(inp.get("command") or inp.get("file_path") or ""))
            note = f"\nReason: {reason.group(1).strip()}" if reason else ""
            yield "USER REFUSED", f"{name}{note}\n{what}".strip()
        elif b.get("is_error"):
            continue
        elif name == "AskUserQuestion" and res:
            yield "USER ANSWERED", ASK_BOILERPLATE.sub("", res)
        elif name == "ExitPlanMode" and "approved" in res[:80]:
            yield "USER APPROVED THE PLAN", res.partition("\n\n")[2] or inp.get("plan") or res


def queued_prompt(o):
    """A message typed while the assistant was working is stored as an attachment, not as a user entry."""
    a = o.get("attachment") or {}
    if a.get("type") != "queued_command" or (a.get("origin") or {}).get("kind") != "human":
        return None
    return a.get("prompt")


def saved_media(content, folder):
    """Pasted images and documents exist only inside the transcript, so they go to disk where Read can open them."""
    notes = []
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict) or b.get("type") not in ("image", "document"):
            continue
        kind = "Image" if b["type"] == "image" else "Document"
        src = b.get("source") or {}
        try:
            if src.get("type") == "base64":
                data = base64.b64decode(src.get("data") or "")
            elif src.get("type") == "text":
                data = (src.get("data") or "").encode("utf-8")
            else:
                raise ValueError(src.get("type"))
            # Named by content, so the copy of a message on both sides of a /trim boundary maps to one file.
            target = folder / f"{hashlib.sha256(data).hexdigest()[:16]}.{EXTENSIONS.get(src.get('media_type'), 'bin')}"
            if not target.exists():
                folder.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            notes.append(f"[{kind} attached to this message, saved as `{target}`. Open it with Read if you need it.]")
        except (ValueError, OSError):
            notes.append(f"[{kind} attached to this message. It could not be saved; the full transcript still holds it.]")
    return notes


def is_self_extract(o):
    content = o.get("message", {}).get("content")
    if isinstance(content, list):
        content = next((b.get("text", "") for b in content if b.get("type") == "text"), "")
    return o.get("type") == "user" and isinstance(content, str) and content.startswith(SELF_MARK)


def resolve(session_id):
    found = list(PROJECTS.glob(f"*/{session_id}.jsonl"))
    if not found:
        sys.exit(f"No transcript file found for {session_id}.")
    return max(found, key=lambda f: f.stat().st_mtime)


COMMIT_RE = re.compile(r"^\[([^\]\s]+)(?: \(root-commit\))? ([0-9a-f]{7,40})\] (.+)$", re.M)
PUSH_TO_RE = re.compile(r"^To (\S+)", re.M)
PUSH_REF_RE = re.compile(r"^\s*(?:[+*]?\s*)?(\[new branch\]|[0-9a-f]{7,40}\.\.\.?[0-9a-f]{7,40})\s+(\S+) -> (\S+)", re.M)
GIT_C_RE = re.compile(r"git\s+-C\s+(\"[^\"]+\"|'[^']+'|\S+)")
CD_RE = re.compile(r"(?:^|[;&|]\s*)(?:cd|Set-Location|Push-Location)\s+(\"[^\"]+\"|'[^']+'|\S+)", re.I | re.M)
BRANCH_CMD_RE = re.compile(r"git\b[^\n]*\b(?:worktree\s+add|switch\s+-c|checkout\s+-b)\b")
WORKITEM_URL_RE = re.compile(r"dev\.azure\.com/[^\s)>\]]*?_workitems/edit/(\d+)")
PR_URL_RE = re.compile(r"dev\.azure\.com/[^\s)>\]]*?/pullrequest/(\d+)")
GIT_COMMIT_RE = re.compile(r"(?:^|&&|;|\|\||\()\s*git\b(?:\s+-C\s+(?:\"[^\"]+\"|'[^']+'|\S+))?\s+commit\b", re.M)
COMMIT_MSG_RE = re.compile(r"[^\n]*?\s-\w*m\s*([\"'])(?:\$\(cat\s*<<-?\s*['\"]?\w+['\"]?[^\n]*\n)?(.*?)\1", re.S)
COMMIT_HEREDOC_RE = re.compile(r"[^\n]*?-F\s+-\s*<<-?\s*['\"]?\w+['\"]?[^\n]*\n\s*([^\n]+)")
GH_URL_RE = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/(pull|issues)/(\d+)")
GH_CREATE_RE = re.compile(r"\bgh\s+(?:pr|issue)\s+create\b")
GH_MERGE_RE = re.compile(r"\bgh\s+pr\s+merge\s+(\d+)")


def result_text(block):
    c = block.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
    return ""


def first_line(cmd, limit=220):
    line = next((ln.strip() for ln in cmd.splitlines() if ln.strip()), "")
    return line[:limit] + ("…" if len(line) > limit else "")


def repo_hint(cmd, cwd):
    m = GIT_C_RE.search(cmd) or CD_RE.search(cmd)
    if not m:
        return cwd
    hint = m.group(1).strip("\"'")
    if hint.startswith("$"):
        var = re.search(r"\$" + re.escape(hint[1:].strip("{}")) + r"\s*=\s*(\"[^\"]+\"|'[^']+')", cmd)
        return var.group(1).strip("\"'") if var else cwd
    return hint


def matching_line(cmd, pattern, limit=220):
    line = next((ln.strip() for ln in cmd.splitlines() if pattern.search(ln)), first_line(cmd))
    m = pattern.search(line)
    start = max(0, m.start() - 80) if m else 0
    piece = line[start : start + limit]
    return ("…" if start else "") + piece + ("…" if start + limit < len(line) else "")


def local_day(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    except (ValueError, AttributeError):
        return None


def quiet_commits(cmd, res):
    """Commits made with `git commit -q`: subject from the command, hash only if a later `git log` printed it."""
    found = []
    for m in GIT_COMMIT_RE.finditer(cmd):
        tail = cmd[m.end() : m.end() + 2000]
        msg = COMMIT_MSG_RE.match(tail)
        heredoc = COMMIT_HEREDOC_RE.match(tail)
        if msg:
            subject = msg.group(2).strip().splitlines()[0] if msg.group(2).strip() else ""
        elif heredoc:
            subject = heredoc.group(1).strip()
        elif "--amend" in tail.split("\n", 1)[0]:
            continue
        else:
            subject = ""
        sha = re.search(r"^([0-9a-f]{7,12}) " + re.escape(subject[:40]), res, re.M) if subject else None
        found.append((sha.group(1) if sha else "?", subject or "(message not readable from the command)"))
    return found


def tag_item(table, key, tag=None):
    tags = table.setdefault(key, [])
    if tag and tag not in tags:
        tags.append(tag)


def footprint(entries):
    uses, files, days, skills = {}, [], set(), []
    commits, pushes, branches, background, cards, prs = [], [], [], [], {}, {}
    for o in entries:
        day = local_day(o.get("timestamp"))
        if day and o.get("type") in ("user", "assistant"):
            days.add(day)
        if o.get("type") == "user":
            text = user_text(o)
            if text.startswith("/") and text.split()[0] not in skills:
                skills.append(text.split()[0])
        content = o.get("message", {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            kind = b.get("type")
            if kind == "text" and o.get("type") == "assistant":
                for n in WORKITEM_URL_RE.findall(b.get("text", "")):
                    tag_item(cards, f"Azure #{n}")
                for n in PR_URL_RE.findall(b.get("text", "")):
                    tag_item(prs, f"Azure PR {n}")
                for repo, what, n in GH_URL_RE.findall(b.get("text", "")):
                    tag_item(prs if what == "pull" else cards, f"{repo}#{n}")
            elif kind == "tool_use":
                uses[b.get("id")] = (b, o.get("cwd"), o.get("isSidechain"))
                inp = b.get("input") or {}
                if b.get("name") == "Skill" and inp.get("skill"):
                    name = "/" + inp["skill"]
                    if name not in skills:
                        skills.append(name)
                if inp.get("run_in_background") and inp.get("command"):
                    background.append(first_line(inp["command"]))
            elif kind == "tool_result":
                use, cwd, side = uses.get(b.get("tool_use_id"), (None, None, None))
                if not use:
                    continue
                inp = use.get("input") or {}
                if use.get("name") in EDIT_TOOLS and not b.get("is_error"):
                    fp = inp.get("file_path") or inp.get("notebook_path")
                    if fp and fp not in files:
                        files.append(fp)
                cmd = inp.get("command") or ""
                if not cmd:
                    continue
                res = result_text(b)
                failed = b.get("is_error") or res.startswith("Exit code")
                if "commit" in cmd:
                    loud = COMMIT_RE.findall(res)
                    quiet = [] if loud or failed else [("?", sha, msg) for sha, msg in quiet_commits(cmd, res)]
                    for branch, sha, msg in loud or quiet:
                        commits.append((day, repo_hint(cmd, cwd), branch, sha, msg[:120] + (" [subagent]" if side else "")))
                if "push" in cmd and not failed:
                    remote = PUSH_TO_RE.search(res)
                    for _, src, dst in PUSH_REF_RE.findall(res, remote.end() if remote else 0):
                        pushes.append((day, remote.group(1) if remote else repo_hint(cmd, cwd), src, dst))
                if BRANCH_CMD_RE.search(cmd) and not failed:
                    branches.append((day, matching_line(cmd, BRANCH_CMD_RE)))
                if GH_CREATE_RE.search(cmd) and not failed:
                    for repo, what, n in GH_URL_RE.findall(res):
                        tag_item(prs if what == "pull" else cards, f"{repo}#{n}", f"opened in this session, {day}")
                if not failed:
                    for n in GH_MERGE_RE.findall(cmd):
                        key = next((k for k in prs if k.endswith(f"#{n}")), f"#{n}")
                        tag_item(prs, key, f"merge command ran, {day}")
    return {
        "files": files, "days": sorted(days), "skills": skills, "commits": commits, "pushes": pushes,
        "branches": branches, "background": background, "cards": cards, "prs": prs,
    }


def grouped_files(files):
    groups = {}
    for f in files:
        folder, _, name = f.replace("\\", "/").rpartition("/")
        groups.setdefault(folder, []).append(name)
    return [f"- `{folder}/`: {', '.join(names)}" for folder, names in groups.items()]


def norm_repo(repo):
    repo = (repo or "?").replace("\\", "/").rstrip("/")
    posix = re.match(r"/([a-zA-Z])/", repo)
    if posix:
        repo = f"{posix.group(1)}:/{repo[3:]}"
    return repo[0].lower() + repo[1:] if repo[1:2] == ":" else repo


def commit_rows(commits):
    groups = {}
    for day, repo, branch, sha, msg in commits:
        groups.setdefault(norm_repo(repo), []).append(f"  - {day} | " + (f"{branch} | " if branch != "?" else "") + f"`{sha}` | {msg}")
    return [row for repo, rows in groups.items() for row in [f"- `{repo}`"] + rows]


def tagged_rows(table):
    return [f"- {key}" + (f" ({'; '.join(tags)})" if tags else "") for key, tags in table.items()]


def render_footprint(fp, earlier=True):
    out = ["## Session footprint", ""]
    out.append(f"- Days: {', '.join(fp['days']) or '-'}")
    if fp.get("subagents"):
        out.append(f"- Subagent transcripts scanned: {fp['subagents']} (their commits are marked `[subagent]`)")
    gone = "" if earlier or not fp["skills"] else " (before /trim; their texts are not in this context, see below)"
    out.append(f"- Commands and skills run{gone}: {', '.join(fp['skills']) or '-'}")
    out.append("")
    sections = [
        ("Commits (hash `?`: made with `git commit -q`, which prints none)", commit_rows(fp["commits"])),
        ("Pushes", [f"- {d} | {r} | {s} -> {t}" for d, r, s, t in fp["pushes"]]),
        ("Commands that created a branch or worktree", [f"- {d} | `{c}`" for d, c in fp["branches"]]),
        ("Issues and work items (linked in replies or in `gh issue create` output)", tagged_rows(fp["cards"])),
        ("Pull requests (seen in replies or `gh pr` commands)", tagged_rows(fp["prs"])),
        (
            f"Background processes started ({len(fp['background'])} in total, last {BACKGROUND_SHOWN} shown; most likely ended)",
            [f"- `{c[:120]}{'…' if len(c) > 120 else ''}`" for c in fp["background"][-BACKGROUND_SHOWN:]],
        ),
        ("Files edited or written", grouped_files(fp["files"])),
    ]
    for title, rows in sections:
        if rows:
            out += [f"### {title}", ""] + rows + [""]
    empty = [title.split(" (")[0] for title, rows in sections if not rows]
    if empty:
        out += [f"Nothing recorded for: {', '.join(empty)}.", ""]
    return out


def local_time(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, AttributeError):
        return "?"


def meta_text(o):
    content = o.get("message", {}).get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def is_instruction(path):
    """Rule and skill files: SKILL.md, CLAUDE.md, AGENTS.md anywhere, and Markdown under a .claude folder except session logs."""
    p = "/" + path.replace("\\", "/").casefold()
    return p.endswith(".md") and (p.rpartition("/")[2] in INSTRUCTION_NAMES or ("/.claude/" in p and "/.claude/projects/" not in p))


def absolute(path, base):
    path = path.replace("\\", "/")
    if re.match(r"[a-zA-Z]:/|/|~", path) or not base:
        return path
    return base.replace("\\", "/").rstrip("/") + "/" + path.removeprefix("./")


def read_paths(use, cwd):
    inp = use.get("input") or {}
    if use.get("name") == "Read":
        return [inp.get("file_path") or ""]
    cmd = inp.get("command") or ""
    found = []
    for segment in re.split(r"&&|\|\||[;|\n]", cmd):
        if READ_CMD.match(segment):
            found += [absolute(next(g for g in m.groups() if g), repo_hint(cmd, cwd)) for m in MD_PATH.finditer(segment)]
    return found


def loaded_guidance(entries):
    """Skills and rule files the main thread had in its context, keyed by the last time each came in."""
    skill_uses, commands, uses = {}, {}, {}
    skills, docs = {}, {}

    def note_doc(path, pos, ts, how):
        if path and is_instruction(path):
            docs[norm_repo(path).casefold()] = (pos, f"`{norm_repo(path)}` ({how}, {local_time(ts)})")

    for pos, o in enumerate(entries):
        if o.get("isSidechain"):
            continue
        t, ts = o.get("type"), o.get("timestamp")
        attachment = o.get("attachment") or {}
        if t == "attachment" and attachment.get("type") == "nested_memory":
            note_doc(attachment.get("path"), pos, ts, "loaded by Claude Code for a file the session touched")
        content = o.get("message", {}).get("content")
        if t == "assistant":
            for b in content if isinstance(content, list) else []:
                if b.get("type") == "tool_use":
                    uses[b.get("id")] = (b, o.get("cwd"))
                    if b.get("name") == "Skill" and (b.get("input") or {}).get("skill"):
                        skill_uses[b["id"]] = b["input"]["skill"]
            continue
        if t != "user":
            continue
        if o.get("isMeta"):
            # Only a skill or command that put its text in the context counts, not every slash command.
            name = skill_uses.get(o.get("sourceToolUseID")) or (o.get("invokedSkill") or {}).get("name") or commands.get(o.get("parentUuid"))
            if name and meta_text(o).strip():
                skills[name] = (pos, f"Skill `/{name}` (loaded {local_time(ts)})")
            continue
        if is_self_extract(o):
            continue
        typed = user_text(o)
        if typed.startswith("/") and not SELF_COMMANDS.match(typed) and o.get("uuid"):
            commands[o["uuid"]] = typed.split()[0][1:]
        for b in content if isinstance(content, list) else []:
            if b.get("type") != "tool_result" or b.get("is_error") or result_text(b).startswith("Exit code"):
                continue
            use, cwd = uses.get(b.get("tool_use_id"), (None, None))
            for path in read_paths(use, cwd) if use else []:
                note_doc(path, pos, ts, "read")
    newest_first = lambda table: [row for _, row in sorted(table.values(), reverse=True)]
    return newest_first(skills), newest_first(docs)


def render_guidance(skills, docs, earlier):
    """Names what the session loaded; the texts stay out, so nothing is loaded that the work no longer needs."""
    rows = [f"- {row}" for row in skills + docs[:DOCS_SHOWN]]
    if len(docs) > DOCS_SHOWN:
        rows.append(f"- … and {len(docs) - DOCS_SHOWN} older files")
    if not rows:
        return []
    if earlier:
        title = "Skills and rule files that session loaded"
        lead = (
            "Their texts are not in this context. If you take up that session's work, load the ones it needs again "
            "before the related step: the Skill tool for a skill, Read for a file."
        )
    else:
        title = "Skills and rule files loaded before /trim: not in this context"
        lead = (
            "This session loaded these before /trim, and the conversation below may speak of them as loaded or followed. "
            "Their texts are not in this context any more, but their rules still apply. A rule that says to load "
            "something before the first step of a kind applies again from here. Before any step one of them covers, "
            "a read-only check included, load it again: the Skill tool for a skill, Read for a file. Load only what the "
            "work in front of you needs. Newest first."
        )
    return [f"## {title}", "", lead, "", *rows, ""]


def load_entries(path):
    entries = []
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if SKIP_TYPE.match(line):
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            o.pop("toolUseResult", None)
            entries.append(o)
    return entries


def cmd_extract(args):
    path = resolve(args.session)
    entries = load_entries(path)
    # Subagent transcripts live beside the session file; their tool calls are not in the main one.
    subagents = sorted((path.parent / path.stem).rglob("*.jsonl"))

    start = 0
    for i, o in enumerate(entries):
        if o.get("type") == "system" and o.get("subtype") == "compact_boundary":
            # A /trim boundary holds only our own extract; the original messages are still above it.
            following = next((n for n in entries[i + 1 :] if n.get("type") == "user"), {})
            if not is_self_extract(following):
                start = i + 1

    fp_data = footprint(entries + [o for sub in subagents for o in load_entries(sub)])
    fp_data["subagents"] = len(subagents)
    files = fp_data["files"]
    turns, seen, uses = [], set(), {}
    media = path.parent / path.stem / MEDIA_DIR

    def with_media(text, content):
        return ("", []) if SELF_COMMANDS.match(text) else (text, saved_media(content, media))

    def add(who, text, notes=()):
        shown = text[: args.max_msg] + (" …[shortened]" if len(text) > args.max_msg else "")
        turn = (who, "\n\n".join(([shown] if shown else []) + [*notes]))
        # A message sent through the /trim dialog is stored on both sides of the compact boundary.
        if turns[-1:] != [turn]:
            turns.append(turn)

    meta = {"cwd": None, "branch": None, "first": None, "last": None}
    for o in entries[start:]:
        t = o.get("type")
        if t == "attachment" and not o.get("isSidechain"):
            prompt = queued_prompt(o)
            text, notes = with_media(user_text({"message": {"content": prompt}}), prompt)
            if text or notes:
                add("USER (typed while the assistant was working)", text, notes)
            continue
        if t not in ("user", "assistant") or o.get("isSidechain") or is_self_extract(o):
            continue
        meta["cwd"] = meta["cwd"] or o.get("cwd")
        meta["branch"] = o.get("gitBranch") or meta["branch"]
        ts = o.get("timestamp")
        meta["first"] = meta["first"] or ts
        meta["last"] = ts or meta["last"]
        if t == "user":
            for who, text in decision_turns(o, uses):
                add(who, text)
            # A slash command sent with an image keeps the image in the meta entry that carries the skill text.
            text, notes = with_media(user_text(o), o.get("message", {}).get("content"))
            if not text and not notes:
                continue
            if text.startswith("This session is being continued from a previous conversation"):
                turns.append(("EARLIER COMPACT SUMMARY", text))
            else:
                who = "NOTIFICATION" if text.startswith("[Background notification") else "USER"
                add(who, text, notes)
            continue
        for block in o.get("message", {}).get("content") or []:
            if block.get("type") == "tool_use":
                uses[block.get("id")] = (block.get("name"), block.get("input") or {})
            if block.get("type") == "text" and block.get("text", "").strip():
                key = (o.get("message", {}).get("id"), block["text"][:200])
                if key in seen:
                    continue
                seen.add(key)
                add("ASSISTANT", block["text"].strip())

    title = title_of(path) or first_prompt(path)
    header = [
        f"{EARLIER_MARK if args.out else SELF_MARK}: {title}",
        "",
        f"- Session id: `{path.stem}`",
        f"- Full transcript (tool output included): `{path}`",
        f"- Working directory: `{meta['cwd']}`",
        f"- Branch (last seen): `{meta['branch']}`",
        f"- Time range: {meta['first']} → {meta['last']}",
        f"- Taken from after the last compaction: {'yes' if start else 'no (the session has none)'}",
        "",
        "Tool calls and their output were left out. The current state of every file is on disk; check it before relying on what is written here.",
        "",
        "The footprint below was extracted automatically and may be incomplete.",
        "",
    ]
    header += render_footprint(fp_data, bool(args.out))
    # Scanned from the start: a skill loaded before the last compaction is out of the context as well.
    header += render_guidance(*loaded_guidance(entries), bool(args.out))

    body = [f"## {who}\n\n{text}\n" for who, text in turns]
    omitted, left_out = 0, []
    pinned = [b for b in body if b.startswith("## EARLIER COMPACT SUMMARY")]
    rest = [b for b in body if not b.startswith("## EARLIER COMPACT SUMMARY")]
    lines = header + ["## Conversation", ""]
    size = len("\n".join(lines + pinned + rest))
    while rest and size + sum(len(n) + 1 for n in left_out) > args.max_chars:
        size -= len(rest.pop(0)) + 1
        omitted += 1
        left_out = [f"_(The oldest {omitted} messages were left out because of the size limit.)_\n"]
    out = "\n".join(lines + left_out + pinned + rest)

    if not args.out:
        print(out)
        return
    target = Path(args.out).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(out, encoding="utf-8")
    print(f"Written to {target}")
    print(f"About {len(out) // 4000}k tokens, {len(pinned) + len(rest)} messages, {omitted} older ones left out")


def last_request(path):
    """Time, cache lifetime and context size of the session's last main-thread request; {} once compacted since."""
    size, window = path.stat().st_size, 4 * 1048576
    while True:
        with open(path, "rb") as fh:
            fh.seek(max(0, size - window))
            lines = fh.read().split(b"\n")
        for line in reversed(lines if window >= size else lines[1:]):
            if b'"compact_boundary"' not in line and b'"usage"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("subtype") == "compact_boundary":
                return {}
            msg = o.get("message") or {}
            usage = msg.get("usage")
            if o.get("type") != "assistant" or o.get("isSidechain") or not usage or msg.get("model") == "<synthetic>":
                continue
            written = usage.get("cache_creation") or {}
            short = written.get("ephemeral_5m_input_tokens") and not written.get("ephemeral_1h_input_tokens")
            at = datetime.fromisoformat(o["timestamp"].replace("Z", "+00:00")).timestamp()
            tokens = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            return {"expiresAt": int((at + (300 if short else 3600)) * 1000), "tokens": tokens}
        if window >= size:
            return {}
        window *= 4


def cmd_last_request(args):
    print(json.dumps(last_request(resolve(args.session))))


def main():
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="sessions by title, newest first")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--all", action="store_true", help="search every project, not only this one")
    s.add_argument("--limit", type=int, default=20)
    e = sub.add_parser("extract", help="lean transcript of a session")
    e.add_argument("session")
    e.add_argument("--out", help="write an earlier session here; without it the running session goes to stdout")
    e.add_argument("--max-chars", type=int, default=160000)
    e.add_argument("--max-msg", type=int, default=8000)
    r = sub.add_parser("last-request", help="JSON for the cold cache dialog")
    r.add_argument("session")
    args = ap.parse_args()
    {"search": cmd_search, "extract": cmd_extract, "last-request": cmd_last_request}[args.cmd](args)


if __name__ == "__main__":
    main()
