# inbox-agent.ps1 - let Cline handle new study guides from Downloads.
# Started by the watchdog (every 5 min, when "watch_downloads" is on) or the dashboard.
# Cline runs the pipeline, checks the results, retries a failed guide once, fixes the Canvas
# sign-in if it expired, and writes a short report. Without Cline it runs the pipeline directly.
#   .\inbox-agent.ps1            process what's new in Downloads
#   .\inbox-agent.ps1 -Script    skip Cline, just run the pipeline
[CmdletBinding()]
param([switch]$Script)
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = "utf-8"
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

    $prompt = @"
RULES FOR THIS TASK: Use only real tool calls and real command output. Never simulate, guess, or invent results. Do not write study-guide answers yourself - the pipeline writes them and checks them. Never open quizzes or tests and never submit anything to Canvas. Never print or copy the Canvas login cookie.

TASK: New study guides may have arrived in my Downloads folder. Work in the folder $root.
This is Windows PowerShell 5.1: never use && (use ; instead). Long commands time out, so the pipeline runs in the background:
1. Run: .\pipeline-bg.ps1 -Inbox
2. Run: python status.py --wait 20 --poll 1 . While it says RUNNING, run the exact next command it prints (the --poll number goes up each time, never repeat the same command) until it prints 'pipeline: idle'. Do not run other commands while it is running.
3. Read the 'last run summary' and the guide table that status.py prints.
4. If it mentions that the Canvas login expired or the course material could not be read, run: python refresh_cookie_pw.py --force
   If that succeeds, go back to step 1 once. If it fails, tell me to sign in to Canvas in Chrome.
5. Only for guides listed under 'guides in the last run' whose verdict is FAIL, ERROR or TRUNCATED: run .\pipeline-bg.ps1 -Guide <guide> -Redo, then step 2 again. Only once per guide.
6. If a file was 'not recognised', tell me which file and that its course needs a 'match' in pipeline.config.json.
7. Finish with a short report that starts with the word REPORT: and has one line per guide from this run (verdict, grade, gaps, filled copy path), plus anything I must do myself.
If the summary says 'nothing new to do', report that and stop.
"@
    function Invoke-ClineAgent($text) {
        $text = $text.Replace('"', "'")  # Windows PowerShell splits native arguments at embedded double quotes
        $before = (Get-Item $log).Length
        & node $clineJs --auto-approve true --cwd $root $text 2>&1 | ForEach-Object { Add-Content -Path $log -Value ("$_" -replace "\x1b\[[0-9;]*m", "") }
        Log "Cline finished (exit $LASTEXITCODE)"
        $fs = [IO.File]::Open($log, 'Open', 'Read', 'ReadWrite'); $fs.Seek($before, 'Begin') | Out-Null
        $new = (New-Object IO.StreamReader($fs)).ReadToEnd(); $fs.Close()
        return ($new -match "REPORT:")
    }
    function Wait-Pipeline {
        $lockP = Join-Path $root "out\.pipeline.lock"
        for ($i = 0; $i -lt 360 -and (Test-Path $lockP); $i++) {
            $pp = [int](Get-Content $lockP -ErrorAction SilentlyContinue | Select-Object -First 1)
            if (-not ($pp -and (Get-Process -Id $pp -ErrorAction SilentlyContinue))) { break }
            Start-Sleep 5
        }
    }
    Log "handing the Downloads inbox to Cline"
    $reported = Invoke-ClineAgent $prompt
    # Cline sessions can end early (aborted, or it stopped polling): finish the run, then let
    # Cline review the results in a short second pass.
    for ($pass = 2; -not $reported -and $pass -le 3; $pass++) {
        Wait-Pipeline
        Log "Cline stopped before its report - review pass $pass"
        $review = "RULES: Use only real command output. Never invent results. Do not write study-guide answers yourself. Windows PowerShell 5.1: never use &&.`n`n" +
            "TASK: In the folder $root a study-guide pipeline run has just finished (or is finishing). Run: python status.py --wait 20 --poll 1 and, while it says RUNNING, run the exact next command it prints (the --poll number goes up) until it prints pipeline: idle.`n" +
            "Then: if it mentions an expired Canvas login, run python refresh_cookie_pw.py --force and say whether it worked. " +
            "Only for guides listed under 'guides in the last run' (never any other guide): if its verdict is FAIL, ERROR or TRUNCATED, run .\pipeline-bg.ps1 -Guide <guide> -Redo and poll with python status.py --wait 20 --poll 1 then the next command it prints, until idle (once per guide). " +
            "Finish with a short report that starts with REPORT: and has one line per guide from the last run (verdict, grade, gaps, filled copy path), plus anything I must do myself."
        $reported = Invoke-ClineAgent $review
    }
    Wait-Pipeline
    $report = Join-Path $root "out\last-agent-report.txt"
    $all = Get-Content $log -Raw
    $at = $all.LastIndexOf("REPORT:")
    $body = if ($at -ge 0) { $all.Substring($at) } else { ((Get-Content $log -Tail 30) -join "`n") }
    $st = & python (Join-Path $root "status.py") 2>&1 | Out-String
    Set-Content -Path $report -Encoding utf8 -Value ($body.Trim() + "`n`n--- status ---`n" + $st.Trim())
} finally { Remove-Item -LiteralPath $lock -Force -ErrorAction SilentlyContinue }
