# One background navigation and the reads for that document. The caller handles sandbox approval.
$ErrorActionPreference = 'Stop'
$chromeScript = Join-Path $PSScriptRoot 'chrome.ps1'
function Write-ReaderUsage {
    Write-Output '{"ok":false,"error":"USAGE","detail":"read-url.ps1 URL [-WaitText TEXT] [-TimeoutMs 1..120000] [-KeepOpen]"}'
    exit 2
}
if ($args.Count -lt 1) { Write-ReaderUsage }
$url = $args[0]
$keepOpen = $false
$waitText = $null
$timeoutMs = 0
for ($i = 1; $i -lt $args.Count; $i++) {
    switch ($args[$i]) {
        '-KeepOpen' {
            if ($keepOpen) { Write-ReaderUsage }
            $keepOpen = $true
        }
        '-WaitText' {
            $i++
            if ($null -ne $waitText -or $i -ge $args.Count -or
                [string]::IsNullOrWhiteSpace($args[$i]) -or $args[$i].Length -gt 16000) { Write-ReaderUsage }
            $waitText = $args[$i]
        }
        '-TimeoutMs' {
            $i++
            if ($timeoutMs -ne 0 -or $i -ge $args.Count -or $args[$i] -notmatch '^[0-9]{1,6}$') { Write-ReaderUsage }
            $timeoutMs = [int]$args[$i]
            if ($timeoutMs -lt 1 -or $timeoutMs -gt 120000) { Write-ReaderUsage }
        }
        default { Write-ReaderUsage }
    }
}
$address = $null
if (-not [Uri]::TryCreate($url, [UriKind]::Absolute, [ref]$address) -or $address.UserInfo -or
    $address.Scheme -notin @('http', 'https', 'file', 'chrome', 'chrome-extension', 'chrome-untrusted', 'about', 'blob', 'devtools', 'view-source') -or
    ($address.Scheme -eq 'file' -and $url -notmatch '^file://') -or
    ($address.Scheme -in @('http', 'https') -and -not $address.Host)) {
    Write-Output '{"ok":false,"error":"WEB_URL_REQUIRED"}'
    exit 2
}

$jsonOptions = @{}
if ((Get-Command ConvertFrom-Json).Parameters.ContainsKey('DateKind')) { $jsonOptions['DateKind'] = 'String' }

function Invoke-ChromeStep {
    $reply = & $chromeScript @args | ConvertFrom-Json @jsonOptions
    if ($null -eq $reply.ok) { throw 'NO_BRIDGE_RESULT' }
    if (-not $reply.ok) {
        $failure = [InvalidOperationException]::new($reply.error)
        if ($reply.detail) { $failure.Data['detail'] = $reply.detail }
        if ($reply.guide) { $failure.Data['guide'] = $reply.guide }
        throw $failure
    }
    return $reply.data
}

function Wait-ReaderContent {
    $readArgs = @('read-start', $chromeTabId)
    if ($null -ne $waitText) { $readArgs += $waitText }
    if (-not $timeoutMs) { return Invoke-ChromeStep @readArgs }

    # Each native request has a 15 s deadline. Repeat only read-only waits,
    # always on the same tab and within the caller's total wait budget.
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $remaining = $timeoutMs
    do {
        $step = $readArgs + @('--timeout-ms', [Math]::Min(10000, [int]$remaining))
        try { return Invoke-ChromeStep @step }
        catch {
            $remaining = $timeoutMs - $clock.ElapsedMilliseconds
            if ($remaining -le 0 -or $_.Exception.Message -notin @(
                'WAIT_TIMEOUT','NO_PAGE_TEXT','CONTENT_NOT_READY','EXPECTED_TEXT_MISSING'
            )) { throw }
        }
    } while ($remaining -gt 0)
}

