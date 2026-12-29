import base64
import contextlib
import hashlib
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import lean_transcript

HERE = "-work-app"
ELSEWHERE = "-work-site"


def user(text):
    return {"type": "user", "timestamp": "2026-01-02T10:00:00Z", "cwd": "/work/app", "message": {"content": text}}


def reply(text):
    return {"type": "assistant", "timestamp": "2026-01-02T10:01:00Z", "message": {"id": text, "content": [{"type": "text", "text": text}]}}


def tool(name, use_id, **inputs):
    return {
        "type": "assistant", "timestamp": "2026-01-02T10:02:00Z", "cwd": "/work/app",
        "message": {"id": f"m-{use_id}", "content": [{"type": "tool_use", "id": use_id, "name": name, "input": inputs}]},
    }


def result(use_id, text, failed=False):
    block = {"type": "tool_result", "tool_use_id": use_id, "content": text, "is_error": failed}
    return {"type": "user", "timestamp": "2026-01-02T10:03:00Z", "cwd": "/work/app", "message": {"content": [block]}}


def ran(command, output="", failed=False):
    return [tool("Bash", command, command=command), result(command, output, failed)]


def edited(path, name="Edit", failed=False):
    return [tool(name, f"{name} {path}", file_path=path), result(f"{name} {path}", "done", failed)]


