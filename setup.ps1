# setup.ps1 - guided one-time setup (double-click "Start Here.bat"). Safe to re-run: it never
# overwrites your existing configs or secrets, it only fills in what's missing.
#   .\setup.ps1              guided setup (asks a few questions)
#   .\setup.ps1 -Dashboard   also install the private Tailscale dashboard
#   .\setup.ps1 -CheckOnly   just report what's working (used by the menu)
[CmdletBinding()]
param([switch]$Dashboard, [switch]$SkipInstall, [switch]$CheckOnly)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root
$bad = 0
$interactive = -not $CheckOnly -and [Environment]::UserInteractive -and -not ([Environment]::GetCommandLineArgs() -match '-NonInteractive')
function Ok($m) { Write-Host "  [ok]   $m" -ForegroundColor Green }
function Warn($m) { Write-Host "  [todo] $m" -ForegroundColor Yellow }
function Bad($m) { Write-Host "  [fail] $m" -ForegroundColor Red; $script:bad++ }
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Ask($q, $default = "") { $a = Read-Host ("  " + $q + $(if ($default) { " [$default]" })); if ($a) { $a.Trim() } else { $default } }
# Record what THIS setup installed/created, so uninstall.ps1 removes only that - never
# tools or settings that were already on the machine.
$manifestPath = Join-Path $root ".install-manifest.json"
$manifest = if (Test-Path $manifestPath) { Get-Content $manifestPath -Raw | ConvertFrom-Json } else { [pscustomobject]@{ winget = @(); npm = @(); files = @() } }
function Note($kind, $value) {
    if ($CheckOnly) { return }
    if (@($manifest.$kind) -notcontains $value) { $manifest.$kind = @($manifest.$kind) + $value }
    [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
}
function Save-Json($path, $obj) { [IO.File]::WriteAllText($path, ($obj | ConvertTo-Json -Depth 12), (New-Object Text.UTF8Encoding($false))) }

Write-Host "`n== 1. Programs this needs ==" -ForegroundColor Cyan
foreach ($t in @(@("node", "Node.js", "OpenJS.NodeJS.LTS"), @("python", "Python", "Python.Python.3.13"))) {
    if (Have $t[0]) { Ok "$($t[1]) found" }
    elseif ($CheckOnly -or $SkipInstall) { Bad "$($t[1]) missing" }
    else {
        Write-Host "  installing $($t[1]) with winget..."
        winget install --id $t[2] -e --scope user --accept-source-agreements --accept-package-agreements --disable-interactivity | Out-Null
        $env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + [Environment]::GetEnvironmentVariable("Path", "Machine")
        if (Have $t[0]) { Note "winget" $t[2]; Ok "$($t[1]) installed" } else { Bad "$($t[1]) installed - close this window and run Start Here.bat again" ; exit 1 }
    }
}
# Python libraries for reading Word/PDF study guides and course files
$pyOk = $false; try { & python -c "import docx, pypdf" 2>$null; $pyOk = ($LASTEXITCODE -eq 0) } catch { }
if ($pyOk) { Ok "Python libraries (Word/PDF)" }
elseif ($CheckOnly -or $SkipInstall) { Bad "Python libraries missing (python -m pip install -r requirements.txt)" }
else {
    & python -m pip install --user --quiet -r (Join-Path $root "requirements.txt") 2>&1 | Select-Object -Last 1 | Write-Host
    & python -c "import docx, pypdf" 2>$null
    if ($LASTEXITCODE -eq 0) { Ok "Python libraries installed" } else { Bad "could not install the Python libraries (python -m pip install -r requirements.txt)" }
}
$pkgs = [ordered]@{ "omniroute" = "omniroute"; "cline" = "cline"; "canvas-student-mcp" = "canvas-student-mcp";
                   "playwright-mcp" = "@playwright/mcp"; "google-docs-mcp" = "@a-bonus/google-docs-mcp" }
foreach ($bin in $pkgs.Keys) {
    if (Have $bin) { Ok $bin }
    elseif ($CheckOnly -or $SkipInstall) { Bad "$bin missing (npm i -g $($pkgs[$bin]))" }
    else {
        Write-Host "  installing $($pkgs[$bin]) ..."
        & npm i -g $pkgs[$bin] 2>&1 | Select-Object -Last 1 | Write-Host
        if (Have $bin) { Note "npm" $pkgs[$bin]; Ok "$bin installed" } else { Bad "$bin failed to install" }
    }
}

Write-Host "`n== 2. Your school and courses ==" -ForegroundColor Cyan
$cfgPath = Join-Path $root "pipeline.config.json"
if (-not (Test-Path $cfgPath) -and -not $CheckOnly) { Copy-Item (Join-Path $root "pipeline.config.example.json") $cfgPath }
$cfg = if (Test-Path $cfgPath) { Get-Content $cfgPath -Raw | ConvertFrom-Json } else { $null }
if ($cfg -and $cfg.canvas_base_url -like "*yourschool*" -and $interactive) {
    Write-Host "  Open Canvas in your browser and look at the address bar."
    $u = Ask "Your Canvas address (like https://myschool.instructure.com)"
    if ($u) { if ($u -notmatch '^https?://') { $u = "https://$u" }; $cfg.canvas_base_url = ([Uri]$u).GetLeftPart([UriPartial]::Authority) }
    Write-Host "  Now your courses. Open a course in Canvas: the number after /courses/ in the address is its id."
    $courses = [ordered]@{}
    while ($true) {
        $n = Ask "Short name for a course (like history1), or press Enter when done"
        if (-not $n) { break }
        $id = Ask "Canvas course number for '$n'"
        if ($id -match '^\d+$') { $courses[($n -replace '[^A-Za-z0-9]', '').ToLower()] = [int]$id }
    }
    if ($courses.Count) { $cfg.courses = [pscustomobject]$courses }
    Save-Json $cfgPath $cfg
}
if ($cfg -and $cfg.canvas_base_url -notlike "*yourschool*") { Ok "Canvas: $($cfg.canvas_base_url) ($(@($cfg.courses.PSObject.Properties).Count) course(s))" }
else { Warn "school Canvas address not set - run Start Here.bat (or edit pipeline.config.json)" }
New-Item -ItemType Directory -Force -Path guides, sources, out, logs, study-guides | Out-Null

Write-Host "`n== 3. Your writing style ==" -ForegroundColor Cyan
$profilePath = Join-Path $root "style_profile.json"
if (-not (Test-Path $profilePath) -and $interactive) {
    Write-Host "  The tool learns how you write (length, tone, phrasing) from your own past work."
    Write-Host "  Only style numbers are kept - never your text."
    $env:PYTHONIOENCODING = "utf-8"
    $list = & python (Join-Path $root "style.py") auto --list 2>$null
    if ($LASTEXITCODE -eq 0 -and $list) {
        Write-Host "  Found study guides you already filled in:"; $list | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkGray }
        if ((Read-Host "  Learn your style from these? (Y/n)") -notmatch '^[nN]') { & python (Join-Path $root "style.py") auto | Select-Object -Last 2 | Write-Host }
    }
    if (-not (Test-Path $profilePath)) {
        Write-Host "  Copy 10+ of your own answers or paragraphs (any format), then press Enter. Or type S to skip."
        $a = Read-Host "  Ready"
        if ($a -notmatch '^[sS]') { [string](Get-Clipboard -Raw) | & python (Join-Path $root "style.py") build --stdin | Select-Object -Last 2 | Write-Host }
    }
}
if (Test-Path $profilePath) { $sp = Get-Content $profilePath -Raw | ConvertFrom-Json; Ok "style learned from $($sp.n) answers (about $($sp.words_median) words each)" }
else { Warn "no writing style yet - answers will be short and plain (menu option 7 to teach it)" }
if (Test-Path (Join-Path $root "samples.txt")) { Warn "samples.txt is no longer used - menu option 7 can learn from it and remove it" }

