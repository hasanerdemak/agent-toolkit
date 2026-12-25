import os
import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

SCRIPT = Path(__file__).with_name("send.ps1")
SPLIT = "\n----- split -----\n"
HEADER = "<b>[demo]</b>\n\n"
TELEGRAM_LIMIT = 4096


class Balance(HTMLParser):
    """Fails on what Telegram rejects: a tag closed out of order or left open."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open = []
        self.text = ""

    def handle_starttag(self, tag, attrs):
        self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            raise AssertionError(f"</{tag}> closes nothing")

    def handle_data(self, data):
        self.text += data


class SendTest(unittest.TestCase):
    def setUp(self):
        self.credentials = tempfile.TemporaryDirectory()
        self.addCleanup(self.credentials.cleanup)
        self.folder = Path(self.credentials.name)

    def run_script(self, *args, shell="pwsh", cwd=None):
        return subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *args],
            capture_output=True, encoding="utf-8", errors="replace", cwd=cwd, timeout=120,
            env={**os.environ, "TELEGRAM_NOTIFY_DIR": self.credentials.name},
        )

    def dry_run(self, markdown):
        file = self.folder / "message.md"
        file.write_text(markdown, encoding="utf-8")
        run = self.run_script("-DryRun", "-Source", "demo", "-MessageFile", str(file))
        self.assertEqual(run.returncode, 0, run.stderr)
        parts = run.stdout.replace("\r\n", "\n").removesuffix("\n").split(SPLIT)
        bodies = []
        for part in parts:
            self.assertTrue(part.startswith(HEADER), part[:80])
            self.assertLessEqual(len(part.encode("utf-16-le")) // 2, TELEGRAM_LIMIT)
            self.assertEqual(self.parse(part).open, [])
            bodies.append(part.removeprefix(HEADER))
        return bodies

    @staticmethod
    def parse(html):
        parser = Balance()
        parser.feed(html)
        parser.close()
        return parser

    def assert_fails(self, run, *texts):
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertEqual(run.stdout, "")
        self.assertEqual(len(run.stderr.strip().splitlines()), 1, run.stderr)
        for text in texts:
            self.assertIn(text, run.stderr)

    def test_formatting_table(self):
        rows = {
            "# Title": "<b><u>Title</u></b>",
            "## Section": "<b>Section</b>",
            "#### Deeper": "<b>Deeper</b>",
            "**text**": "<b>text</b>",
            "*text*": "<i>text</i>",
            "~~text~~": "<s>text</s>",
            "`code`": "<code>code</code>",
            "```\na\n  b\n```": "<pre>a\n  b</pre>",
            "```python\nx = 1\n```": "<pre>x = 1</pre>",
            "- item": "\u2022 item",
            "* item": "\u2022 item",
            "1. item": "1. item",
            "> text": "<blockquote>text</blockquote>",
            "[label](https://example.com/a?b=1&c=2)": '<a href="https://example.com/a?b=1&amp;c=2">label</a>',
            "---": "\u2500" * 10,
        }
        # One run for all rows: starting pwsh takes about a second.
        body, = self.dry_run("\n\n".join(rows))
        self.assertEqual(body, "\n\n".join(rows.values()))

    def test_escapes_html_everywhere(self):
        body, = self.dry_run("a < b && c > d\n\n`<b>`\n\n```\n<i> & </i>\n```\n\n**<u>**")
        self.assertEqual(
            body,
            "a &lt; b &amp;&amp; c &gt; d\n\n<code>&lt;b&gt;</code>\n\n<pre>&lt;i&gt; &amp; &lt;/i&gt;</pre>\n\n<b>&lt;u&gt;</b>",
        )

    def test_nested_lists(self):
        body, = self.dry_run("- one\n  - two\n    - three\n1. first\n  2. second")
        self.assertEqual(body, "\u2022 one\n    \u2022 two\n        \u2022 three\n1. first\n    2. second")

    def test_quote_lines_form_one_block(self):
        body, = self.dry_run("> one\n> **two**\nafter\n> last")
        self.assertEqual(body, "<blockquote>one\n<b>two</b></blockquote>\nafter\n<blockquote>last</blockquote>")

    def test_quote_followed_by_a_fence(self):
        body, = self.dry_run("> one\n```\ncode\n```")
        self.assertEqual(body, "<blockquote>one</blockquote>\n<pre>code</pre>")

    def test_a_fence_opened_and_closed_on_one_line_is_code(self):
        body, = self.dry_run("```npm test```\nafter")
        self.assertEqual(body, "<code>npm test</code>\nafter")

    def test_formatting_marks_inside_code_and_addresses_stay(self):
        body, = self.dry_run('`**a**` [x](https://example.com/*a*/~~b~~/"c)')
        self.assertEqual(body, '<code>**a**</code> <a href="https://example.com/*a*/~~b~~/%22c">x</a>')

    def test_overlapping_marks_still_give_valid_html(self):
        body, = self.dry_run("**a *b** c*")
        self.assertEqual(self.parse(body).text, "a b c")

    def test_header_is_the_escaped_source(self):
        run = self.run_script("-DryRun", "-Source", "a<b>&c", "-Message", "hello")
        self.assertEqual(run.stdout.splitlines(), ["<b>[a&lt;b&gt;&amp;c]</b>", "", "hello"])

    def test_header_outside_a_repository_is_the_folder_name(self):
        plain = self.folder / "plain-folder"
        plain.mkdir()
        run = self.run_script("-DryRun", "-Message", "hello", cwd=plain)
        self.assertEqual(run.stdout.splitlines()[0], "<b>[plain-folder]</b>")

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_header_in_a_repository_is_its_top_folder(self):
        inner = self.folder / "my-repo" / "src"
        inner.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(inner.parent)], check=True)
        run = self.run_script("-DryRun", "-Message", "hello", cwd=inner)
        self.assertEqual(run.stdout.splitlines()[0], "<b>[my-repo]</b>")

    def test_splits_on_line_ends(self):
        lines = [f"line {i} " + "x" * 90 for i in range(120)]
        parts = self.dry_run("\n".join(lines))
        self.assertGreater(len(parts), 2)
        self.assertEqual("\n".join(parts).split("\n"), lines)

    def test_a_fence_that_fits_is_kept_whole(self):
        code = "\n".join(["y" * 70] * 30)
        parts = self.dry_run("\n".join(["x" * 90] * 30) + f"\n```\n{code}\n```\nend")
        self.assertEqual(len(parts), 2)
        self.assertIn(f"<pre>{code}</pre>", parts[1])

    def test_a_long_fence_is_closed_and_reopened(self):
        code = [f"    if a < {i} && b: pass" for i in range(600)]
        parts = self.dry_run("before\n```\n" + "\n".join(code) + "\n```\nafter")
        blocks = [re.search(r"<pre>(.*)</pre>", part, re.S) for part in parts]
        inside = [self.parse(block[1]).text for block in blocks if block]
        self.assertGreater(len(inside), 2)
        self.assertEqual("\n".join(inside).split("\n"), code)
        self.assertEqual(parts[0], "before")
        self.assertTrue(parts[-1].endswith("</pre>\nafter"))

    def test_a_long_line_is_split_at_spaces(self):
        text = " ".join(f"word{i}" for i in range(2000))
        parts = self.dry_run(text)
        self.assertGreater(len(parts), 2)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(part.endswith(" ") for part in parts[:-1]))

    def test_a_long_line_without_spaces_is_split_anyway(self):
        for text in ("x" * 9000, "&" * 3000, "\U0001f600" * 5000):
            with self.subTest(text[0]):
                parts = self.dry_run(text)
                self.assertGreater(len(parts), 2)
                self.assertEqual("".join(self.parse(part).text for part in parts), text)

    def test_formatting_goes_on_after_a_cut(self):
        words = " ".join(["word"] * 1500)
        for markdown, tag in ((f"**{words}**", "b"), (f"> {words}", "blockquote"), (f"```\n{words}\n```", "pre")):
            with self.subTest(tag):
                parts = self.dry_run(markdown)
                self.assertEqual(len(parts), 2)
                for part in parts:
                    self.assertTrue(part.startswith(f"<{tag}>") and part.endswith(f"</{tag}>"))

    def test_an_address_too_long_for_a_message_is_sent_as_text(self):
        markdown = f"[label](https://example.com/{'a' * 5000})"
        self.assertEqual("".join(self.dry_run(markdown)), markdown)

    def test_message_file_with_non_ascii_text(self):
        text = "\u00c7al\u0131\u015fma bitti \u2713 \u65e5\u672c\u8a9e \U0001f680"
        self.assertEqual(self.dry_run(text), [text])

    def test_empty_message(self):
        self.assert_fails(self.run_script("-DryRun"), "Message is empty")
        self.assert_fails(self.run_script("-DryRun", "-Message", "  "), "Message is empty")

    def test_missing_message_file(self):
        self.assert_fails(self.run_script("-DryRun", "-MessageFile", str(self.folder / "none.md")), "none.md")

    def test_upload_above_50_mb_is_refused(self):
        big = self.folder / "big.bin"
        with big.open("wb") as file:
            file.truncate(51 * 1024 * 1024)
        for option in ("-VideoFile", "-DocumentFile"):
            with self.subTest(option):
                self.assert_fails(self.run_script("-DryRun", "-Message", "x", option, str(big)), "51 MB", "50 MB")

    def test_missing_token_file(self):
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assert_fails(self.run_script("-Message", "x"), "Token file not found or empty", "bot-token.txt")

    @unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
    def test_windows_powershell_is_told_to_use_powershell_7(self):
        run = self.run_script("-DryRun", "-Message", "x", shell="powershell")
        self.assert_fails(run, "PowerShell 7 is needed", "winget install Microsoft.PowerShell")


if __name__ == "__main__":
    unittest.main()
