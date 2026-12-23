# uninstall.ps1 - remove Canvas Study Helper. Deletes NOTHING unless you pick a mode.
#
#   .\uninstall.ps1 -Programs     Remove what setup installed (background tasks, autostart,
#                                 dashboard service, and tools setup itself installed).
#                                 KEEPS this folder and your data: guides, course material,
#                                 finished study guides, style samples, settings.
#   .\uninstall.ps1 -Everything   -Programs, plus the data those tools stored, plus THIS WHOLE
#                                 FOLDER including your guides and results. Asks you to type DELETE.
#   add -WhatIf                   show what would happen, change nothing
#   add -Force                    skip the DELETE confirmation (for scripts)
#
# Tools that were already on the computer before setup (Node, Python, Chrome, Tailscale, or npm
# tools you had) are never removed - setup records what it installed in .install-manifest.json.
[CmdletBinding()]
param([switch]$Programs, [switch]$Everything, [switch]$WhatIf, [switch]$Force)
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
$rootNorm = [IO.Path]::GetFullPath($root).TrimEnd("\")

function Say($m, $c = "Gray") { Write-Host $m -ForegroundColor $c }
function Act($desc, [scriptblock]$do) {
    if ($WhatIf) { Say "  would: $desc" Yellow; return }
    try { & $do; Say "  done:  $desc" Green } catch { Say "  skip:  $desc ($($_.Exception.Message))" DarkGray }
}

# ---- choose a mode (never default to deleting) ----
if (-not $Programs -and -not $Everything) {
    if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) {
        Say "No mode chosen - nothing was changed. Use -Programs or -Everything (see the top of this file)." Yellow
        exit 0
    }
    Say "`nUninstall Canvas Study Helper" Cyan
    Say "  1) Remove the programs only - keep this folder and all my study guides and data"
    Say "  2) Remove EVERYTHING, including this folder and all my study guides"
    Say "  Q) Cancel"
    switch ((Read-Host "`n  Choose").Trim().ToUpper()) {
        "1" { $Programs = $true }
        "2" { $Everything = $true }
        default { Say "Cancelled - nothing was changed." Green; exit 0 }
    }
}
if ($Everything) { $Programs = $true }

