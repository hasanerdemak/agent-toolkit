<#
.SYNOPSIS
  Build a professional PDF from a Markdown file with pandoc and xelatex.

.DESCRIPTION
  Title, author, date, table of contents and fonts come from the YAML front matter of the Markdown file.
  'check' verifies the toolchain without building.

  Exit codes: 0 success, 1 bad argument or failed build, 2 a required tool is missing.

.EXAMPLE
  ./build.ps1 check
  ./build.ps1 build -Source docs/report.md
  ./build.ps1 build -Source docs/report.md -Out out/report-v1.0.pdf -Toc
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('check', 'build')]
    [string]$Action,

    [string]$Source,
    [string]$Out,

    # Force a table of contents on. Front matter 'toc: true' does the same.
    [switch]$Toc,

    # These win over the front matter. The defaults live in template.latex.
    [string]$MainFont,
    [string]$MonoFont,
    [string]$SansFont,

    # Keep the intermediate .tex next to the output, for diagnosing a LaTeX error.
    [switch]$KeepTex
)

$ErrorActionPreference = 'Stop'

$EXIT_UNAVAILABLE = 2

# '#Requires -Version 7' would print a multi-line error. This file has to stay ASCII and parse under 5.1 to get here.
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::WriteLine("PowerShell 7 is required, this is $($PSVersionTable.PSVersion). Run the script with 'pwsh' (https://aka.ms/powershell).")
    exit $EXIT_UNAVAILABLE
}

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Write-Info { param([string]$m) Write-Host $m -ForegroundColor Cyan }
function Write-Ok { param([string]$m) Write-Host $m -ForegroundColor Green }
function Write-Err { param([string]$m) Write-Host $m -ForegroundColor Red }

function Stop-FailedBuild {
    param([object[]]$Log)

    Write-Err 'pandoc/xelatex failed.'
    # LaTeX errors are the informative lines; the rest is progress noise. "I can't find file" is what TeX Live
    # prints when the template probes for a font that is not there, which is not an error.
    $lines = @($Log | Select-String -Pattern '^!|^l\.\d+ |LaTeX Error|Undefined control sequence|not found' |
            Where-Object { $_ -notmatch "^! (I can't find file|Emergency stop)" } | Select-Object -First 20)
    if (-not $lines) { $lines = @($Log | Select-Object -Last 20) }
    $lines | ForEach-Object { Write-Host "  $_" }
    if (-not $KeepTex) {
        Write-Host ''
        Write-Host 'Re-run with -KeepTex to inspect the generated .tex.'
    }
    exit 1
}

$TemplatePath = Join-Path $PSScriptRoot 'template.latex'

$missing = @('pandoc', 'xelatex' | Where-Object { -not (Get-Command $_ -CommandType Application -ErrorAction SilentlyContinue) })

if ($Action -eq 'check') {
    if ($missing) {
        Write-Err ("Missing from PATH: {0}" -f ($missing -join ', '))
        Write-Host ''
        Write-Host 'pandoc : https://pandoc.org/installing.html'
        Write-Host 'xelatex: install MiKTeX (Windows), MacTeX (macOS) or TeX Live, then reopen the shell'
        exit $EXIT_UNAVAILABLE
    }
    Write-Ok 'Toolchain available.'
    Write-Host ("  pandoc   : {0}" -f (pandoc --version | Select-Object -First 1))
    Write-Host ("  xelatex  : {0}" -f (xelatex --version | Select-Object -First 1))
    Write-Host ("  template : {0}" -f $TemplatePath)
    exit 0
}

if ($missing) {
    Write-Err ("Cannot build. Missing from PATH: {0}. Run 'check' for install hints." -f ($missing -join ', '))
    exit $EXIT_UNAVAILABLE
}

if (-not $Source) { Write-Err 'Provide -Source <markdown file>.'; exit 1 }
if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { Write-Err "Source not found: $Source"; exit 1 }
if (-not (Test-Path -LiteralPath $TemplatePath)) { Write-Err "Template not found: $TemplatePath"; exit 1 }

$src = (Resolve-Path -LiteralPath $Source).ProviderPath

if (-not $Out) {
    $Out = [System.IO.Path]::ChangeExtension($src, '.pdf')
}
$outDir = Split-Path -Parent $Out
if ($outDir -and -not (Test-Path -LiteralPath $outDir)) {
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
}

$pandocArgs = @(
    $src
    '--from', 'markdown+yaml_metadata_block+pipe_tables+backtick_code_blocks+fenced_code_attributes+implicit_figures+footnotes+definition_lists+task_lists'
    '--template', $TemplatePath
    # pandoc looks for images in the current directory, not next to the document.
    '--resource-path', ((Split-Path -Parent $src), '.' -join [System.IO.Path]::PathSeparator)
    '--pdf-engine', 'xelatex'
    '--pdf-engine-opt=-interaction=nonstopmode'
    # Deprecated since pandoc 3.8, but its replacement does not exist in older versions.
    '--highlight-style', 'tango'
    # Long tables split across pages instead of overflowing the margin.
    '--columns', '90'
)

if ($Toc) { $pandocArgs += @('--toc', '-V', 'toc=true') }
if ($MainFont) { $pandocArgs += @('-V', "mainfont=$MainFont") }
if ($MonoFont) { $pandocArgs += @('-V', "monofont=$MonoFont") }
if ($SansFont) { $pandocArgs += @('-V', "sansfont=$SansFont") }

Write-Info "Building $([System.IO.Path]::GetFileName($src)) -> $Out"

if ($KeepTex) {
    # A separate run, because pandoc deletes the .tex it hands to xelatex. This one does not start xelatex.
    $tex = [System.IO.Path]::ChangeExtension($Out, '.tex')
    $output = & pandoc @pandocArgs -o $tex 2>&1
    if ($LASTEXITCODE -ne 0) { Stop-FailedBuild $output }
    Write-Host "  intermediate: $tex"
}

$output = & pandoc @pandocArgs -o $Out 2>&1
if ($LASTEXITCODE -ne 0) { Stop-FailedBuild $output }

if (-not (Test-Path -LiteralPath $Out)) {
    Write-Err "pandoc reported success but $Out does not exist."
    exit 1
}

# A missing image or glyph is only a warning to pandoc, and the PDF is wrong all the same.
$output | Select-String -SimpleMatch '[WARNING]' | Where-Object { $_ -notmatch 'Deprecated: --highlight-style' } |
    ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }

$size = [math]::Round((Get-Item -LiteralPath $Out).Length / 1KB, 1)
Write-Ok "OK  $Out  (${size} KB)"
exit 0
