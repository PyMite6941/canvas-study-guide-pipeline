<#
.SYNOPSIS
  Canvas Study Helper orchestrator: Downloads -> Canvas material -> study guide -> filled Word copy.
.DESCRIPTION
  Stages (each can be skipped):
    1. Inbox    (-Inbox)  pick up study guides you downloaded from Canvas (ingest.py)
    2. Login              make sure the saved Canvas sign-in works (refresh_cookie_pw.py; skips if valid)
    3. Source             read the module's pages/files straight from Canvas (canvas_scrape.py)
                          -SourceVia cline uses Cline + browser instead (slower, for odd courses)
    4. Write              writer -> accuracy checker -> grade (run-all.ps1, via OmniRoute)
    5. Deliver            answers written into a copy of the original .docx (fill_docx.py)
                          -> Downloads\Completed Study Guides (or "output_dir" in the config)
    6. Google Doc         only with -GoogleDoc (Cline + gdrive MCP)

  Works for any Canvas course: guides are named <course>-m<N>, where <course> is a short name in
  pipeline.config.json "courses" and N is the module number.
.EXAMPLE
  .\run-pipeline.ps1 -Inbox                     # process everything new in Downloads
.EXAMPLE
  .\run-pipeline.ps1 -Guide history1-m3         # one guide (pulls the source if missing)
.EXAMPLE
  .\run-pipeline.ps1 -Guide history1-m3 -RefreshSource
.EXAMPLE
  .\run-pipeline.ps1 -All -Parallel -SkipSource
#>
[CmdletBinding()]
param(
    [string]$Guide,
    [switch]$All,
    [switch]$Inbox,
    [switch]$Parallel,
    [switch]$SkipCookie,
    [switch]$SkipSource,
    [switch]$RefreshSource,
    [switch]$SkipWrite,
    [switch]$NoFill,
    [switch]$GoogleDoc,
    [ValidateSet("api", "cline")][string]$SourceVia = "api",
    [switch]$Redo,
    [string]$Course = "",
    [string]$Module = "",
    [string]$Dir = "",
    # kept so older commands still work
    [switch]$SkipDownload, [switch]$SkipDoc
)

$ErrorActionPreference = "Continue"
if (-not $Dir) { $Dir = $PSScriptRoot }
$Dir = [IO.Path]::GetFullPath($Dir)
Set-Location -LiteralPath $Dir
$env:PYTHONIOENCODING = "utf-8"
function Stage($t) { Write-Host ""; Write-Host "=== $t ===" -ForegroundColor Magenta }
function Info($t, $c = "DarkGray") { Write-Host "  $t" -ForegroundColor $c }