# sanity: only ever operate on a real Canvas Study Helper folder
foreach ($f in "setup.ps1", "study.ps1", "run-all.ps1") {
    if (-not (Test-Path (Join-Path $root $f))) { Say "This doesn't look like the Canvas Study Helper folder - stopping." Red; exit 1 }
}
$bad = @([Environment]::GetFolderPath("UserProfile"), [Environment]::GetFolderPath("Desktop"),
         [Environment]::GetFolderPath("MyDocuments"), $env:SystemRoot, $env:SystemDrive + "\") | ForEach-Object { ([string]$_).TrimEnd("\") }
if ($bad -contains $rootNorm) { Say "Refusing to delete $rootNorm." Red; exit 1 }

if ($Everything -and -not $Force -and -not $WhatIf) {
    Say "`nThis deletes $rootNorm" Red
    Say "including your guides, course material, finished study guides and style samples." Red
    if ((Read-Host "Type DELETE to continue") -cne "DELETE") { Say "Cancelled - nothing was changed." Green; exit 0 }
}

$manifestPath = Join-Path $root ".install-manifest.json"
$manifest = if (Test-Path $manifestPath) { Get-Content $manifestPath -Raw | ConvertFrom-Json } else { [pscustomobject]@{ winget = @(); npm = @(); files = @() } }

Say "`n== Background services ==" Cyan
Act "stop dashboard + Caddy" { & (Join-Path $root "dashboard\stop.ps1") | Out-Null }

# Only remove the autostart shortcut / watchdog task if they point at THIS folder.
$startup = [Environment]::GetFolderPath("Startup")
$sh = New-Object -ComObject WScript.Shell
Get-ChildItem $startup -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object {
    $lnk = $sh.CreateShortcut($_.FullName)
    if (("$($lnk.Arguments) $($lnk.TargetPath)") -like "*$rootNorm*") { $path = $_.FullName; Act "remove autostart $($_.Name)" { Remove-Item -LiteralPath $path -Force } }
}
$tasks = @(Get-ScheduledTask -TaskPath "\" -ErrorAction SilentlyContinue | Where-Object {
    @($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join " " -like "*$rootNorm*" })
foreach ($t in $tasks) { $tn = $t.TaskName; Act "remove scheduled task $tn" { Unregister-ScheduledTask -TaskName $tn -Confirm:$false -ErrorAction Stop } }

$fw = Get-NetFirewallRule -DisplayName "Canvas Study Helper (Caddy, tailnet only)" -ErrorAction SilentlyContinue
if ($fw) {
    Act "remove firewall rule" { $fw | Remove-NetFirewallRule -ErrorAction Stop }
    if (-not $WhatIf -and (Get-NetFirewallRule -DisplayName "Canvas Study Helper (Caddy, tailnet only)" -ErrorAction SilentlyContinue)) {
        Say "  (the firewall rule needs Administrator - run this again as Administrator to remove it)" Yellow
    }
}
foreach ($p in "dashboard\run", "dashboard\.proxy-secret", "dashboard\config.json") {
    $full = Join-Path $root $p
    if (Test-Path $full) { Act "remove dashboard state $p" { Remove-Item -LiteralPath $full -Recurse -Force } }
}

Say "`n== Tools setup installed ==" Cyan
$npm = @($manifest.npm | Where-Object { $_ })
$wg = @($manifest.winget | Where-Object { $_ })
if (-not $npm.Count -and -not $wg.Count) { Say "  none recorded - tools that were already installed are left alone" DarkGray }
foreach ($pkg in $npm) { $p = $pkg; Act "npm uninstall -g $p" { & npm uninstall -g $p 2>&1 | Out-Null } }
foreach ($id in ($wg | Where-Object { $_ -ne "OpenJS.NodeJS.LTS" })) { $w = $id; Act "winget uninstall $w" { & winget uninstall --id $w -e --disable-interactivity 2>&1 | Out-Null } }
if ($wg -contains "OpenJS.NodeJS.LTS") { $w = "OpenJS.NodeJS.LTS"; Act "winget uninstall $w (last - npm needed it)" { & winget uninstall --id $w -e --disable-interactivity 2>&1 | Out-Null } }
foreach ($f in @($manifest.files | Where-Object { $_ })) {
    $ff = $f
    if (Test-Path $ff) { Act "remove config setup created: $ff (contains keys + Canvas login)" { Remove-Item -LiteralPath $ff -Force } }
}

if ($Everything) {
    Say "`n== Stored data ==" Cyan
    # app data only for tools THIS setup installed (it holds your AI provider keys / Cline history)
    if ($npm -contains "omniroute") { $d = Join-Path $env:APPDATA "omniroute"; if (Test-Path $d) { Act "remove OmniRoute data $d" { Remove-Item -LiteralPath $d -Recurse -Force } } }
    if ($npm -contains "cline") { $d = Join-Path $env:USERPROFILE ".cline"; if (Test-Path $d) { Act "remove Cline data $d" { Remove-Item -LiteralPath $d -Recurse -Force } } }
    if ($npm -contains "@a-bonus/google-docs-mcp") { $d = Join-Path $env:USERPROFILE ".config\google-docs-mcp"; if (Test-Path $d) { Act "remove Google Docs sign-in $d" { Remove-Item -LiteralPath $d -Recurse -Force } } }
    if (-not ($npm -contains "cline")) {
        # Cline was already yours: just take our Canvas login out of its config
        $cfg = Join-Path $env:USERPROFILE ".cline\data\settings\cline_mcp_settings.json"
        if (Test-Path $cfg) {
            Act "clear the saved Canvas login from your Cline config" {
                $j = Get-Content $cfg -Raw | ConvertFrom-Json
                # only our entry: the canvas server that launches THIS folder's run-canvas-mcp.ps1
                $ours = $j.mcpServers.canvas -and ((@($j.mcpServers.canvas.transport.args) -join " ") -like "*$rootNorm*")
                if (-not $ours) { throw "canvas entry belongs to another install - left alone" }
                if ($j.mcpServers.canvas) { $j.mcpServers.canvas.transport.env.CANVAS_COOKIE = ""; [IO.File]::WriteAllText($cfg, ($j | ConvertTo-Json -Depth 12), (New-Object Text.UTF8Encoding($false))) }
            }
        }
    }

    Say "`n== This folder ==" Cyan
    if ($WhatIf) { Say "  would: delete $rootNorm and everything in it" Yellow }
    else {
        # can't delete the folder we're running from - hand off to a detached cmd that waits for us to exit
        Set-Location $env:TEMP
        $cmd = "/c ping -n 4 127.0.0.1 >nul & rmdir /s /q `"$rootNorm`""
        Start-Process cmd.exe -ArgumentList $cmd -WindowStyle Hidden
        Say "  deleting $rootNorm in a few seconds" Green
    }
}

Say ""
if ($WhatIf) { Say "Nothing was changed (-WhatIf)." Cyan }
elseif ($Everything) { Say "Canvas Study Helper is removed." Green }
else { Say "Programs removed. Your folder and study guides are still in $rootNorm" Green }