Write-Host "`n== 4. AI router (OmniRoute) ==" -ForegroundColor Cyan
function Omni-Up { try { $null = Invoke-WebRequest "http://127.0.0.1:20128/api/health" -UseBasicParsing -TimeoutSec 8; $true } catch { $false } }
if (-not (Omni-Up) -and -not $CheckOnly -and (Have omniroute)) {
    Write-Host "  starting OmniRoute..."
    Start-Process -WindowStyle Hidden cmd.exe "/c omniroute --no-open"
    for ($i = 0; $i -lt 20 -and -not (Omni-Up); $i++) { Start-Sleep 3 }
}
$clineCfg = Join-Path $env:USERPROFILE ".cline\data\settings\cline_mcp_settings.json"
$key = ""
if (Test-Path $clineCfg) { try { $key = [string](Get-Content $clineCfg -Raw | ConvertFrom-Json).mcpServers.omniroute.transport.env.OMNIROUTE_API_KEY } catch { } }
if (Omni-Up) {
    Ok "OmniRoute running"
    $combos = @()
    if ($key -and $key -notlike "sk-your*") {
        try { $combos = @((Invoke-RestMethod "http://127.0.0.1:20128/v1/combos" -Headers @{ Authorization = "Bearer $key" } -TimeoutSec 15).data.name) } catch { }
    }
    if (-not ($key -and $key -notlike "sk-your*") -and $interactive) {
        Write-Host ""
        Write-Host "  First-time OmniRoute setup. In the OmniRoute page that opens:" -ForegroundColor White
        Write-Host "   a) set an admin password and sign in"
        Write-Host "   b) Providers: add at least one AI provider (several have free tiers, e.g. Groq, NVIDIA, Gemini)"
        Write-Host "   c) API Keys: create a key and copy it"
        Start-Process "http://127.0.0.1:20128/"
        $sec = Read-Host "  Paste the OmniRoute API key here (hidden)" -AsSecureString
        $key = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    }
    foreach ($c in "zdr-writer", "zdr-auditor", "zdr-cline") {
        if ($combos -contains $c) { Ok "combo $c" }
        elseif ($interactive -and $key) {
            if (-not $script:comboModels) {
                Write-Host "  The tool uses three 'combos' (writer, checker, Cline). Each is a list of models to try in order."
                Write-Host "  See your models with:  omniroute models    (format provider/model)" -ForegroundColor DarkGray
                $script:comboModels = Ask "Models to use, best first, comma-separated (like groq/qwen/qwen3.8-27b)"
            }
            if ($script:comboModels) {
                $env:OMNIROUTE_API_KEY = $key
                & omniroute combo create $c --strategy priority --models $script:comboModels 2>&1 | Select-Object -Last 1 | Write-Host
            }
        } else { Warn "combo $c missing - create it in OmniRoute (Combos page)" }
    }
} else { Warn "OmniRoute isn't running - start it from the menu (option 5)" }

