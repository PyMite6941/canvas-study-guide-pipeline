# inbox-agent.ps1 - let Cline handle new study guides from Downloads.
# Started by the watchdog (every 5 min, when "watch_downloads" is on) or the dashboard.
# Cline starts the pipeline, reviews each finished run, retries a failed guide once, fixes the Canvas
# sign-in if it expired, and writes a short report; this script waits for the runs in between. Without Cline it runs the pipeline directly.
#   .\inbox-agent.ps1            process what's new in Downloads
#   .\inbox-agent.ps1 -Script    skip Cline, just run the pipeline
[CmdletBinding()]
param([switch]$Script)
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = "utf-8"
$env:STUDY_AGENT_WAITS = "1"   # pipeline-bg.ps1 then tells Cline to exit instead of polling
$logDir = Join-Path $root "logs\agent"
New-Item -ItemType Directory -Force -Path $logDir, (Join-Path $root "out") | Out-Null
$log = Join-Path $logDir ("inbox-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log")
function Log($m) { $line = "[$(Get-Date -Format 'HH:mm:ss')] $m"; Add-Content -Path $log -Value $line; Write-Host $line }

# one agent at a time
$lock = Join-Path $root "out\.agent.lock"
if (Test-Path $lock) {
    $old = [int](Get-Content $lock -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) { Write-Host "Agent already running (pid $old)."; return }
}
Set-Content -Path $lock -Value $PID
try {
    $cfg = Get-Content (Join-Path $root "pipeline.config.json") -Raw | ConvertFrom-Json
    $clineJs = Join-Path $env:APPDATA "npm\node_modules\cline\bin\cline"
    $useCline = -not $Script -and $cfg.inbox_runner -eq "cline" -and (Test-Path $clineJs)

    if (-not $useCline) {
        Log "running the pipeline directly"
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "run-pipeline.ps1") -Inbox 2>&1 | ForEach-Object { Log "$_" }
        return
    }

    # Cline makes the decisions; this script does the waiting. Cline stops a session after 5 identical
    # commands in a row and its commands time out after 30 s, so Cline never polls a long run: each
    # session either starts one pipeline run and exits, or writes the final report. After a run
    # finishes, Cline is called back with the results.
    $rules = "RULES FOR THIS TASK: You only download study guides and fill them in through the pipeline. Never open, take, answer or submit quizzes, tests, exams or DBQs, never use Canvas or browser tools, never edit files: a guard blocks anything but the pipeline commands and ends your session. Use only real tool calls and real command output. Never simulate, guess, or invent results. Do not write study-guide answers yourself - the pipeline writes them and checks them. Never open quizzes or tests and never submit anything to Canvas. Never print or copy the Canvas login cookie. This is Windows PowerShell 5.1: never use && (use ; instead). Use the run_commands tool for commands."
    $noWait = "Do not wait for the pipeline and do not poll status.py: it runs in the background, I wait for it and then send you the results. Right after starting it, end your session by calling the submit_and_exit tool with the summary STARTED. Never answer in plain text without calling submit_and_exit."
    function Invoke-ClineAgent($text) {
        $text = $text.Replace('"', "'")  # Windows PowerShell splits native arguments at embedded double quotes
        $before = (Get-Item $log).Length
        & node $clineJs --auto-approve true --timeout 600 --cwd $root $text 2>&1 | ForEach-Object { Add-Content -Path $log -Value ("$_" -replace "\x1b\[[0-9;]*m", "") }
        Log "Cline finished (exit $LASTEXITCODE)"
        $fs = [IO.File]::Open($log, 'Open', 'Read', 'ReadWrite'); $fs.Seek($before, 'Begin') | Out-Null
        $new = (New-Object IO.StreamReader($fs)).ReadToEnd(); $fs.Close()
        return $new
    }
    function Test-PipelineRunning {
        $lockP = Join-Path $root "out\.pipeline.lock"
        if (-not (Test-Path $lockP)) { return $false }
        $pp = [int](Get-Content $lockP -ErrorAction SilentlyContinue | Select-Object -First 1)
        return [bool]($pp -and (Get-Process -Id $pp -ErrorAction SilentlyContinue))
    }
    function Wait-Pipeline {
        for ($i = 0; $i -lt 720 -and (Test-PipelineRunning); $i++) { Start-Sleep 5 }
    }
    function Get-LastRunGuides {
        $lr = Join-Path $root "out\last-run.json"
        if (-not (Test-Path $lr)) { return @() }
        try { return @((Get-Content $lr -Raw | ConvertFrom-Json).guides) } catch { return @() }
    }

    Log "handing the Downloads inbox to Cline"
    $out = Invoke-ClineAgent ($rules + "`n`nTASK: New study guides may have arrived in my Downloads folder. Work in the folder $root.`n" +
        "Run: .\pipeline-bg.ps1 -Inbox`n" + $noWait)
    if (-not (Test-PipelineRunning) -and $out -notmatch "Started the pipeline|already in progress") {
        Log "Cline did not start the run - starting it for Cline"
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "pipeline-bg.ps1") -Inbox | ForEach-Object { Log "$_" }
    }
    $seen = New-Object System.Collections.Generic.List[string]
    $retried = New-Object System.Collections.Generic.List[string]
    $cookieTried = $false
    $reported = $false
    for ($round = 1; $round -le 6 -and -not $reported; $round++) {
        Wait-Pipeline
        foreach ($g in Get-LastRunGuides) { if ($g -and -not $seen.Contains($g)) { $seen.Add($g) } }
        $st = (& python (Join-Path $root "status.py") 2>&1 | Out-String).Trim()
        Log "run finished - Cline review round $round"
        $done = if ($retried.Count) { ($retried -join ", ") } else { "none" }
        $all = if ($seen.Count) { ($seen -join ", ") } else { "none" }
        $cookieLine = if ($cookieTried) { "The Canvas sign-in refresh was already tried once: do not try it again, tell me to sign in to Canvas in Chrome." } else { "If it mentions that the Canvas login expired or the course material could not be read, run: python refresh_cookie_pw.py --force . If that works, run .\pipeline-bg.ps1 -Inbox and reply STARTED. If it fails, put in your report that I must sign in to Canvas in Chrome." }
        $out = Invoke-ClineAgent ($rules + "`n`nTASK: Work in the folder $root. A study-guide pipeline run has finished. This is what python status.py printed just now:`n----`n$st`n----`n" +
            "Guides handled in this session so far: $all. Guides already retried (never retry these again): $done.`n" +
            "Decide what to do, in this order:`n" +
            "1. $cookieLine`n" +
            "2. Otherwise, if a guide listed under 'guides in the last run' has verdict FAIL, ERROR or TRUNCATED and was not retried yet, run .\pipeline-bg.ps1 -Guide <that guide> -Redo for ONE such guide, then reply STARTED. Never touch any other guide.`n" +
            "3. Otherwise you are done: if a file was 'not recognised', say which file and that its course needs a 'match' in pipeline.config.json. Then end your session by calling the submit_and_exit tool with a short report that starts with the word REPORT: with one line per guide handled in this session (verdict, grade, gaps, filled copy path), plus anything I must do myself.`n" +
            "You may run python status.py once if you need to check something. " + $noWait)
        if ($out -match "refresh_cookie_pw") { $cookieTried = $true }
        foreach ($m in [regex]::Matches($out, "pipeline-bg\.ps1 -Guide (\S+) -Redo")) { $g = $m.Groups[1].Value; if (-not $retried.Contains($g)) { $retried.Add($g) } }
        $reported = ($out -match "REPORT:") -and -not (Test-PipelineRunning)
    }
    Wait-Pipeline
    $report = Join-Path $root "out\last-agent-report.txt"
    $all = Get-Content $log -Raw
    $at = $all.LastIndexOf("REPORT:")
    $body = if ($at -ge 0) { $all.Substring($at) } else { ((Get-Content $log -Tail 30) -join "`n") }
    $st = & python (Join-Path $root "status.py") 2>&1 | Out-String
    Set-Content -Path $report -Encoding utf8 -Value ($body.Trim() + "`n`n--- status ---`n" + $st.Trim())
} finally { Remove-Item -LiteralPath $lock -Force -ErrorAction SilentlyContinue }
