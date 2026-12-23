# Starts the dashboard (127.0.0.1:8787) and Caddy (Tailscale IPs :8443). Idempotent.
#   .\dashboard\start.ps1            start whatever is not running
#   .\dashboard\start.ps1 -Restart   stop both, then start
[CmdletBinding()]
param([switch]$Restart)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$root = Split-Path -Parent $here
$runDir = Join-Path $here "run"
$logDir = Join-Path $root "logs\dashboard"
New-Item -ItemType Directory -Force -Path $runDir, $logDir | Out-Null

if ($Restart) { & (Join-Path $here "stop.ps1") }

function Get-Live($name) {
    $pidFile = Join-Path $runDir "$name.pid"
    if (-not (Test-Path $pidFile)) { return $null }
    $p = Get-Process -Id ([int](Get-Content $pidFile)) -ErrorAction SilentlyContinue
    if ($p) { return $p }
    Remove-Item $pidFile -Force
    return $null
}

$secretPath = Join-Path $here ".proxy-secret"
if (-not (Test-Path $secretPath)) { throw "Run dashboard\install.ps1 first (no .proxy-secret)." }
$env:STUDY_DASH_SECRET = (Get-Content $secretPath -Raw).Trim()

# --- wait for Tailscale (at logon it can take a while) ---
$ts = $null
for ($i = 0; $i -lt 30; $i++) {
    try { $ts = & tailscale status --json 2>$null | ConvertFrom-Json } catch { $ts = $null }
    if ($ts -and $ts.BackendState -eq "Running" -and $ts.Self.TailscaleIPs) { break }
    Start-Sleep -Seconds 4
}
if (-not ($ts -and $ts.BackendState -eq "Running")) { throw "Tailscale is not running - cannot bind the dashboard to the tailnet." }
$env:TS_HOST = $ts.Self.DNSName.TrimEnd(".")
$env:TS_IP4 = @($ts.Self.TailscaleIPs | Where-Object { $_ -notmatch ":" })[0]
$env:TS_IP6 = @($ts.Self.TailscaleIPs | Where-Object { $_ -match ":" })[0]
if (-not $env:TS_IP6) { $env:TS_IP6 = $env:TS_IP4 }

# --- OmniRoute (the writer/auditor/Cline router) ---
$omniUp = $false
try { $null = Invoke-WebRequest "http://127.0.0.1:20128/api/health" -UseBasicParsing -TimeoutSec 8; $omniUp = $true } catch { }
if (-not $omniUp) {
    $omniJs = Join-Path $env:APPDATA "npm\node_modules\omniroute\bin\omniroute.mjs"
    if (Test-Path $omniJs) {
        $node = (Get-Command node.exe -ErrorAction SilentlyContinue).Source
        $p = Start-Process -FilePath $node -ArgumentList @("`"$omniJs`"", "--no-open") -WorkingDirectory $root -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $logDir "omniroute.out.log") -RedirectStandardError (Join-Path $logDir "omniroute.err.log")
        Write-Host "OmniRoute started (pid $($p.Id))"
    } else { Write-Host "OmniRoute not installed (npm i -g omniroute)" }
} else { Write-Host "OmniRoute already running" }

# --- dashboard server ---
if (-not (Get-Live "server")) {
    $py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
    if (-not $py) { $py = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\pythonw.exe" }
    $p = Start-Process -FilePath $py -ArgumentList @("-u", "`"$(Join-Path $here 'server.py')`"") `
        -WorkingDirectory $root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir "server.out.log") -RedirectStandardError (Join-Path $logDir "server.log")
    Set-Content -Path (Join-Path $runDir "server.pid") -Value $p.Id
    Write-Host "dashboard server started (pid $($p.Id))"
} else { Write-Host "dashboard server already running" }

# --- caddy ---
if (-not (Get-Live "caddy")) {
    $caddy = (Get-Command caddy.exe -ErrorAction SilentlyContinue).Source
    if (-not $caddy) {
        $caddy = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages") -Recurse -Filter caddy.exe -ErrorAction SilentlyContinue |
            Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $caddy) { throw "caddy.exe not found - winget install CaddyServer.Caddy" }
    $p = Start-Process -FilePath $caddy -ArgumentList @("run", "--config", "Caddyfile", "--adapter", "caddyfile") `
        -WorkingDirectory $here -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir "caddy.out.log") -RedirectStandardError (Join-Path $logDir "caddy.err.log")
    Set-Content -Path (Join-Path $runDir "caddy.pid") -Value $p.Id
    Write-Host "caddy started (pid $($p.Id))"
} else { Write-Host "caddy already running" }

Write-Host ""
Write-Host "Dashboard: https://$($env:TS_HOST):8443  (tailnet devices only)"
Write-Host "OmniRoute UI: https://$($env:TS_HOST):8444  (tailnet devices only, then OmniRoute login)"
