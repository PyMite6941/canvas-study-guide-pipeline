# study.ps1 - simple menu for everyday use. Double-click "Study Helper.bat" to open it.
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
Set-Location $root
$Host.UI.RawUI.WindowTitle = "Canvas Study Helper"

function Say($m, $c = "Gray") { Write-Host $m -ForegroundColor $c }
function Pause-Key { Write-Host ""; Read-Host "Press Enter to go back to the menu" | Out-Null }
function Get-Config { try { Get-Content (Join-Path $root "pipeline.config.json") -Raw | ConvertFrom-Json } catch { $null } }
# Text comes from the clipboard (copy it anywhere, press Enter here) - no editor windows.
function Read-Paste($what) {
    while ($true) {
        Write-Host ""
        Say "  Copy the $what (select it, Ctrl+C), then press Enter here." Cyan
        Say "  (Or type S to skip.)" DarkGray
        $a = Read-Host "  Ready"
        if ($a -match '^[sS]') { return $null }
        $t = [string](Get-Clipboard -Raw)
        if (-not $t.Trim()) { Say "  The clipboard is empty - copy the text first." Yellow; continue }
        $lines = @($t -split "`r?`n")
        Say ("  Got {0} lines, {1} characters. It starts with:" -f $lines.Count, $t.Length)
        $lines | Where-Object { $_.Trim() } | Select-Object -First 3 | ForEach-Object { Say ("    " + $_.Substring(0, [Math]::Min(90, $_.Length))) DarkGray }
        $ok = Read-Host "  Use this? (Y/n)"
        if ($ok -notmatch '^[nN]') { return $t }
    }
}

function Get-Guides { @(Get-ChildItem (Join-Path $root "guides") -Filter *.md -File -ErrorAction SilentlyContinue | Sort-Object Name) }

function Show-Status {
    $omni = $false
    try { $null = Invoke-WebRequest "http://127.0.0.1:20128/api/health" -UseBasicParsing -TimeoutSec 5; $omni = $true } catch { }
    if ($omni) { Say "  AI router (OmniRoute) .... running" Green } else { Say "  AI router (OmniRoute) .... NOT running  (option 5 fixes this)" Yellow }
    $cfg = Get-Config
    if ($cfg -and $cfg.canvas_base_url -notlike "*yourschool*") { Say "  School Canvas ............ $($cfg.canvas_base_url)" Green }
    else { Say "  School Canvas ............ not set up yet (run Start Here.bat)" Yellow }
    $n = @(Get-Guides).Count
    Say "  Study guides ............. $n"
}

function Pick-Guide($prompt = "Which guide?") {
    $g = Get-Guides
    if (-not $g.Count) { Say "  No guides yet - choose option 1 first." Yellow; return $null }
    for ($i = 0; $i -lt $g.Count; $i++) {
        $stem = $g[$i].BaseName
        $st = Join-Path $root "out\$stem-status.json"
        $info = ""
        if (Test-Path $st) { try { $j = Get-Content $st -Raw | ConvertFrom-Json; $info = "  [$($j.verdict)$(if ($j.grade) { ', grade ' + $j.grade })]" } catch { } }
        $src = if (Test-Path (Join-Path $root "sources\$stem.md")) { "" } else { "  (no course material yet)" }
        Say ("  {0,2}) {1}{2}{3}" -f ($i + 1), $stem, $info, $src)
    }
    $a = Read-Host "  $prompt (number)"
    if ($a -match '^\d+$' -and [int]$a -ge 1 -and [int]$a -le $g.Count) { return $g[[int]$a - 1].BaseName }
    return $null
}

