param(
    [string]$Message,
    [string]$MessageFile,
    [string]$Source,
    [string]$VideoFile,
    [string]$DocumentFile,
    [switch]$DryRun
)

# Windows PowerShell 5.1 must be able to parse this whole file to reach this check: no PowerShell 7 syntax and ASCII only.
if ($PSVersionTable.PSVersion.Major -lt 7) {
    [Console]::Error.WriteLine("telegram-notify: PowerShell 7 is needed, this is $($PSVersionTable.PSVersion). Install it with 'winget install Microsoft.PowerShell' or from https://aka.ms/powershell, then run the script with 'pwsh'.")
    exit 1
}

$ErrorActionPreference = 'Stop'
trap {
    [Console]::Error.WriteLine("telegram-notify: $($_.Exception.Message)")
    exit 1
}
# A redirected stdout uses the console's legacy code page on Windows, which cannot hold every character.
if ([Console]::IsOutputRedirected) { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) }

$credentialDir = if ($env:TELEGRAM_NOTIFY_DIR) { $env:TELEGRAM_NOTIFY_DIR } else { Join-Path $HOME '.secrets' 'telegram' }
$tokenFile = Join-Path $credentialDir 'bot-token.txt'
$chatFile = Join-Path $credentialDir 'chat-id.txt'

# Telegram allows 4096 characters after parsing. Counting the HTML too is stricter and leaves no doubt.
$maxLength = 4000
$mark = [string][char]1

function Get-Upload([string]$path) {
    $file = Get-Item -LiteralPath $path
    if ($file.Length -gt 50MB) { throw "$($file.Name) is $([math]::Round($file.Length / 1MB, 1)) MB; the Telegram bot upload limit is 50 MB." }
    $file
}

if ($MessageFile) { $Message = Get-Content -Raw -Encoding utf8 -LiteralPath $MessageFile }
if ([string]::IsNullOrWhiteSpace($Message)) { throw 'Message is empty. Pass -Message or -MessageFile.' }
$video = if ($VideoFile) { Get-Upload $VideoFile }
$document = if ($DocumentFile) { Get-Upload $DocumentFile }

function ConvertTo-Html([string]$s) { $s.Replace('&', '&amp;').Replace('<', '&lt;').Replace('>', '&gt;') }