Write-Host "`n== 5. Cline connections (MCP servers) ==" -ForegroundColor Cyan
if (-not (Test-Path $clineCfg) -and -not $CheckOnly) {
    New-Item -ItemType Directory -Force -Path (Split-Path $clineCfg) | Out-Null
    $json = (Get-Content (Join-Path $root "mcp\cline_mcp_settings.example.json") -Raw).Replace("__REPO__", $root.Replace("\", "\\"))
    [IO.File]::WriteAllText($clineCfg, $json, (New-Object Text.UTF8Encoding($false)))
    Note "files" $clineCfg
    Ok "created $clineCfg"
}
if (Test-Path $clineCfg) {
    $cur = Get-Content $clineCfg -Raw | ConvertFrom-Json
    $changed = $false
    if ($key -and $key -notlike "sk-your*" -and $cur.mcpServers.omniroute.transport.env.OMNIROUTE_API_KEY -ne $key) {
        $cur.mcpServers.omniroute.transport.env.OMNIROUTE_API_KEY = $key; $changed = $true
    }
    if ($cfg -and $cfg.canvas_base_url -notlike "*yourschool*" -and $cur.mcpServers.canvas -and
        $cur.mcpServers.canvas.transport.env.CANVAS_BASE_URL -like "*yourschool*") {
        $cur.mcpServers.canvas.transport.env.CANVAS_BASE_URL = $cfg.canvas_base_url + "/"; $changed = $true
    }
    if ($changed) { Save-Json $clineCfg $cur; Ok "saved your settings into the Cline config" }
    foreach ($n in "omniroute", "canvas", "playwright", "gdrive") {
        $s = $cur.mcpServers.$n
        if (-not $s) { Warn "$n not configured (see mcp\cline_mcp_settings.example.json)"; continue }
        $cmd = [string]$s.transport.command
        $envv = ($s.transport.env | ConvertTo-Json -Compress)
        if ($cmd -match '^(echo|true|cat)$') { Bad "$n is MOCKED (command '$cmd') - it would return fake results" }
        elseif ($envv -match 'sk-your|token-from-the|your-oauth|yourschool') {
            $hint = @{ playwright = "install the 'Playwright MCP Bridge' Chrome extension and paste its token";
                       gdrive = "optional - only for exporting to Google Docs"; omniroute = "re-run setup and paste your OmniRoute key";
                       canvas = "set your Canvas address above, then menu option 6" }[$n]
            Warn "$n needs a value: $hint"
        } else { Ok "$n configured" }
    }
}
foreach ($shadow in ".cursor\mcp.json", ".cline", "settings\cline_mcp_settings.json") {
    if (Test-Path (Join-Path $root $shadow)) { Bad "project-local $shadow overrides your real config - delete it" }
}

Write-Host "`n== 6. Canvas login ==" -ForegroundColor Cyan
if ((Test-Path $clineCfg) -and $cfg -and $cfg.canvas_base_url -notlike "*yourschool*") {
    & python (Join-Path $root "refresh_cookie_pw.py") --check
    if ($LASTEXITCODE -ne 0) { Warn "sign in to Canvas in Chrome, then choose 'Fix Canvas login' in the menu" }
} else { Warn "set up your school first" }

if ($Dashboard -and -not $CheckOnly) {
    Write-Host "`n== 7. Private dashboard ==" -ForegroundColor Cyan
    if (-not (Have tailscale)) { Bad "Tailscale is required for the dashboard: winget install Tailscale.Tailscale (then sign in)" }
    else {
        if (-not (Have caddy) -and -not (Get-ChildItem (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages") -Recurse -Filter caddy.exe -ErrorAction SilentlyContinue | Select-Object -First 1)) {
            winget install --id CaddyServer.Caddy -e --scope user --accept-source-agreements --accept-package-agreements --disable-interactivity | Out-Null
            if ($LASTEXITCODE -eq 0) { Note "winget" "CaddyServer.Caddy" }
        }
        & (Join-Path $root "dashboard\install.ps1")
        Write-Host "  To open it from your phone or other devices: run dashboard\firewall.ps1 once as Administrator." -ForegroundColor DarkGray
    }
}

Write-Host ""
if ($bad) { Write-Host "$bad thing(s) above need fixing." -ForegroundColor Red; if (-not $CheckOnly) { exit 1 } }
elseif (-not $CheckOnly) { Write-Host "Setup done. Double-click 'Study Helper.bat' to make study guides." -ForegroundColor Green }
