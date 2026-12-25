---
name: markdown-to-pdf
description: Use when the user wants a Markdown file turned into a PDF, e.g. "make a PDF of this doc", "export the report as PDF", "I need this .md as a PDF to send", in any language. Builds with pandoc and xelatex from a bundled template with a cover page, table of contents, running header and full Turkish character support. Not for reading, merging or editing existing PDFs.
argument-hint: <markdown file>
---

# Markdown to PDF

Turns a Markdown file into a PDF that is ready to send: cover page, table of contents, running header, styled tables and code. xelatex rather than pdflatex, because pdflatex mangles Turkish characters.

The script needs PowerShell 7 (`pwsh`), pandoc and xelatex.

## Steps

1. Check the toolchain once per session.

   ```
   pwsh -NoProfile -File "${CLAUDE_PLUGIN_ROOT}/scripts/build.ps1" check
   ```

   Exit code 2 means a tool is missing. Say which one, pass on the install hint the script prints, and stop. The same goes for a missing `pwsh`.

2. Put the metadata in the document's front matter, not on the command line, so that a rebuild needs no arguments to remember.

   ```yaml
   ---
   title: "Quarterly Report"
   subtitle: "Results and Outlook"
   author:
     - First Author
     - Second Author
   date: "1 March 2030"
   version: "1.0"
   status: "Draft"
   toc: true
   toc-title: "Contents"
   toc-depth: 3
   ---
   ```

   | Key | Effect |
   | --- | --- |
   | `title` | Cover page and running header. Without it there is no cover page |
   | `subtitle`, `author`, `date`, `status` | Lines on the cover page |
   | `version` | Cover page and running header |
   | `toc` | Table of contents on its own page |
   | `toc-title` | Heading of the contents, "Contents" by default. Set it when the document is in another language, e.g. `İçindekiler` for Turkish |
   | `toc-depth` | How deep the contents go, 3 by default |
   | `fontsize` | `10pt`, `11pt` (default) or `12pt` |
   | `mainfont`, `sansfont`, `monofont` | Body, heading and code font. Leave them out unless the user asks for a font |

   Ask before you invent a value the document does not give, such as an author or a version.

3. Build.

   ```
   pwsh -NoProfile -File "${CLAUDE_PLUGIN_ROOT}/scripts/build.ps1" build -Source "docs/report.md" -Out "out/report-v1.0.pdf"
   ```

   - `-Out` defaults to the source path with a `.pdf` extension. Missing folders are created.
   - `-Toc` adds the contents when the front matter does not.
   - `-MainFont`, `-SansFont` and `-MonoFont` win over the front matter.
   - `-KeepTex` also writes the `.tex` next to the PDF. Use it only to diagnose a LaTeX error.

   A long document takes a while. Do not run it again because it feels slow. Yellow `[WARNING]` lines after a successful build mean something is missing from the PDF, such as an image or a character the font does not have.

4. Look at the PDF before you call it done. Exit code 0 means LaTeX did not crash, not that the document is right. Read every page of a short document, and at least the cover, the contents and every page with a table, image or code block of a long one. Check:

   - special characters everywhere, including the cover, the running header and code
   - the contents: heading, depth, page numbers
   - tables and code that run past the margin
   - blank pages, and headings left alone at the bottom of a page

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `Font not found: X` | The font named on the command line or in the front matter is not installed. Correct the name or remove it to get the defaults |
| Boxes, gaps or a `Missing character` warning | The font does not have that character. Go back to the default fonts, or replace the character |
| A table runs past the margin | Too many columns or a very long cell. Shorten it, move detail to a footnote, or split the table |
| Code runs off the page | Long lines do not wrap. Break them in the source; about 90 characters fit |
| `File 'x.sty' not found` or a font metric error | The TeX distribution lacks a package. Tell the user which one |
| The build hangs | MiKTeX may be waiting for an answer about a missing package. Ask the user to run the build once in their own terminal |

MiKTeX prints `major issue: So far, you have not checked for MiKTeX updates` on every run. That is noise.

## Rules

- **Never install a TeX distribution, a TeX package or a font.** Report what is missing; installing is the user's decision.
- Never edit `template.latex` to work around a problem in the document. Change the document.
- Put the version in the file name of anything that will be sent to someone, such as `report-v1.0.pdf`.
- Do not commit generated PDFs unless the project asks for it. They are build output.
