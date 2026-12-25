# One-time setup for the dashboard. Safe to re-run.
#   - creates dashboard\.proxy-secret (random, readable only by you)
#   - writes dashboard\config.json (allowed tailnet login = this node's owner)
#   - adds a Startup-folder shortcut so the dashboard starts at logon (no admin needed)
#   - starts it
# Optional, elevated:  .\dashboard\firewall.ps1   (lets other tailnet devices reach :8443)
[CmdletBinding()]
param([switch]$NoAutostart)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot

$secretPath = Join-Path $here ".proxy-secret"
if (-not (Test-Path $secretPath)) {
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $secret = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
    [IO.File]::WriteAllText($secretPath, $secret)
    & icacls.exe $secretPath /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    Write-Host "created .proxy-secret (ACL: $env:USERNAME only)"
}

$cfgPath = Join-Path $here "config.json"
if (-not (Test-Path $cfgPath)) {
    $ts = & tailscale status --json | ConvertFrom-Json
    $owner = $ts.User."$($ts.Self.UserID)".LoginName
    $cfg = [ordered]@{ bind = "127.0.0.1"; port = 8787; allowed_logins = @($owner); max_upload_bytes = 2000000 }
    [IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
    Write-Host "wrote config.json (allowed: $owner)"
}

if (-not $NoAutostart) {
    $startup = [Environment]::GetFolderPath("Startup")
    $lnk = Join-Path $startup "Canvas Study Helper.lnk"
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($lnk)
    $s.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $s.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$(Join-Path $here 'start.ps1')`""
    $s.WorkingDirectory = $here
    $s.WindowStyle = 7
    $s.Save()
    Write-Host "autostart: $lnk"
}

if (-not $NoAutostart) {
    # watchdog every 5 minutes, as you, only while you are logged on (no admin needed)
    $vbs = Join-Path $here "watchdog.vbs"
    & schtasks.exe /Create /F /SC MINUTE /MO 5 /TN "Canvas Study Helper Watchdog" /TR "wscript.exe `"$vbs`"" | Out-Null
    if ($LASTEXITCODE -eq 0) {
        # schtasks creates tasks that never start on battery: a laptop would skip the watcher unplugged
        try {
            $st = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
            Set-ScheduledTask -TaskName "Canvas Study Helper Watchdog" -Settings $st -ErrorAction Stop | Out-Null
        } catch { Write-Host "watchdog: could not allow it on battery ($($_.Exception.Message))" }
        Write-Host "watchdog: Task Scheduler 'Canvas Study Helper Watchdog' every 5 min (also on battery)"
    }
    else { Write-Host "watchdog task could not be created (autostart shortcut still works)" }
}

& (Join-Path $here "start.ps1") -Restart