function New-Guide {
    Say "`nNEW STUDY GUIDE" Cyan
    $cfg = Get-Config
    $courses = @()
    if ($cfg -and $cfg.courses) { $courses = @($cfg.courses.PSObject.Properties.Name) }
    $course = ""
    if ($courses.Count) {
        for ($i = 0; $i -lt $courses.Count; $i++) { Say ("  {0}) {1}" -f ($i + 1), $courses[$i]) }
        $a = Read-Host "  Which course? (number, or type a new short name)"
        $course = if ($a -match '^\d+$' -and [int]$a -le $courses.Count -and [int]$a -ge 1) { $courses[[int]$a - 1] } else { $a }
    } else { $course = Read-Host "  Short course name (letters/numbers, e.g. history1)" }
    $course = ($course -replace '[^A-Za-z0-9]', '').ToLower()
    $mod = Read-Host "  Module number (e.g. 9)"
    $mod = $mod -replace '[^0-9]', ''
    if (-not $course -or -not $mod) { Say "  Need a course name and a module number." Yellow; return }
    $stem = "$course-m$mod"
    $gp = Join-Path $root "guides\$stem.md"
    Say "`n  Step 1: the study guide QUESTIONS (from the Canvas page or the Word file)." Cyan
    $qt = Read-Paste "study guide questions"
    if ($qt) {
        # keep headings and question lines; each question needs to end with "?"
        $keep = @($qt -split "`r?`n" | ForEach-Object { $_.TrimEnd() } | Where-Object { $_.Trim() })
        $body = "# Study Guide - $course Module $mod`n`n" + ($keep -join "`n`n") + "`n"
        [IO.File]::WriteAllText($gp, $body)
    } elseif (-not (Test-Path $gp)) { Say "  No questions - nothing created." Yellow; return }
    $q = @(Get-Content $gp | Where-Object { $_.Trim().EndsWith("?") }).Count
    Say "  Saved $q question(s) in guides\$stem.md" Green
    if ($q -eq 0) { Say "  No lines ending in '?' were found - each question must end with a question mark." Yellow; return }

    $sp = Join-Path $root "sources\$stem.md"
    Say "`n  Now the COURSE MATERIAL the answers should come from:" Cyan
    Say "    1) I'll copy it from the Canvas module pages"
    Say "    2) Pull it from Canvas automatically (needs Chrome signed in to Canvas)"
    $c = Read-Host "  Choose 1 or 2"
    if ($c -eq "2") {
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "run-pipeline.ps1") -Guide "$stem.md" -SkipDownload -SkipWrite -SkipDoc
    } else {
        Say "  Open each page of the module in Canvas, select all its text (Ctrl+A) and copy it." DarkGray
        $all = @()
        while ($true) {
            $t = Read-Paste "text of one module page"
            if ($t) { $all += $t; Say "  Added page $($all.Count)." Green }
            $more = Read-Host "  Add another page? (y/N)"
            if ($more -notmatch '^[yY]') { break }
        }
        if ($all.Count) { [IO.File]::WriteAllText($sp, ($all -join "`n`n---`n`n")) }
    }
    if ((Test-Path $sp) -and (Get-Item $sp).Length -gt 500) { Say "  Course material saved ($((Get-Item $sp).Length) bytes)." Green }
    else { Say "  The course material looks empty - add it before making the guide." Yellow; return }
    $go = Read-Host "`n  Make the study guide now? (Y/n)"
    if ($go -notmatch '^[nN]') { Make-Guide $stem }
}

function Make-Guide($stem) {
    if (-not $stem) { $stem = Pick-Guide "Make which guide?" }
    if (-not $stem) { return }
    Say "`nWorking on $stem - this usually takes 2-5 minutes..." Cyan
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "run-all.ps1") -Guide $stem 2>&1 |
        Where-Object { $_ -match "leak guard|writer draft|verdict|grade:|ERROR|truncat|NOT RUNNING|No OmniRoute" } |
        ForEach-Object { Say ("  " + ($_ -replace '^\[[^\]]+\]\s*', '')) }
    Show-Result $stem
}

function Show-Result($stem) {
    if (-not $stem) { $stem = Pick-Guide "Open which guide?" }
    if (-not $stem) { return }
    $d = Join-Path $root "out\$stem-draft.md"
    if (-not (Test-Path $d)) { Say "  No result yet for $stem." Yellow; return }
    $g = Join-Path $root "out\$stem-grade.json"
    if (Test-Path $g) {
        $j = Get-Content $g -Raw | ConvertFrom-Json
        Say "`n  Grade: $($j.score)/100   (questions $($j.parts.structure)/35, accuracy check $($j.parts.audit)/25, style $($j.parts.voice)/25, clean wording $($j.parts.clean)/15)" Green
        if ($j.not_covered) { Say "  $($j.not_covered) question(s) are not covered by the course material - look those up yourself." Yellow }
        foreach ($i in @($j.issues | Select-Object -First 5)) { Say "   - $i" DarkGray }
    }
    $text = Get-Content $d -Raw
    Set-Clipboard -Value $text
    Say "`n  The study guide is copied to your clipboard - paste it into Google Docs or Word (Ctrl+V)." Green
    Say "  Saved at: $d" DarkGray
    $v = Read-Host "  Show it here too? (y/N)"
    if ($v -match '^[yY]') { Write-Host ""; $text -split "`r?`n" | Out-Host -Paging }
}

