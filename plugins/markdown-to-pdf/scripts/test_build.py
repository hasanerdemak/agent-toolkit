import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("build.ps1")
PWSH = shutil.which("pwsh")
WINDOWS_POWERSHELL = shutil.which("powershell")

# Stands in for pandoc and xelatex: records its arguments and writes the -o file.
STUB = """
import json, os, pathlib, sys
tool, *args = sys.argv[1:]
if args == ["--version"]:
    print(tool + " 9.9")
    sys.exit()
with open(os.environ["STUB_CALLS"], "a", encoding="utf-8") as calls:
    calls.write(json.dumps(args) + "\\n")
print(os.environ.get("STUB_OUTPUT", ""), file=sys.stderr)
code = int(os.environ.get("STUB_EXIT", 0))
if code == 0 and "STUB_NO_FILE" not in os.environ:
    pathlib.Path(args[args.index("-o") + 1]).write_text("pdf")
sys.exit(code)
"""


@unittest.skipUnless(PWSH, "needs PowerShell 7")
class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls_file = self.root / "calls.jsonl"
        self.source = self.root / "belge ığüşöç.md"
        self.source.write_text("# Text\n", encoding="utf-8")

    def install(self, *tools):
        stub = self.bin / "stub.py"
        stub.write_text(STUB, encoding="utf-8")
        for tool in tools:
            if os.name == "nt":
                (self.bin / f"{tool}.cmd").write_text(f'@"{sys.executable}" "{stub}" {tool} %*\n')
            else:
                path = self.bin / tool
                path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{stub}" {tool} "$@"\n')
                path.chmod(0o755)

    def run_script(self, *args, shell=PWSH, **env):
        # Only the stand-ins are on PATH, so real tools on the machine do not change the result.
        env = {**os.environ, "PATH": str(self.bin), "STUB_CALLS": str(self.calls_file), "NO_COLOR": "1", **env}
        done = subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), *map(str, args)],
            cwd=self.root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def build(self, *args, **env):
        self.install("pandoc", "xelatex")
        return self.run_script("build", "-Source", self.source, *args, **env)

    def calls(self):
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text(encoding="utf-8").splitlines()]

    def test_check_names_every_missing_tool(self):
        code, out = self.run_script("check")
        self.assertEqual(code, 2)
        self.assertIn("Missing from PATH: pandoc, xelatex", out)

    def test_check_names_only_the_missing_tool(self):
        self.install("pandoc")
        code, out = self.run_script("check")
        self.assertEqual(code, 2)
        self.assertIn("Missing from PATH: xelatex", out)

    def test_check_passes_with_both_tools(self):
        self.install("pandoc", "xelatex")
        code, out = self.run_script("check")
        self.assertEqual(code, 0)
        self.assertIn("pandoc 9.9", out)
        self.assertIn("xelatex 9.9", out)

    def test_build_with_a_missing_tool_does_not_start_pandoc(self):
        self.install("pandoc")
        code, out = self.run_script("build", "-Source", self.source)
        self.assertEqual(code, 2)
        self.assertIn("Missing from PATH: xelatex", out)
        self.assertEqual(self.calls(), [])

    def test_argument_errors(self):
        self.install("pandoc", "xelatex")
        for args, message in (
            (["build"], "Provide -Source"),
            (["build", "-Source", "nowhere.md"], "Source not found: nowhere.md"),
            (["build", "-Source", self.bin], "Source not found"),
            (["publish"], "publish"),
        ):
            with self.subTest(args=args):
                code, out = self.run_script(*args)
                self.assertEqual(code, 1)
                self.assertIn(message, out)
        self.assertEqual(self.calls(), [])

    def test_defaults(self):
        code, out = self.build()
        self.assertEqual(code, 0, out)
        [args] = self.calls()
        pdf = self.source.with_suffix(".pdf")
        self.assertEqual(args[0], str(self.source))
        self.assertEqual(args[args.index("-o") + 1], str(pdf))
        self.assertTrue(pdf.exists())
        self.assertEqual(args[args.index("--template") + 1], str(SCRIPT.with_name("template.latex")))
        self.assertEqual(args[args.index("--pdf-engine") + 1], "xelatex")
        self.assertEqual(args[args.index("--resource-path") + 1], os.pathsep.join([str(self.root), "."]))
        self.assertNotIn("--toc", args)
        self.assertNotIn("-V", args)

    def test_creates_the_output_folder(self):
        out_file = Path("new folder") / "deep" / "report-v1.0.pdf"
        code, out = self.build("-Out", out_file)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / out_file).exists())

    def test_options_reach_pandoc(self):
        code, out = self.build("-Toc", "-MainFont", "Main Şerif", "-MonoFont", "Mono", "-SansFont", "Sans")
        self.assertEqual(code, 0, out)
        [args] = self.calls()
        self.assertIn("--toc", args)
        variables = [args[i + 1] for i, a in enumerate(args) if a == "-V"]
        self.assertEqual(variables, ["toc=true", "mainfont=Main Şerif", "monofont=Mono", "sansfont=Sans"])

    def test_keep_tex_writes_the_tex_next_to_the_pdf(self):
        code, out = self.build("-Out", "report.pdf", "-KeepTex")
        self.assertEqual(code, 0, out)
        self.assertEqual([args[args.index("-o") + 1] for args in self.calls()], ["report.tex", "report.pdf"])
        self.assertTrue((self.root / "report.tex").exists())

    def test_keep_tex_stops_when_the_tex_cannot_be_written(self):
        code, out = self.build("-KeepTex", STUB_EXIT="64")
        self.assertEqual(code, 1)
        self.assertEqual(len(self.calls()), 1)
        self.assertNotIn("intermediate", out)

    def test_failure_shows_the_latex_error_without_the_noise(self):
        code, out = self.build(STUB_EXIT="43", STUB_OUTPUT="progress noise\n! I can't find file `Cambria'.\n! Font not found: Missing Serif.")
        self.assertEqual(code, 1)
        self.assertIn("! Font not found: Missing Serif.", out)
        self.assertNotIn("progress noise", out)
        self.assertNotIn("Cambria", out)
        self.assertIn("-KeepTex", out)

    def test_failure_without_a_latex_error_shows_what_pandoc_said(self):
        code, out = self.build(STUB_EXIT="64", STUB_OUTPUT="YAML parse exception at line 3")
        self.assertEqual(code, 1)
        self.assertIn("YAML parse exception at line 3", out)

    def test_success_without_a_file_is_a_failure(self):
        code, out = self.build(STUB_NO_FILE="1")
        self.assertEqual(code, 1)
        self.assertIn("does not exist", out)

    def test_success_still_shows_warnings(self):
        warnings = "[WARNING] Deprecated: --highlight-style. Use another.\n[WARNING] Could not fetch resource logo.png"
        code, out = self.build(STUB_OUTPUT=warnings)
        self.assertEqual(code, 0)
        self.assertIn("Could not fetch resource logo.png", out)
        self.assertNotIn("Deprecated", out)

    @unittest.skipUnless(WINDOWS_POWERSHELL, "needs Windows PowerShell")
    def test_windows_powershell_gets_one_clear_line(self):
        code, out = self.run_script("check", shell=WINDOWS_POWERSHELL)
        self.assertEqual(code, 2)
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.assertIn("PowerShell 7 is required", out)


if __name__ == "__main__":
    unittest.main()
