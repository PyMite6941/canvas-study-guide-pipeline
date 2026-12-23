# run-canvas-mcp.ps1 - fetch a fresh cookie each Cline invocation, then launch canvas-student-mcp
$ErrorActionPreference = "Continue"
$dir = $PSScriptRoot
if (-not $dir) { $dir = (Get-Location).Path }

function Log($m) { [Console]::Error.WriteLine("[canvas-wrapper] " + $m) }

function Port-Open([int]$p) {
    # raw TCP connect with a 250 ms budget (Get-NetTCPConnection took seconds and pushed
    # MCP startup past Cline's initialize timeout)
    $c = New-Object Net.Sockets.TcpClient
    try { return $c.ConnectAsync("127.0.0.1", $p).Wait(250) -and $c.Connected } catch { return $false } finally { $c.Dispose() }
}

function Get-FreshFromCDP {
    $js = Join-Path $dir "cdp-cookie.js"
    if (-not (Test-Path $js)) { return $null }
    foreach ($p in @(9221, 9220, 9222)) {
        if (-not (Port-Open $p)) { continue }
        try {
            $out = & node $js $p "canvas_session" "instructure.com" 2>$null | Out-String
            if ($LASTEXITCODE -eq 0 -and $out -match '"value":"([^"]+)"') {
                Log ("fresh cookie from port " + $p)
                return "canvas_session=" + $Matches[1]
            }
        } catch { }
    }
    return $null
}

function Get-LastKnown {
    try {
        $p = "$env:USERPROFILE\.cursor\mcp.json"
        $c = Get-Content $p -Raw | ConvertFrom-Json
        return [string]$c.mcpServers.canvas.env.CANVAS_COOKIE
    } catch { return $null }
}

$fresh = Get-FreshFromCDP
if ($fresh) {
    try {
        $p = "$env:USERPROFILE\.cursor\mcp.json"
        $c = Get-Content $p -Raw | ConvertFrom-Json
        $c.mcpServers.canvas.env.CANVAS_COOKIE = $fresh
        [IO.File]::WriteAllText($p, ($c | ConvertTo-Json -Depth 14), (New-Object System.Text.UTF8Encoding($false)))
    } catch { }
} else {
    $fresh = Get-LastKnown
    if ($fresh) { Log "CDP unavailable - using last-known cookie from config" }
    else { Log "ERROR: no cookie available"; exit 1 }
}

$base = ""
try { $base = [string]((Get-Content -LiteralPath (Join-Path $dir "pipeline.config.json") -Raw | ConvertFrom-Json).canvas_base_url) } catch { }
try {
    $c = Get-Content "$env:USERPROFILE\.cursor\mcp.json" -Raw | ConvertFrom-Json
    if ($c.mcpServers.canvas.env.CANVAS_BASE_URL) { $base = [string]$c.mcpServers.canvas.env.CANVAS_BASE_URL }
} catch { }

$env:CANVAS_COOKIE = $fresh
$env:CANVAS_BASE_URL = $base
Log "launching canvas-student-mcp..."
# launch node directly (skips the npm .ps1 shim)
$entry = Join-Path $env:APPDATA "npm\node_modules\canvas-student-mcp\dist\index.js"
if (Test-Path $entry) { & node $entry } else { & canvas-student-mcp }
exit $LASTEXITCODE