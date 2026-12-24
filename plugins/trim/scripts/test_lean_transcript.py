import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import lean_transcript

HERE = "-work-app"
ELSEWHERE = "-work-site"


def user(text):
    return {"type": "user", "timestamp": "2026-01-02T10:00:00Z", "cwd": "/work/app", "message": {"content": text}}


def reply(text):
    return {"type": "assistant", "timestamp": "2026-01-02T10:01:00Z", "message": {"id": text, "content": [{"type": "text", "text": text}]}}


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
        path.parent.mkdir(exist_ok=True)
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


if __name__ == "__main__":
    unittest.main()