function Convert-Inline([string]$s) {
    $s = ConvertTo-Html $s
    # Code and link addresses are set aside so that a * or ~~ inside them is not read as formatting.
    $held = [System.Collections.Generic.List[string]]::new()
    $s = [regex]::Replace($s, '(`+)([^`]+)\1', [System.Text.RegularExpressions.MatchEvaluator] {
            param($m) $held.Add("<code>$($m.Groups[2].Value)</code>"); "$mark$($held.Count - 1)$mark" })
    # A tag cannot be split, so an address too long for one message stays literal text.
    $s = [regex]::Replace($s, "\[([^\]]+)\]\((https?://[^)\s$mark]{1,2000})\)", [System.Text.RegularExpressions.MatchEvaluator] {
            param($m) $held.Add("<a href=`"$($m.Groups[2].Value.Replace('"', '%22'))`">"); "$mark$($held.Count - 1)$mark$($m.Groups[1].Value)</a>" })
    $s = [regex]::Replace($s, '\*\*(.+?)\*\*', '<b>$1</b>')
    $s = [regex]::Replace($s, '(?<![\*\w])\*(?![\s\*])(.+?)(?<![\s\*])\*(?![\*\w])', '<i>$1</i>')
    $s = [regex]::Replace($s, '~~(.+?)~~', '<s>$1</s>')
    [regex]::Replace($s, "$mark(\d+)$mark", [System.Text.RegularExpressions.MatchEvaluator] { param($m) $held[[int]$m.Groups[1].Value] })
}

# Telegram HTML has no headings or lists, so they become bold lines and bullet/number prefixes.
function Convert-Markdown([string[]]$lines) {
    $out = [System.Collections.Generic.List[string]]::new()
    $pre = $null
    $inQuote = $false
    foreach ($line in $lines) {
        if ($line -match '^\s*```[^`]*$') {
            if ($inQuote) { $out[$out.Count - 1] += '</blockquote>'; $inQuote = $false }
            if ($null -eq $pre) { $pre = [System.Collections.Generic.List[string]]::new() }
            else { $out.Add('<pre>' + (ConvertTo-Html ($pre -join "`n")) + '</pre>'); $pre = $null }
            continue
        }
        if ($null -ne $pre) { $pre.Add($line); continue }

        $isQuote = $line -match '^\s*>\s?(.*)$'
        if ($isQuote) { $body = $Matches[1] }
        if ($inQuote -and -not $isQuote) { $out[$out.Count - 1] += '</blockquote>'; $inQuote = $false }
        if ($isQuote) {
            $out.Add($(if ($inQuote) { '' } else { '<blockquote>' }) + (Convert-Inline $body))
            $inQuote = $true
            continue
        }

        if ($line -match '^\s*#\s+(.*)$') { $out.Add("<b><u>$(Convert-Inline $Matches[1])</u></b>") }
        elseif ($line -match '^\s*#{2,6}\s+(.*)$') { $out.Add("<b>$(Convert-Inline $Matches[1])</b>") }
        elseif ($line -match '^\s*(-{3,}|\*{3,}|_{3,})\s*$') { $out.Add([string][char]0x2500 * 10) }
        elseif ($line -match '^(\s*)[-*+]\s+(.*)$') { $out.Add((' ' * $Matches[1].Length * 2) + [char]0x2022 + ' ' + (Convert-Inline $Matches[2])) }
        elseif ($line -match '^(\s*)(\d+)[.)]\s+(.*)$') { $out.Add((' ' * $Matches[1].Length * 2) + "$($Matches[2]). " + (Convert-Inline $Matches[3])) }
        else { $out.Add((Convert-Inline $line)) }
    }
    if ($inQuote) { $out[$out.Count - 1] += '</blockquote>' }
    if ($null -ne $pre) { $out.Add('<pre>' + (ConvertTo-Html ($pre -join "`n")) + '</pre>') }
    $out -join "`n"
}

function Get-Closers([string[]]$open) {
    $closers = ''
    foreach ($tag in $open) { $closers = ($tag -replace '^<(\w+).*$', '</$1>') + $closers }
    $closers
}

# Cuts HTML into parts of at most $limit characters. Tags open at a cut are closed there and opened again in the next part.
# The cut is the last one that fits, in this order: a line end outside a block, a line end inside one, a space, anywhere.
function Split-Html([string]$html, [int]$limit) {
    $tokens = [regex]::Matches($html, '<[^>]+>|&\w+;|[\uD800-\uDBFF][\uDC00-\uDFFF]|[\s\S]').Value
    [string[]]$open = @()
    $closers = ''
    $part = ''
    $hasText = $false
    $cuts = @($null, $null, $null)
    $first = 0
    $i = 0
    while ($i -lt $tokens.Count) {
        $token = $tokens[$i]
        if ($token -eq "`n" -and $hasText) {
            $cuts[$(if ($open.Count) { 1 } else { 0 })] = @{ Part = $part + $closers; Open = $open; Next = $i + 1 }
        }

        $add = $token
        $nextOpen = $open
        $nextClosers = $closers
        if ($token -match '^</(\w+)>$') {
            $at = $open.Count - 1
            while ($open[$at] -notmatch "^<$($Matches[1])\b") { $at-- }
            # Overlapping Markdown such as **a *b** c* closes tags out of order, which Telegram rejects.
            [string[]]$inner = @($open | Select-Object -Skip ($at + 1))
            $add = (Get-Closers $inner) + $token + (-join $inner)
            [string[]]$nextOpen = @($open | Select-Object -First $at) + $inner
            $nextClosers = Get-Closers $nextOpen
        } elseif ($token.Length -gt 1 -and $token[0] -eq '<') {
            [string[]]$nextOpen = $open + $token
            $nextClosers = Get-Closers $nextOpen
        }

        if ($i -gt $first -and $part.Length + $add.Length + $nextClosers.Length -gt $limit) {
            $cut = $cuts | Where-Object { $_ } | Select-Object -First 1
            if (-not $cut) { $cut = @{ Part = $part + $closers; Open = $open; Next = $i } }
            $cut.Part
            $open = $cut.Open
            $closers = Get-Closers $open
            $part = -join $open
            $hasText = $false
            $cuts = @($null, $null, $null)
            $first = $i = $cut.Next
            continue
        }

        $part += $add
        $open = $nextOpen
        $closers = $nextClosers
        if ($token -notmatch '^(<.+|\s)$') { $hasText = $true }
        $i++
        if ($token -eq ' ' -and $hasText) { $cuts[2] = @{ Part = $part + $closers; Open = $open; Next = $i } }
    }
    $part + $closers
}

if (-not $Source) {
    $top = if (Get-Command git -ErrorAction Ignore) { git rev-parse --show-toplevel 2>$null }
    $Source = Split-Path -Leaf $(if ($top) { $top } else { (Get-Location).Path })
}

$header = "<b>[$(ConvertTo-Html $Source)]</b>`n`n"
$html = Convert-Markdown ($Message.Replace($mark, '').Trim() -split "`r?`n")
$parts = @(Split-Html $html ($maxLength - $header.Length) | ForEach-Object { $header + $_ })

if ($DryRun) { $parts -join "`n----- split -----`n"; return }

$token = if (Test-Path -LiteralPath $tokenFile) { "$(Get-Content -Raw -LiteralPath $tokenFile)".Trim() }
if (-not $token) { throw "Token file not found or empty: $tokenFile" }
$api = "https://api.telegram.org/bot$token"

function Invoke-Telegram([string]$method, [hashtable]$request = @{}) {
    try {
        Invoke-RestMethod -Uri "$api/$method" @request
    } catch {
        # The default error text can carry the request URL, which embeds the token.
        $detail = $_.ErrorDetails.Message
        if (-not $detail) { $detail = $_.Exception.GetType().Name }
        throw "Telegram $method failed: $(($detail.Replace($token, '<token>') -replace '\s+', ' ').Trim())"
    }
}

$chatId = if (Test-Path -LiteralPath $chatFile) { "$(Get-Content -Raw -LiteralPath $chatFile)".Trim() }
if (-not $chatId) {
    $updates = Invoke-Telegram 'getUpdates'
    $chat = $updates.result | ForEach-Object { $_.message.chat } | Where-Object { $_ -and $_.type -eq 'private' } | Select-Object -Last 1
    if (-not $chat) { throw 'No private chat found. Open the bot in Telegram, press Start, send any message, then retry.' }
    $chatId = "$($chat.id)"
    Set-Content -NoNewline -Encoding ascii -LiteralPath $chatFile $chatId
}

foreach ($part in $parts) {
    $body = @{ chat_id = $chatId; text = $part; parse_mode = 'HTML'; link_preview_options = @{ is_disabled = $true } } | ConvertTo-Json -Compress
    $null = Invoke-Telegram 'sendMessage' @{ Method = 'Post'; ContentType = 'application/json; charset=utf-8'; Body = [Text.Encoding]::UTF8.GetBytes($body) }
}
$sent = "$($parts.Count) message(s)"
if ($video) {
    $null = Invoke-Telegram 'sendVideo' @{ Method = 'Post'; Form = @{ chat_id = $chatId; video = $video; supports_streaming = 'true' } }
    $sent += " and video $($video.Name)"
}
if ($document) {
    # sendDocument keeps the original file; sendPhoto would recompress and cap the resolution.
    $null = Invoke-Telegram 'sendDocument' @{ Method = 'Post'; Form = @{ chat_id = $chatId; document = $document } }
    $sent += " and file $($document.Name)"
}
"Sent to Telegram ($sent), source: $Source"