$stage = 'open'
$opened = $null
$chromeTabId = $null
$legacy = $false
$temporary = -not $keepOpen -and $address.Scheme -in @('http', 'https')
try {
    if ($temporary) {
        try { $opened = Invoke-ChromeStep open $url --temporary }
        catch {
            # Old hosts reject the flag before sending it. Old workers reject
            # the distinct action before creating a tab. Never replay uncertain opens.
            if ($_.Exception.Message -notin @('USAGE', 'EXTENSION_RELOAD_REQUIRED')) { throw }
            $legacy = $true
            $opened = Invoke-ChromeStep open $url
        }
    } else { $opened = Invoke-ChromeStep open $url }
    $chromeTabId = $opened.tabId
    if ($opened.route -eq 'browser-ui') { throw 'BROWSER_UI_REQUIRED' }
    if (-not $opened.siteShared) { throw 'SITE_NOT_SHARED' }
    if ($null -eq $chromeTabId) { throw 'INVALID_TAB' }

    $stage = 'wait'
    $first = Wait-ReaderContent
    if (-not $first.matched -or -not $first.documentId -or -not $first.url) { throw 'NO_PAGE_RESULT' }

    $stage = 'read'
    $body = [Text.StringBuilder]::new()
    $part = $first
    while ($true) {
        if ($part.documentId -cne $first.documentId -or $part.url -cne $first.url -or
            $part.snapshotId -cne $first.snapshotId) { throw 'PAGE_CHANGED' }
        if ($part.title -cne $first.title -or $part.total -ne $first.total -or $part.source -cne $first.source) {
            throw 'PAGE_CHANGED'
        }
        if ($part.offset -ne $body.Length -or $part.text -isnot [string] -or $null -eq $part.total) {
            throw 'INVALID_PAGE_RESULT'
        }
        [void]$body.Append($part.text)
        if ($null -eq $part.nextOffset) { break }
        if (-not $first.snapshotId -or $part.nextOffset -ne $body.Length -or
            $part.nextOffset -le $part.offset -or $part.nextOffset -ge $first.total) { throw 'INVALID_PAGE_RESULT' }
        $part = Invoke-ChromeStep read $chromeTabId $body.Length $first.documentId $first.snapshotId
    }
    if ($body.Length -ne $first.total) { throw 'INVALID_PAGE_RESULT' }
    if ($body.Length -eq 0) { throw 'NO_PAGE_TEXT' }

    $first.text = $body.ToString()
    $first.nextOffset = $null
    $first.PSObject.Properties.Remove('matched')
    $first.PSObject.Properties.Remove('snapshotId')
    Add-Member -InputObject $first -NotePropertyName tabId -NotePropertyValue $chromeTabId
    $response = [ordered]@{ ok = $true; data = $first }
} catch {
    $response = [ordered]@{ ok = $false; error = $_.Exception.Message; stage = $stage }
    if ($null -ne $chromeTabId) { $response.tabId = $chromeTabId }
    if ($_.Exception.Data['detail']) { $response.detail = $_.Exception.Data['detail'] }
    if ($_.Exception.Data['guide']) { $response.guide = $_.Exception.Data['guide'] }
} finally {
    if ($null -ne $chromeTabId) {
        if ($keepOpen) { $response.cleanup = @{ closed = $false; reason = 'KEEP_OPEN' } }
        elseif ($opened.reused -eq $true -or -not $temporary) {
            $response.cleanup = @{ closed = $false; reason = 'REUSED_TAB' }
        } elseif ($legacy -or $opened.reused -ne $false -or -not $opened.closeToken) {
            $response.cleanup = @{ closed = $false; reason = 'NO_CLOSE_TOKEN' }
        } elseif ($response.error -eq 'PDF_VIEWER_REQUIRED') {
            $response.cleanup = @{ closed = $false; reason = 'PDF_VIEWER_REQUIRED'; closeToken = $opened.closeToken }
        } else {
            try { $response.cleanup = Invoke-ChromeStep close $chromeTabId --token $opened.closeToken }
            catch {
                # A cleanup failure must not discard the article or mask the original failure.
                $reason = $_.Exception.Message
                $closed = if ($reason -in @('TAB_NOT_OWNED', 'TAB_PROTECTED', 'TARGET_CHANGED')) { $false } else { $null }
                $response.cleanup = @{ closed = $closed; reason = $reason }
            }
        }
    }
}
ConvertTo-Json -Compress -Depth 5 -InputObject $response
if (-not $response.ok) { exit 1 }
exit 0
