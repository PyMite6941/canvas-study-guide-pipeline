# Runs every 5 minutes from Task Scheduler (see install.ps1). Keeps the tool alive:
#  - start.ps1 is idempotent: restarts OmniRoute / dashboard / Caddy only if they died
#  - about once an hour: verify the Canvas cookie, refresh it from Chrome if expired
$here = $PSScriptRoot
$root = Split-Path -Parent $here
$log = Join-Path $root "logs\dashboard\watchdog.log"
function Log($m) { Add-Content -Path $log -Value "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $m" }
if ((Test-Path $log) -and (Get-Item $log).Length -gt 1MB) { Move-Item $log "$log.1" -Force }

$out = & (Join-Path $here "start.ps1") 2>&1 | Out-String
if ($out -match "started") { Log ("restarted: " + (($out -split "`n" | Where-Object { $_ -match "started" }) -join "; ").Trim()) }

$stamp = Join-Path $here "run\cookie-check.stamp"
$due = -not (Test-Path $stamp) -or ((Get-Date) - (Get-Item $stamp).LastWriteTime).TotalMinutes -ge 55
if ($due) {
    New-Item -ItemType File -Force -Path $stamp | Out-Null
    $chk = & python (Join-Path $root "refresh_cookie_pw.py") --check 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        $r = & python (Join-Path $root "refresh_cookie_pw.py") 2>&1 | Out-String
        Log ("cookie expired -> refresh: " + $r.Trim())
    }
}

# Downloads watcher: if "watch_downloads" is on, a study guide downloaded from Canvas is picked up,
# its module material pulled, filled in, and the Word copy saved to Downloads\Completed Study Guides.
try {
    $cfg = Get-Content (Join-Path $root "pipeline.config.json") -Raw | ConvertFrom-Json
    if ($cfg.watch_downloads) {
        $env:PYTHONIOENCODING = "utf-8"
        $peek = & python (Join-Path $root "ingest.py") --dry-run --json 2>$null | Select-Object -Last 1 | ConvertFrom-Json
        $lock = Join-Path $root "out\.pipeline.lock"
        if ($peek -and (@($peek.new).Count + @($peek.existing).Count) -gt 0 -and -not (Test-Path $lock)) {
            Log ("Downloads: " + ((@($peek.new) + @($peek.existing) | ForEach-Object { $_.file }) -join ", ") + " -> pipeline")
            Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                (Join-Path $root "run-pipeline.ps1"), "-Inbox") -RedirectStandardOutput (Join-Path $root "logs\dashboard\inbox-last.log")
        }
    }
} catch { Log "Downloads watcher: $($_.Exception.Message)" }