# ---- one run at a time (the Downloads watcher may start this too) ----
$lock = Join-Path $Dir "out\.pipeline.lock"
New-Item -ItemType Directory -Force -Path (Join-Path $Dir "out") | Out-Null
if (Test-Path $lock) {
    $old = [int](Get-Content $lock -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) { Write-Host "Another pipeline run is in progress (pid $old)." -ForegroundColor Yellow; return }
}
Set-Content -Path $lock -Value $PID
# keep the PC from going to sleep while this run works (released when this process ends)
try {
    Add-Type -Namespace Win32 -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);' -ErrorAction Stop
    [void][Win32.Power]::SetThreadExecutionState([uint32]"0x80000001")  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
} catch {}
try {

$cfgPath = Join-Path $Dir "pipeline.config.json"
$cfg = if (Test-Path -LiteralPath $cfgPath) { Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json } else { $null }
if (-not $cfg -or -not $cfg.canvas_base_url -or $cfg.canvas_base_url -like "*yourschool*") { throw "Set canvas_base_url in pipeline.config.json (run Start Here.bat)" }
$canvasHost = ([Uri]([string]$cfg.canvas_base_url)).Host
$docPrefix = if ($cfg.doc_title_prefix) { [string]$cfg.doc_title_prefix } else { "Study Guide - " }

function Get-CourseId($short) {
    if ($Course) { return $Course }
    $v = $cfg.courses.$short
    if ($v -is [psobject] -and $v.PSObject.Properties["id"]) { return [string]$v.id }
    return [string]$v
}
function Get-GuideMeta($name) {
    $stem = [IO.Path]::GetFileNameWithoutExtension($name)
    $short = ""; $mod = $Module
    if ($stem -match '^(.+?)-m(\d+)') { $short = $Matches[1]; if (-not $mod) { $mod = $Matches[2] } }
    [pscustomobject]@{ Name = "$stem.md"; Stem = $stem; Short = $short; Course = $(if ($short) { Get-CourseId $short } else { $Course }); Module = $mod }
}
function Has-Pass($stem) {
    $st = Join-Path $Dir "out\$stem-status.json"
    if (-not (Test-Path $st)) { return $false }
    try { return ((Get-Content $st -Raw | ConvertFrom-Json).verdict -eq "PASS") } catch { return $false }
}

# ---- pre-flight ----
Stage "Pre-flight"
try { $null = Invoke-WebRequest "http://127.0.0.1:20128/api/health" -UseBasicParsing -TimeoutSec 30; Info "OmniRoute: running" Green }
catch {
    if ($SkipWrite) { Info "OmniRoute: down (not needed, -SkipWrite)" Yellow }
    else { Write-Host "  OmniRoute is not running - start it (menu option 5, or: omniroute --no-open)" -ForegroundColor Red; return }
}

# ---- stage 1: inbox ----
$guideList = @()
if ($Inbox) {
    Stage "1. New study guides in Downloads"
    $raw = & python (Join-Path $Dir "ingest.py") --json 2>&1 | Out-String
    try { $ing = ($raw.Trim() -split "`n")[-1] | ConvertFrom-Json } catch { Write-Host $raw -ForegroundColor Red; $ing = $null }
    if ($ing) {
        foreach ($e in @($ing.new)) { Info "new:  $($e.file) -> guides\$($e.stem).md ($($e.questions) questions)" Green }
        foreach ($e in @($ing.existing)) { Info "have: $($e.file) -> guides\$($e.stem).md" }
        foreach ($e in @($ing.left_alone)) { Info "left in Downloads: $($e.file) ($($e.why))" }
        foreach ($e in @($ing.unknown)) { Info "not recognised: $($e.file) ($($e.why)) - add a match for it in pipeline.config.json" Yellow }
        # process new guides, plus picked-up ones that don't have a passing draft yet
        $guideList += @($ing.new | ForEach-Object { "$($_.stem).md" })
        $guideList += @($ing.existing | Where-Object { $Redo -or -not (Has-Pass $_.stem) } | ForEach-Object { "$($_.stem).md" })
    }
    # guides picked up earlier whose run was interrupted (no passing result yet): finish them too
    $idxPath = Join-Path $Dir "inbox\index.json"
    if (Test-Path $idxPath) {
        $idx = Get-Content $idxPath -Raw | ConvertFrom-Json
        foreach ($p in $idx.PSObject.Properties) {
            $st = Join-Path $Dir "out\$($p.Name)-status.json"
            if ((Test-Path (Join-Path $Dir "guides\$($p.Name).md")) -and -not (Test-Path $st) -and "$($p.Name).md" -notin $guideList) {
                Info "unfinished from before: $($p.Name)" Yellow
                $guideList += "$($p.Name).md"
            }
        }
    }
    if (-not $guideList.Count -and -not $Guide -and -not $All) { Info "nothing new to do"; return }
}
if ($All) { $guideList += @(Get-ChildItem -LiteralPath (Join-Path $Dir "guides") -Filter "*.md" -File | Sort-Object Name | ForEach-Object Name) }
if ($Guide) { $guideList += $Guide }
$guideList = @($guideList | ForEach-Object { if ($_ -like "*.md") { $_ } else { "$_.md" } } | Select-Object -Unique)
if (-not $guideList.Count) { Write-Host "Usage: .\run-pipeline.ps1 -Inbox | -Guide <course>-m<N> | -All" -ForegroundColor Yellow; return }
$metas = @($guideList | ForEach-Object { Get-GuideMeta $_ })
# which guides this run touches (status.py and the Cline agent only act on these)
[IO.File]::WriteAllText((Join-Path $Dir "out\last-run.json"), (@{ started = (Get-Date).ToString("s"); guides = @($metas.Stem) } | ConvertTo-Json))
Info ("Guides: " + ($metas.Stem -join ", "))

# ---- stage 2: Canvas login (only if a source needs pulling) ----
# a guide with no questions yet gets its study guide file from Canvas during the source pull
$needSource = @($metas | Where-Object {
    $src = Join-Path $Dir "sources\$($_.Stem).md"
    $noGuide = -not (Test-Path (Join-Path $Dir "guides\$($_.Stem).md"))
    $noGuide -or (-not $SkipSource -and ($RefreshSource -or -not (Test-Path $src) -or (Get-Item $src).Length -lt 1500)) })
if ($needSource.Count -and -not $SkipCookie -and -not $env:CANVAS_API_TOKEN) {
    Stage "2. Canvas sign-in"
    & python (Join-Path $Dir "refresh_cookie_pw.py") 2>&1 | ForEach-Object { Info $_ }
}

# ---- stage 3: source ----
function Invoke-Cline($prompt, $label) {
    Info ("Cline: " + $label) Cyan
    $guard = "RULES FOR THIS TASK: Use only real tool calls. If an MCP tool is missing, fails, or looks mocked, STOP and report that - never simulate, guess, or reconstruct what a tool would have returned. Do not write study-guide answers yourself.`n`nTASK:`n"
    $out = & cline --auto-approve true ($guard + $prompt) 2>&1 | Out-String
    ($out -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 3) | ForEach-Object { Info $_.Trim() }
    return $out
}
function Invoke-SourcePull($meta) {
    $src = Join-Path $Dir "sources\$($meta.Stem).md"
    $new = Join-Path $Dir "sources\$($meta.Stem).new.md"
    if (-not $meta.Course -or -not $meta.Module) { Info "$($meta.Stem): course/module unknown - name it <course>-m<N> with <course> in pipeline.config.json" Yellow; return }
    New-Item -ItemType Directory -Force -Path (Join-Path $Dir "sources") | Out-Null
    Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue
    if ($SourceVia -eq "cline") {
        Invoke-Cline "Use the canvas MCP tools (or playwright on $canvasHost) to open course $($meta.Course), Module $($meta.Module). Read every page in that module and save the combined page text as markdown to $new - the real text, not a summary. Do nothing else." "source pull" | Out-Null
    } else {
        $gdir = Join-Path $Dir "inbox\from-canvas\$($meta.Stem)"
        & python (Join-Path $Dir "canvas_scrape.py") pull $meta.Course $meta.Module --out $new --guide-dir $gdir 2>&1 | ForEach-Object { Info $_ }
        $gp = Join-Path $Dir "guides\$($meta.Stem).md"
        if (-not (Test-Path $gp)) {
            $gf = Get-ChildItem -LiteralPath $gdir -File -ErrorAction SilentlyContinue | Where-Object { $_.Extension -in ".docx", ".pdf", ".md", ".txt" } | Select-Object -First 1
            if ($gf) { & python (Join-Path $Dir "ingest.py") --file $gf.FullName --as $meta.Stem 2>&1 | ForEach-Object { Info $_ Green } }
            elseif ($cfg.generate_missing_guides -ne $false -and (Test-Path -LiteralPath $new) -and (Get-Item -LiteralPath $new).Length -gt 1500) {
                # no study guide in Canvas for this module: write questions from its material (marked as generated)
                Copy-Item -LiteralPath $new -Destination (Join-Path $Dir "sources\$($meta.Stem).md") -Force
                Info "no study guide in Canvas for $($meta.Stem) - generating questions from the module material" Yellow
                & python (Join-Path $Dir "make_guide.py") $meta.Stem 2>&1 | ForEach-Object { Info $_ }
            }
            else { Info "no study guide file found in Canvas for $($meta.Stem) - add the questions yourself (menu option 1 or the dashboard)" Yellow }
        }
    }
    if ((Test-Path -LiteralPath $new) -and (Get-Item -LiteralPath $new).Length -gt 1500) {
        if (Test-Path -LiteralPath $src) {
            $bak = Join-Path $Dir "backups\sources"; New-Item -ItemType Directory -Force -Path $bak | Out-Null
            Copy-Item -LiteralPath $src -Destination (Join-Path $bak ("$($meta.Stem)-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".md"))
        }
        Move-Item -LiteralPath $new -Destination $src -Force
        Info "source ready: sources\$($meta.Stem).md ($((Get-Item $src).Length) bytes)" Green
    } else {
        Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue
        Info "could not get enough course material for $($meta.Stem) - kept any existing source" Red
    }
}
if ($needSource.Count) {
    Stage "3. Course material from Canvas"
    foreach ($m in $needSource) { Invoke-SourcePull $m }
}

# ---- stage 4: write ----
$runAll = Join-Path $Dir "run-all.ps1"
if (-not $SkipWrite) {
    Stage "4. Write + check + grade"
    $todo = @($metas | Where-Object { Test-Path (Join-Path $Dir "guides\$($_.Stem).md") } | Where-Object { $Redo -or $Guide -or $All -or -not (Has-Pass $_.Stem) })
    if ($Parallel -and $todo.Count -gt 1) {
        $procs = foreach ($m in $todo) { Start-Process powershell.exe -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $runAll, "-Guide", $m.Name) -WindowStyle Hidden -PassThru }
        Info "running $($todo.Count) guides in parallel..."
        $procs | Wait-Process -Timeout 1800 -ErrorAction SilentlyContinue
    } else {
        foreach ($m in $todo) {
            & powershell -NoProfile -ExecutionPolicy Bypass -File $runAll -Guide $m.Name 2>&1 |
                Where-Object { "$_" -match "grade:|verdict:|ERROR|leak|truncated|audit FAIL|writer draft|kept previous" } | ForEach-Object { Info "$($m.Stem): $("$_".Trim())" }
        }
    }
}

# ---- stage 5: deliver ----
$filled = @{}
if (-not $NoFill) {
    $index = if (Test-Path (Join-Path $Dir "inbox\index.json")) { Get-Content (Join-Path $Dir "inbox\index.json") -Raw | ConvertFrom-Json } else { $null }
    $deliver = @($metas | Where-Object { $index -and $index.($_.Stem) -and (Test-Path (Join-Path $Dir "out\$($_.Stem)-draft.md")) })
    if ($deliver.Count) {
        Stage "5. Filled Word copies"
        foreach ($m in $deliver) {
            $o = & python (Join-Path $Dir "fill_docx.py") $m.Stem 2>&1 | Out-String
            Info $o.Trim()
            if ($o -match '-> (.+\.docx)') { $filled[$m.Stem] = $Matches[1].Trim() }
        }
    }
}

# ---- stage 6: Google Doc (optional) ----
if ($GoogleDoc) {
    Stage "6. Google Docs"
    foreach ($m in $metas) {
        $draft = Join-Path $Dir "out\$($m.Stem)-draft.md"
        if (Test-Path $draft) { Invoke-Cline "Read $draft. Create a new Google Doc in my Drive named '$docPrefix$($m.Stem)'. Put the file's text into it exactly as written. Print the URL. Do nothing else." "Google Doc $($m.Stem)" | Out-Null }
    }
}

# ---- summary ----
Stage "Summary"
foreach ($m in $metas) {
    $st = Join-Path $Dir "out\$($m.Stem)-status.json"
    $s = if (Test-Path $st) { Get-Content $st -Raw | ConvertFrom-Json } else { $null }
    $line = "{0,-14} verdict={1,-10} grade={2,-6} gaps={3}" -f $m.Stem, $(if ($s) { $s.verdict } else { "-" }), $(if ($s -and $s.grade) { $s.grade } else { "-" }), $(if ($s) { $s.not_covered } else { "-" })
    Write-Host "  $line"
    if ($filled[$m.Stem]) { Info "  filled copy: $($filled[$m.Stem])" Green }
}

} finally { Remove-Item -LiteralPath $lock -Force -ErrorAction SilentlyContinue }