function Check-All {
    Say "`nCHECKING EVERYTHING" Cyan
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "setup.ps1") -SkipInstall -CheckOnly
    Say "`n  Canvas login:" Cyan
    & python (Join-Path $root "refresh_cookie_pw.py") --check
}

function Start-Services {
    $dash = Join-Path $root "dashboard\start.ps1"
    if (Test-Path (Join-Path $root "dashboard\.proxy-secret")) { & powershell -NoProfile -ExecutionPolicy Bypass -File $dash }
    else {
        try { $null = Invoke-WebRequest "http://127.0.0.1:20128/api/health" -UseBasicParsing -TimeoutSec 5; Say "  OmniRoute already running." Green }
        catch { Start-Process -WindowStyle Hidden cmd.exe "/c omniroute --no-open"; Say "  Starting OmniRoute in the background (give it ~30 seconds)..." Green }
    }
}

while ($true) {
    Clear-Host
    Say "==============================================" Cyan
    Say "  Canvas Study Helper" Cyan
    Say "==============================================" Cyan
    Show-Status
    Say ""
    Say "  1) New study guide (add questions + course material)"
    Say "  2) Make / remake a study guide"
    Say "  3) Open a finished study guide"
    Say "  4) Check that everything works"
    Say "  5) Start the background services"
    Say "  6) Fix Canvas login (after signing in to Canvas in Chrome)"
    Say "  7) Teach it my writing style"
    Say "  8) Open the dashboard in the browser"
    Say "  U) Uninstall"
    Say "  Q) Quit"
    $c = (Read-Host "`n  Choose").Trim().ToUpper()
    switch ($c) {
        "1" { New-Guide; Pause-Key }
        "2" { Make-Guide $null; Pause-Key }
        "3" { Show-Result $null; Pause-Key }
        "4" { Check-All; Pause-Key }
        "5" { Start-Services; Pause-Key }
        "6" { & python (Join-Path $root "refresh_cookie_pw.py") --force; Pause-Key }
        "7" {
            $env:PYTHONIOENCODING = "utf-8"
            $sty = Join-Path $root "style.py"
            Say "  The tool learns how you write from your own past work. Only style numbers are kept, never your text." Cyan
            Say "    1) Use the study guides I already filled in (in Downloads)"
            Say "    2) Paste some of my writing"
            if (Test-Path (Join-Path $root "samples.txt")) { Say "    3) Use my old samples.txt, then move it to the Recycle Bin" }
            switch (Read-Host "  Choose") {
                "1" { $l = & python $sty auto --list; $l | ForEach-Object { Say $_ DarkGray }; if ($LASTEXITCODE -eq 0) { & python $sty auto | Select-Object -Last 2 | ForEach-Object { Say $_ Green } } }
                "2" { $t = Read-Paste "your writing (10+ answers or paragraphs)"; if ($t) { $t | & python $sty build --stdin | Select-Object -Last 2 | ForEach-Object { Say $_ Green } } }
                "3" { & python $sty build (Join-Path $root "samples.txt") --discard | ForEach-Object { Say $_ } }
            }
            Pause-Key
        }
        "8" {
            $ts = $null; try { $ts = tailscale status --json | ConvertFrom-Json } catch { }
            if ($ts -and (Test-Path (Join-Path $root "dashboard\.proxy-secret"))) { Start-Process "https://$($ts.Self.DNSName.TrimEnd('.')):8443/" }
            else { Say "  The dashboard isn't installed. Run: .\setup.ps1 -Dashboard" Yellow; Pause-Key }
        }
        "U" { & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "uninstall.ps1"); Pause-Key; if (-not (Test-Path (Join-Path $root "study.ps1"))) { return } }
        "Q" { return }
    }
}