def attached(kind, media_type, data):
    return {"type": kind, "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(data).decode()}}


# Claude Code does not write "type" first in these, and lines that start with another type are skipped unread.
def queued(prompt, origin="human"):
    return {
        "parentUuid": None, "type": "attachment",
        "attachment": {"type": "queued_command", "prompt": prompt, "origin": {"kind": origin}},
    }


def request(timestamp="2026-01-02T10:00:00Z", lifetime="1h", model="some-model", **more):
    usage = {
        "input_tokens": 3, "cache_read_input_tokens": 200, "cache_creation_input_tokens": 1000, "output_tokens": 50000,
        "cache_creation": {f"ephemeral_{lifetime}_input_tokens": 1000},
    }
    return {"type": "assistant", "timestamp": timestamp, "message": {"model": model, "usage": usage, "content": []}, **more}


BOUNDARY = {"type": "system", "subtype": "compact_boundary"}
SUMMARY = "This session is being continued from a previous conversation that ran out of context."


class LeanTranscriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for target, value in (("PROJECTS", self.root), ("CURRENT_SESSION", "current")):
            patch = mock.patch.object(lean_transcript, target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def session(self, name, title, *entries, project=HERE, age=0):
        path = self.root / project / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [*entries, {"type": "custom-title", "customTitle": title}] if title else entries
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows), encoding="utf-8")
        os.utime(path, (1_700_000_000 - age, 1_700_000_000 - age))

    def run_script(self, *args, cwd="/work/app"):
        out = io.StringIO()
        out.reconfigure = lambda **_: None
        with (
            mock.patch.object(sys, "argv", ["lean_transcript.py", *args]),
            mock.patch.object(lean_transcript.os, "getcwd", return_value=cwd),
            contextlib.redirect_stdout(out),
        ):
            lean_transcript.main()
        return out.getvalue()

    def extract(self, *entries):
        self.session("a", "Login", *entries)
        target = self.root / "a.md"
        self.run_script("extract", "a", "--out", str(target))
        return target.read_text(encoding="utf-8")

    def footprint(self, *entries):
        return self.extract(*entries).partition("## Session footprint")[2].partition("## Conversation")[0]

    def conversation(self, *entries):
        return self.extract(*entries).partition("## Conversation\n\n")[2]

    def last_request(self, *entries):
        self.session("a", None, *entries)
        return json.loads(self.run_script("last-request", "a"))

    def test_sessions_are_read_from_the_config_folder_claude_code_uses(self):
        def projects(**env):
            with mock.patch.dict(os.environ, env):
                if not env:
                    os.environ.pop("CLAUDE_CONFIG_DIR", None)
                return runpy.run_path(lean_transcript.__file__)["PROJECTS"]

        default = Path.home() / ".claude" / "projects"
        self.assertEqual(projects(), default)
        self.assertEqual(projects(CLAUDE_CONFIG_DIR=""), default)
        self.assertEqual(projects(CLAUDE_CONFIG_DIR=str(self.root)), self.root / "projects")

    def test_search_ignores_case_and_accents_and_needs_every_word(self):
        self.session("a", "Işık Ölçümü İyileştirme", user("x"))
        self.session("b", "Işık only", user("x"))
        found = self.run_script("search", "ISIK olcumu iyilestirme")
        self.assertIn("| a", found)
        self.assertNotIn("| b", found)

    def test_search_lists_newest_first_without_the_running_session(self):
        self.session("old", "Login fix", user("x"), age=100)
        self.session("new", "Login page", user("x"))
        self.session("current", "Login now", user("x"))
        found = self.run_script("search", "login")
        self.assertLess(found.index("| new"), found.index("| old"))
        self.assertNotIn("current", found)

    def test_search_stays_in_this_project_unless_asked(self):
        self.session("here", "Login", user("x"))
        self.session("there", "Login", user("x"), project=ELSEWHERE)
        self.assertNotIn("there", self.run_script("search", "login"))
        self.assertIn(f"| there | {ELSEWHERE}", self.run_script("search", "login", "--all"))

    def test_search_covers_every_project_from_an_unknown_directory(self):
        self.session("there", "Login", user("x"), project=ELSEWHERE)
        self.assertIn(f"| there | {ELSEWHERE}", self.run_script("search", "login", cwd="/tmp"))

    def test_search_falls_back_to_the_first_prompt_as_title(self):
        self.session("a", None, user("Rename the billing module"))
        self.assertIn("Rename the billing module", self.run_script("search", "billing"))

    def test_search_says_when_nothing_matches(self):
        self.session("a", "Login", user("x"))
        self.assertIn("No matching session", self.run_script("search", "billing"))

    def test_extract_writes_another_session_to_a_file(self):
        self.session("a", "Login", user("Fix it"), reply("Fixed"))
        target = self.root / "out" / "a.md"
        said = self.run_script("extract", "a", "--out", str(target))
        text = target.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Lean transcript of an earlier session: Login"))
        self.assertIn("## USER\n\nFix it", text)
        self.assertIn("## ASSISTANT\n\nFixed", text)
        self.assertIn(str(target), said)

    def test_extract_without_a_file_keeps_the_mark_trim_looks_for(self):
        self.session("current", "Login", user("Fix it"))
        self.assertTrue(self.run_script("extract", "current").startswith(lean_transcript.SELF_MARK))

    def test_only_trim_itself_is_left_out_of_the_transcript(self):
        self.session("a", "Login", user("/trim"), user("/trim:trim"), user("/trim:continue-session billing"))
        text = self.run_script("extract", "a")
        self.assertEqual(text.count("## USER"), 1)
        self.assertIn("## USER\n\n/trim:continue-session billing", text)

    def test_messages_stay_word_for_word(self):
        asked = "Fix  this:\n\n```py\nif a < b:\n\treturn 'ğ'  # <b>\n```\n\n- one\n- two"
        answered = "Done.\n\n| a | b |\n| --- | --- |\n| 1 | \"x\" |\n\n    indented"
        self.assertEqual(self.conversation(user(asked), reply(answered)), f"## USER\n\n{asked}\n\n## ASSISTANT\n\n{answered}\n")

    def test_tool_calls_and_their_output_are_gone(self):
        text = self.extract(
            user("Look around"), *ran("ls secret-command", "secret-output"),
            tool("Read", "r", file_path="/work/app/secret-file"), result("r", "secret-content"), reply("Looked"),
        )
        self.assertNotIn("secret", text)
        self.assertIn("Look around", text)
        self.assertIn("Looked", text)

    def test_blocks_the_client_added_and_subagent_messages_are_left_out(self):
        aside = {**user("aside"), "isSidechain": True}
        skill = {**user("skill body"), "isMeta": True}
        typed = user("<system-reminder>hidden</system-reminder>Fix it<ide_opened_file>hidden</ide_opened_file>")
        self.assertEqual(self.conversation(aside, skill, typed), "## USER\n\nFix it\n")

    def test_the_full_log_is_named_above_the_footprint_and_the_footprint_above_the_conversation(self):
        text = self.extract(user("Fix it"), *edited("/work/app/a.py"))
        log = text.index(f"- Full transcript (tool output included): `{self.root / HERE / 'a.jsonl'}`")
        self.assertLess(log, text.index("## Session footprint"))
        self.assertLess(text.index("- `/work/app/`: a.py"), text.index("## Conversation"))

    def test_extract_does_not_change_the_earlier_session(self):
        self.session("a", "Login", user("Fix it"), reply("Fixed"))
        log = self.root / HERE / "a.jsonl"
        before = log.read_bytes(), log.stat().st_mtime_ns
        self.run_script("extract", "a", "--out", str(self.root / "a.md"))
        self.assertEqual((log.read_bytes(), log.stat().st_mtime_ns), before)

    def test_answers_to_questions_are_kept(self):
        text = self.conversation(
            tool("AskUserQuestion", "q", questions=[{"question": "Which port?"}]),
            result("q", 'Your questions have been answered: "Which port?"="8080". You can now continue with these answers in mind.'),
        )
        self.assertEqual(text, '## USER ANSWERED\n\n"Which port?"="8080"\n')

    def test_an_approved_plan_is_kept(self):
        text = self.conversation(
            tool("ExitPlanMode", "p", plan="old plan"),
            result("p", "User has approved your plan. You can now start coding.\n\n## Approved Plan:\n1. Add a port"),
        )
        self.assertEqual(text, "## USER APPROVED THE PLAN\n\n## Approved Plan:\n1. Add a port\n")

    def test_refusals_are_kept_with_the_reason(self):
        refused = f"{lean_transcript.REJECTED}. To tell you how to proceed, the user said:\nToo big"
        text = self.conversation(
            tool("ExitPlanMode", "p", plan="1. Rewrite all"), result("p", refused, failed=True),
            tool("AskUserQuestion", "q", questions=[{"question": "Which port?"}]), result("q", lean_transcript.REJECTED, failed=True),
            *ran("rm -r build", lean_transcript.REJECTED, failed=True),
        )
        self.assertIn("## USER REFUSED\n\nExitPlanMode\nReason: Too big\n1. Rewrite all\n", text)
        self.assertIn("## USER REFUSED\n\nAskUserQuestion\nWhich port?\n", text)
        self.assertIn("## USER REFUSED\n\nBash\nrm -r build\n", text)

    def test_a_call_stopped_midway_is_not_a_refusal(self):
        stopped = f"{lean_transcript.REJECTED}. The tool was stopped while running."
        self.assertNotIn("REFUSED", self.conversation(*ran("sleep 9", stopped, failed=True)))

    def test_messages_typed_while_the_assistant_worked_are_kept_in_place(self):
        text = self.conversation(user("Fix it"), queued("Use port 8080"), queued("not typed", origin="task"), reply("Fixed"))
        self.assertEqual(
            text,
            "## USER\n\nFix it\n\n## USER (typed while the assistant was working)\n\nUse port 8080\n\n## ASSISTANT\n\nFixed\n",
        )

    def test_a_trim_boundary_keeps_the_original_messages_above_it(self):
        text = self.extract(
            user("First"), reply("One"), user("Second"),
            BOUNDARY, user(f"{lean_transcript.SELF_MARK}: Login\n\nold extract"), user("Second"), reply("Two"),
        )
        self.assertEqual(
            text.partition("## Conversation\n\n")[2],
            "## USER\n\nFirst\n\n## ASSISTANT\n\nOne\n\n## USER\n\nSecond\n\n## ASSISTANT\n\nTwo\n",
        )
        self.assertIn("- Taken from after the last compaction: no", text)

    def test_a_real_compaction_starts_the_transcript_after_it(self):
        text = self.extract(user("First"), *edited("/work/app/a.py"), BOUNDARY, user(SUMMARY), user("Second"))
        self.assertEqual(text.partition("## Conversation\n\n")[2], f"## EARLIER COMPACT SUMMARY\n\n{SUMMARY}\n\n## USER\n\nSecond\n")
        self.assertIn("- Taken from after the last compaction: yes", text)
        self.assertIn("- `/work/app/`: a.py", text)

    def test_a_trim_after_a_real_compaction_still_starts_at_the_compaction(self):
        text = self.conversation(
            user("First"), BOUNDARY, user(SUMMARY), user("Second"),
            BOUNDARY, user(f"{lean_transcript.SELF_MARK}: Login"), user("Third"),
        )
        self.assertNotIn("First", text)
        self.assertLess(text.index(SUMMARY), text.index("Second"))
        self.assertLess(text.index("Second"), text.index("Third"))

    def test_footprint_groups_the_changed_files_by_folder(self):
        text = self.footprint(
            *edited("/work/app/src/a.py"), *edited("/work/app/src/b.py", name="Write"), *edited("/work/app/src/a.py", name="Write"),
            *edited("C:\\work\\c.cs"), tool("NotebookEdit", "n", notebook_path="/work/app/d.ipynb"), result("n", "done"),
        )
        self.assertIn("### Files edited or written\n\n- `/work/app/src/`: a.py, b.py\n- `C:/work/`: c.cs\n- `/work/app/`: d.ipynb\n", text)

    def test_footprint_leaves_out_files_whose_edit_failed(self):
        text = self.footprint(*edited("/work/app/a.py", failed=True), *edited("/work/app/b.py"))
        self.assertIn("- `/work/app/`: b.py\n", text)

    def test_footprint_lists_commits_with_branch_hash_and_subject(self):
        text = self.footprint(
            *ran('git commit -m "x"', "[main (root-commit) abc1234] feat: start\n 1 file changed"),
            *ran('git -C "/work/other repo" commit -m "x"', "[fix/login def5678] fix: login\n 1 file changed"),
        )
        self.assertRegex(text, r"- `/work/app`\n  - \d{4}-\d\d-\d\d \| main \| `abc1234` \| feat: start\n")
        self.assertRegex(text, r"- `/work/other repo`\n  - \d{4}-\d\d-\d\d \| fix/login \| `def5678` \| fix: login\n")

    def test_footprint_lists_quiet_commits_without_a_hash(self):
        text = self.footprint(
            *ran('git add a.py && git commit -q -m "fix: one"'),
            *ran("git commit -q -F - <<'EOF'\nfix: two\n\nWhy.\nEOF"),
            *ran("git commit -q -m \"$(cat <<'EOF'\nfix: three\n\nWhy.\nEOF\n)\""),
            *ran("git commit -q -F message.txt"),
        )
        for subject in ("fix: one", "fix: two", "fix: three", "(message not readable from the command)"):
            self.assertIn(f" | `?` | {subject}\n", text)

    def test_footprint_takes_the_hash_of_a_quiet_commit_from_a_later_log(self):
        text = self.footprint(*ran('git commit -qm "fix: one" && git log --oneline -1', "abc1234 fix: one"))
        self.assertIn(" | `abc1234` | fix: one\n", text)

    def test_footprint_lists_pushes(self):
        text = self.footprint(
            *ran("git push", "To https://example.com/app.git\n   abc1234..def5678  main -> main"),
            *ran("git push -u origin feat", "To https://example.com/app.git\n * [new branch]      feat -> feat"),
            *ran("git push --force", "To https://example.com/app.git\n + abc1234...def5678 fix -> fix (forced update)"),
        )
        for branch in ("main", "feat", "fix"):
            self.assertIn(f" | https://example.com/app.git | {branch} -> {branch}\n", text)

    def test_footprint_does_not_take_fetched_branches_for_pushes(self):
        text = self.footprint(*ran(
            "git pull --rebase && git push",
            "From https://example.com/app\n   aaa1111..bbb2222  main -> origin/main\n"
            "To https://example.com/app.git\n   bbb2222..ccc3333  main -> main",
        ))
        self.assertIn("| main -> main\n", text)
        self.assertNotIn("origin/main", text)

    def test_footprint_lists_created_branches_and_worktrees(self):
        text = self.footprint(*ran("git switch -c feat/a"), *ran("git checkout -b feat/b"), *ran("git worktree add ../c"), *ran("git switch main"))
        for command in ("git switch -c feat/a", "git checkout -b feat/b", "git worktree add ../c"):
            self.assertIn(f" | `{command}`\n", text)
        self.assertNotIn("git switch main", text)

    def test_footprint_lists_linked_issues_and_pull_requests(self):
        text = self.footprint(reply(
            "See https://github.com/acme/app/issues/1, https://github.com/acme/app/pull/2, "
            "https://dev.azure.com/acme/app/_workitems/edit/3 and https://dev.azure.com/acme/app/_git/app/pullrequest/4."
        ))
        issues, prs = text.partition("### Issues")[2].split("### Pull requests")
        self.assertIn("\n- Azure #3\n- acme/app#1\n", issues)
        self.assertIn("\n- Azure PR 4\n- acme/app#2\n", prs)

    def test_footprint_marks_created_issues_and_created_and_merged_pull_requests(self):
        text = self.footprint(
            *ran("gh issue create --title x", "https://github.com/acme/app/issues/5"),
            *ran("gh pr create --fill", "https://github.com/acme/app/pull/6"),
            *ran("gh pr merge 6 --squash"), *ran("gh pr merge 7 --squash"),
        )
        self.assertRegex(text, r"- acme/app#5 \(opened in this session, [\d-]+\)\n")
        self.assertRegex(text, r"- acme/app#6 \(opened in this session, [\d-]+; merge command ran, [\d-]+\)\n")
        self.assertRegex(text, r"- #7 \(merge command ran, [\d-]+\)\n")

    def test_footprint_does_not_count_failed_commands(self):
        text = self.footprint(
            *ran('git commit -q -m "fix: one"', "nothing to commit", failed=True),
            *ran('git commit -q -m "fix: two"', "Exit code 1\nnothing to commit"),
            *ran("git push", "To https://example.com/app.git\n   abc1234..def5678  main -> main", failed=True),
            *ran("git switch -c feat", "already exists", failed=True),
            *ran("gh pr create", "already exists: https://github.com/acme/app/pull/8", failed=True),
            *ran("gh issue create", "failed: https://github.com/acme/app/issues/8", failed=True),
            *ran("gh pr merge 9", "not mergeable", failed=True),
        )
        self.assertNotIn("###", text)
        self.assertIn(
            "Nothing recorded for: Commits, Pushes, Commands that created a branch or worktree, "
            "Issues and work items, Pull requests, Background processes started, Files edited or written.",
            text,
        )

    def test_footprint_keeps_a_commit_whose_command_failed_later(self):
        text = self.footprint(*ran('git commit -m "x" && npm test', "Exit code 1\n[main abc1234] fix: one\ntests failed", failed=True))
        self.assertIn(" | main | `abc1234` | fix: one\n", text)

    def test_footprint_includes_subagents_and_marks_their_commits(self):
        steps = [*ran('git commit -m "x"', "[main abc1234] fix: nested"), *edited("/work/app/nested.py"), reply("nested reply")]
        self.session("agent-1", None, *({**e, "isSidechain": True} for e in steps), project=f"{HERE}/a/subagents/deep")
        text = self.extract(user("Fix it"), *ran('git commit -m "y"', "[main def5678] fix: own"))
        self.assertIn("- Subagent transcripts scanned: 1 ", text)
        self.assertIn("`abc1234` | fix: nested [subagent]\n", text)
        self.assertIn("`def5678` | fix: own\n", text)
        self.assertIn("- `/work/app/`: nested.py\n", text)
        self.assertNotIn("nested reply", text)

    def test_footprint_days_are_local(self):
        early, late = (datetime(2026, 1, day, hour, tzinfo=timezone.utc) for day, hour in ((2, 0), (5, 23)))
        text = self.footprint(*({**user("x"), "timestamp": t.strftime("%Y-%m-%dT%H:%M:%SZ")} for t in (late, early)))
        self.assertIn(f"- Days: {early.astimezone():%Y-%m-%d}, {late.astimezone():%Y-%m-%d}\n", text)

    def test_task_notifications_keep_status_summary_and_a_short_result(self):
        def note(size):
            return user(
                "<task-notification><task-id>t1</task-id><status>completed</status>"
                f"<summary>Tests ran</summary><result>{'r' * size}</result></task-notification>"
            )

        heading = "## NOTIFICATION\n\n[Background notification | completed] Tests ran\n"
        self.assertEqual(self.conversation(note(600)), f"{heading}{'r' * 600}\n")
        self.assertEqual(self.conversation(note(601)), f"{heading}{'r' * 600} …[shortened]\n")

    def test_task_notification_without_status_or_result(self):
        text = self.conversation(user("<task-notification><summary>Stopped</summary></task-notification>"))
        self.assertEqual(text, "## NOTIFICATION\n\n[Background notification | ?] Stopped\n")

    def media(self, data, extension):
        return self.root / HERE / "a" / "trim-media" / f"{hashlib.sha256(data).hexdigest()[:16]}.{extension}"

    def test_pasted_images_and_documents_are_saved_and_named_at_their_message(self):
        png, pdf, note = b"\x89PNG\r\n\x1a\n\x00", b"%PDF-1.7\n\xff", "Satır 1\nline 2"
        text = self.conversation(
            user([{"type": "text", "text": "See this"}, attached("image", "image/png", png)]), reply("Seen"),
            user([attached("document", "application/pdf", pdf)]), reply("Read"),
            queued([
                {"type": "text", "text": "And this"},
                {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": note}},
            ]),
        )
        files = self.media(png, "png"), self.media(pdf, "pdf"), self.media(note.encode("utf-8"), "txt")
        self.assertEqual([f.read_bytes() for f in files], [png, pdf, note.encode("utf-8")])
        image, document, plain = (f"attached to this message, saved as `{f}`. Open it with Read if you need it.]\n" for f in files)
        self.assertEqual(
            text,
            f"## USER\n\nSee this\n\n[Image {image}\n## ASSISTANT\n\nSeen\n\n## USER\n\n[Document {document}\n## ASSISTANT\n\nRead\n\n"
            f"## USER (typed while the assistant was working)\n\nAnd this\n\n[Document {plain}",
        )

    def test_the_same_image_is_saved_once(self):
        image = attached("image", "image/webp", b"same")
        text = self.conversation(user([image]), reply("Seen"), user([{"type": "text", "text": "Again"}, image]))
        self.assertEqual(list((self.root / HERE / "a" / "trim-media").iterdir()), [self.media(b"same", "webp")])
        self.assertEqual(text.count(str(self.media(b"same", "webp"))), 2)

    def test_an_image_that_cannot_be_saved_is_reported(self):
        lost = "[Image attached to this message. It could not be saved; the full transcript still holds it.]"
        broken = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "a"}}
        remote = {"type": "image", "source": {"type": "url", "url": "https://example.com/a.png"}}
        text = self.conversation(user([{"type": "text", "text": "See"}, broken, remote]), reply("Seen"))
        self.assertEqual(text, f"## USER\n\nSee\n\n{lost}\n\n{lost}\n\n## ASSISTANT\n\nSeen\n")

    def test_a_media_folder_that_cannot_be_made_is_reported(self):
        (self.root / HERE / "a").mkdir(parents=True)
        (self.root / HERE / "a" / "trim-media").write_text("in the way", encoding="utf-8")
        text = self.conversation(user([attached("image", "image/png", b"x")]), reply("Seen"))
        self.assertIn("It could not be saved", text)
        self.assertIn("Seen", text)

    def test_the_cut_of_a_long_message_keeps_the_name_of_its_image(self):
        text = self.conversation(user([{"type": "text", "text": "u" * 8001}, attached("image", "image/png", b"x")]))
        self.assertIn(f"{'u' * 8000} …[shortened]\n\n[Image attached to this message, saved as `{self.media(b'x', 'png')}`.", text)

    def test_a_single_message_is_cut_at_8000_characters(self):
        self.assertEqual(
            self.conversation(user("u" * 8000), reply("a" * 8000)), f"## USER\n\n{'u' * 8000}\n\n## ASSISTANT\n\n{'a' * 8000}\n"
        )
        self.assertEqual(
            self.conversation(user("u" * 8001), reply("a" * 8001)),
            f"## USER\n\n{'u' * 8000} …[shortened]\n\n## ASSISTANT\n\n{'a' * 8000} …[shortened]\n",
        )

    def long_session(self, total):
        """A session whose uncut transcript is exactly `total` characters."""
        messages = [user(f"message {i:02} {'x' * 7000}") for i in range(22)]
        frame = len(self.extract(*messages, reply("z")))
        return [*messages, reply("z" * (total - frame + 1))]

    def test_a_transcript_of_exactly_160000_characters_is_whole(self):
        text = self.extract(*self.long_session(160_000))
        self.assertEqual(len(text), 160_000)
        self.assertIn("message 00", text)
        self.assertNotIn("left out because of the size limit", text)

    def test_one_character_over_160000_drops_the_oldest_message(self):
        text = self.extract(*self.long_session(160_001))
        self.assertLessEqual(len(text), 160_000)
        self.assertIn("## Conversation\n\n_(The oldest 1 messages were left out because of the size limit.)_\n\n## USER\n\nmessage 01", text)
        self.assertNotIn("message 00", text)
        self.assertTrue(text.endswith("z\n"))

    def test_many_short_messages_stay_within_160000_characters(self):
        text = self.extract(*(user(f"short {i:05}") for i in range(9000)))
        self.assertLessEqual(len(text), 160_000)
        self.assertGreater(len(text), 159_900)
        self.assertTrue(text.endswith("short 08999\n"))

    def test_the_compact_summary_survives_both_limits(self):
        summary = f"{SUMMARY} {'s' * 9000}"
        messages = [user(f"message {i:02} {'x' * 7000}") for i in range(25)]
        text = self.conversation(user("before"), BOUNDARY, user(summary), *messages, reply("Newest"))
        self.assertRegex(text, r"^_\(The oldest \d+ messages were left out because of the size limit\.\)_\n")
        self.assertIn(f"\n## EARLIER COMPACT SUMMARY\n\n{summary}\n\n## USER\n\nmessage ", text)
        self.assertNotIn("message 00", text)
        self.assertTrue(text.endswith("Newest\n"))

    def test_last_request_gives_the_expiry_and_the_context_size(self):
        at = int(datetime(2026, 1, 2, 10, tzinfo=timezone.utc).timestamp() * 1000)
        self.assertEqual(self.last_request(request("2026-01-02T09:00:00Z"), request()), {"expiresAt": at + 3_600_000, "tokens": 1203})
        self.assertEqual(self.last_request(request(lifetime="5m")), {"expiresAt": at + 300_000, "tokens": 1203})

    def test_last_request_is_empty_after_a_compaction_or_without_a_request(self):
        self.assertEqual(self.last_request(request(), BOUNDARY, user("x")), {})
        self.assertEqual(self.last_request(user("x")), {})
        self.assertNotEqual(self.last_request(BOUNDARY, request()), {})

    def test_last_request_ignores_subagents_and_synthetic_replies(self):
        later = "2026-01-02T12:00:00Z"
        expected = self.last_request(request())
        self.assertEqual(self.last_request(request(), request(later, isSidechain=True), request(later, model="<synthetic>")), expected)

    def test_last_request_reads_further_back_than_its_first_window(self):
        expected = self.last_request(request())
        self.assertEqual(self.last_request(request(), user("x" * (4 * 1048576 + 1))), expected)

    def trimmed(self, *entries):
        self.session("current", "Login", *entries)
        return self.run_script("extract", "current")

    def guidance(self, text):
        return text.partition("## Skills and rule files")[2].partition("## Conversation")[0]

    def test_skills_loaded_earlier_are_named_without_their_text(self):
        text = self.trimmed(
            user("Plan it"), *loaded_skill("plan", "Plan rules"), BOUNDARY, user(SUMMARY),
            *loaded_skill("ship", "Ship rules"), user("Go on"),
        )
        self.assertNotIn("Plan rules", text)
        self.assertNotIn("Ship rules", text)
        self.assertIn("## Skills and rule files loaded before /trim: not in this context", text)
        section = self.guidance(text)
        self.assertIn("their rules still apply", section)
        self.assertIn("applies again from here", section)
        self.assertLess(section.index("- Skill `/ship` (loaded"), section.index("- Skill `/plan` (loaded"))
        self.assertLess(text.index("## Skills and rule files"), text.index("## Conversation"))
        self.assertIn("- Commands and skills run (before /trim; their texts are not in this context, see below): /plan, /ship", text)

    def test_a_skill_run_as_a_slash_command_is_named_and_a_plain_command_is_not(self):
        typed = {**user("/review 42"), "uuid": "u1"}
        body = {**user("Review rules"), "isMeta": True, "parentUuid": "u1"}
        named = {**user("Named rules"), "isMeta": True, "invokedSkill": {"name": "named", "path": "projectSettings:named"}}
        plain = {**user("/model"), "uuid": "u2"}
        section = self.guidance(self.trimmed(typed, body, named, plain))
        self.assertIn("- Skill `/review` (loaded", section)
        self.assertIn("- Skill `/named` (loaded", section)
        self.assertNotIn("/model", section)
        self.assertNotIn("Review rules", section)

    def test_a_skill_loaded_again_is_named_once_at_its_last_load(self):
        section = self.guidance(self.trimmed(
            *loaded_skill("plan", "Plan v1", "p1"), *loaded_skill("ship", "Ship rules", "s1"), *loaded_skill("plan", "Plan v2", "p2"),
        ))
        self.assertEqual(section.count("/plan"), 1)
        self.assertLess(section.index("/plan"), section.index("/ship"))

    def test_rule_files_read_or_loaded_are_named(self):
        section = self.guidance(self.trimmed(
            tool("Read", "r1", file_path="/work/app/.claude/reference/policies/db.md"), result("r1", "rules"),
            *ran("cd /work/app && sed -n 1,80p .claude/rules/git.md && cat docs/notes.md"),
            *ran("cat '/work/app/sub/CLAUDE.md' | head -5"),
            *ran("grep -n x .claude/rules/searched.md"),
            *ran("cat .claude/rules/missing.md", "Exit code 1", failed=True),
            tool("Read", "r2", file_path="/home/me/.claude/projects/p/memory/note.md"), result("r2", "note"),
            {"parentUuid": None, "type": "attachment", "attachment": {"type": "nested_memory", "path": "/work/app/api/CLAUDE.md"}},
        ))
        self.assertIn("- `/work/app/.claude/reference/policies/db.md` (read,", section)
        self.assertIn("- `/work/app/.claude/rules/git.md` (read,", section)
        self.assertIn("- `/work/app/sub/CLAUDE.md` (read,", section)
        self.assertIn("- `/work/app/api/CLAUDE.md` (loaded by Claude Code", section)
        for absent in ("notes.md", "searched.md", "missing.md", "memory/note.md", "rules\n"):
            self.assertNotIn(absent, section)

    def test_a_long_list_of_rule_files_keeps_the_newest(self):
        reads = [step for i in range(35) for step in (tool("Read", f"r{i}", file_path=f"/work/app/.claude/r{i:02}.md"), result(f"r{i}", "x"))]
        section = self.guidance(self.trimmed(*reads))
        self.assertIn("/work/app/.claude/r34.md", section)
        self.assertIn("/work/app/.claude/r05.md", section)
        self.assertNotIn("/work/app/.claude/r04.md", section)
        self.assertIn("- … and 5 older files", section)

    def test_nothing_loaded_adds_no_section(self):
        text = self.trimmed(user("/review 42"), user("Fix it"))
        self.assertNotIn("## Skills and rule files", text)
        self.assertIn("- Commands and skills run (before /trim", text)

    def test_an_earlier_session_names_its_skills_as_that_sessions(self):
        text = self.extract(*loaded_skill("plan", "Plan rules"), user("Fix it"))
        self.assertNotIn("Plan rules", text)
        self.assertIn("## Skills and rule files that session loaded", text)
        self.assertIn("- Skill `/plan` (loaded", text)
        self.assertIn("- Commands and skills run: /plan", text)

    def test_skills_and_reads_of_subagents_are_left_out(self):
        aside = [{**e, "isSidechain": True} for e in loaded_skill("plan", "Plan rules")]
        aside += [{**e, "isSidechain": True} for e in (tool("Read", "r", file_path="/work/app/.claude/x.md"), result("r", "x"))]
        self.assertNotIn("## Skills and rule files", self.trimmed(*aside, user("Fix it")))


def loaded_skill(name, text, use_id=None):
    use_id = use_id or f"skill-{name}"
    body = {**user(text), "isMeta": True, "sourceToolUseID": use_id}
    return [tool("Skill", use_id, skill=name), result(use_id, f"Launching skill: {name}"), body]


if __name__ == "__main__":
    unittest.main()
