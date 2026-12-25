# markdown-to-pdf

Ask Claude for a PDF of a Markdown file and get one you can send: cover page, table of contents, running header, styled tables and code. Turkish characters come out right everywhere, including the cover, the header and code blocks.

The plugin is a skill and a script around [pandoc](https://pandoc.org) and xelatex. Claude puts the title, author and so on in the document's front matter, builds the PDF, and looks at the pages before calling it done.

## Use

Ask in your own words, in any language, for example "make a PDF of docs/report.md", or type `/markdown-to-pdf:markdown-to-pdf docs/report.md`.

The script also works without Claude:

```
pwsh -File scripts/build.ps1 check
pwsh -File scripts/build.ps1 build -Source docs/report.md -Out out/report-v1.0.pdf
```

| Option | Effect |
| --- | --- |
| `-Out` | Where the PDF goes. Default: next to the source. Missing folders are created |
| `-Toc` | Adds a table of contents when the front matter does not |
| `-MainFont`, `-SansFont`, `-MonoFont` | Body, heading and code font |
| `-KeepTex` | Also writes the `.tex`, to diagnose a LaTeX error |

It exits with 0 on success, 1 on a bad argument or a failed build, and 2 when a required tool is missing.

## Front matter

```yaml
---
title: "Quarterly Report"
subtitle: "Results and Outlook"
author:
  - First Author
date: "1 March 2030"
version: "1.0"
status: "Draft"
toc: true
---
```

| Key | Effect |
| --- | --- |
| `title` | Cover page and running header. Without it there is no cover page |
| `subtitle`, `author`, `date`, `status` | Lines on the cover page |
| `version` | Cover page and running header |
| `toc` | Table of contents on its own page |
| `toc-title` | Its heading, "Contents" by default |
| `toc-depth` | How deep it goes, 3 by default |
| `fontsize` | `10pt`, `11pt` (default) or `12pt` |
| `mainfont`, `sansfont`, `monofont` | Body, heading and code font |

## Fonts

Without a choice of yours, the first font in each row that the machine has is used:

| | First choice | Then | Always there |
| --- | --- | --- | --- |
| Body | Cambria | TeX Gyre Pagella | Latin Modern Roman |
| Headings, cover, header | Segoe UI | TeX Gyre Heros | Latin Modern Sans |
| Code | Consolas | DejaVu Sans Mono, Menlo | Latin Modern Mono |

The first choices come with Windows. TeX Gyre is part of the larger TeX distributions, and Latin Modern is what the LaTeX font package itself loads. All of them cover Turkish. Latin Modern Mono has no box-drawing characters, so a directory tree in a code block needs one of the others.

To choose a font, name it in the front matter or on the command line; the command line wins. Use the family name as the system shows it, such as `Liberation Serif`. If a font you named is not installed, the build stops with `Font not found: <name>` and does not pick another one.

`pdffonts report.pdf` (part of Poppler) shows which fonts a PDF really uses.

## Install

You need:

- [PowerShell 7](https://aka.ms/powershell) (`pwsh`), also on Linux and macOS
- [pandoc](https://pandoc.org/installing.html)
- a TeX distribution with xelatex: MiKTeX or TeX Live on Windows, MacTeX on macOS, TeX Live on Linux. On Debian and Ubuntu the packages are `texlive-xetex`, `texlive-latex-recommended`, `texlive-fonts-recommended` and `texlive-plain-generic`

The plugin never installs any of these. If one is missing, Claude tells you and stops.

```
/plugin install markdown-to-pdf --marketplace hasanerdemak/agent-toolkit
```

or from a shell:

```
claude plugin marketplace add hasanerdemak/agent-toolkit
claude plugin install markdown-to-pdf@agent-toolkit
```

Then restart Claude Code, or run `Developer: Reload Window` in VS Code.

## What was tested

- **Windows 11**, pandoc 3.10 and MiKTeX 25.12: real PDFs with the default fonts, and with TeX Gyre and Latin Modern in their place. Every page was looked at, and the text read back from the PDF has the right letters, so searching and copying work.
- **Ubuntu 24.04** in a container, pandoc 3.1.3 and TeX Live 2023: a real PDF with Latin Modern and DejaVu Sans Mono, before the last change to the template, which concerns searching and copying.
- **macOS: not tested.** Neither is Menlo as the code font, nor TeX Gyre on Linux.
- CI has no TeX and no pandoc. It runs the script against stand-ins for both, so it checks the script and not the PDF.

## Good to know

- MiKTeX can be set to download missing TeX packages during a build. That is your MiKTeX setting, and the plugin does not change it.
- When the default fonts are missing, MiKTeX searches for them slowly. A build then takes several times longer. Naming your fonts skips the search.
- Long lines in code blocks do not wrap. About 90 characters fit.
- Words in struck out and underlined text are not hyphenated, so a line of very long ones can run into the margin.
- The words "Version" on the cover, "Table" and "Figure" in captions, and hyphenation are English whatever the language of the document.
- Everything runs on your machine. pandoc only goes online if your document links to an image on the web.

## Development

```
claude plugin validate --strict plugins/markdown-to-pdf
python -m unittest discover -s plugins/markdown-to-pdf/scripts
```
