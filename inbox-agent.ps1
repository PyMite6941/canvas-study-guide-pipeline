# inbox-agent.ps1 - let Cline handle new study guides from Downloads.
# Started by the watchdog (every 5 min, when "watch_downloads" is on) or the dashboard.
# The script starts the pipeline; Cline reviews each finished run and decides: retry a failed guide
# (once), fix the Canvas sign-in, or report. The script checks each decision and runs it. Without Cline it runs the pipeline directly.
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
    # keep the PC awake for the whole session (pipeline runs and Cline reviews); released on exit
    try {
        Add-Type -Namespace Win32 -Name AgentPower -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);' -ErrorAction Stop
        [void][Win32.AgentPower]::SetThreadExecutionState([uint32]"0x80000001")
    } catch {}
    $cfg = Get-Content (Join-Path $root "pipeline.config.json") -Raw | ConvertFrom-Json
    $clineJs = Join-Path $env:APPDATA "npm\node_modules\cline\bin\cline"
    $useCline = -not $Script -and $cfg.inbox_runner -eq "cline" -and (Test-Path $clineJs)

    if (-not $useCline) {
        Log "running the pipeline directly"
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "run-pipeline.ps1") -Inbox 2>&1 | ForEach-Object { Log "$_" }
        return
    }

    # Cline makes the decisions; this script carries them out. Cline reviews each finished run and
    # answers with one decision through submit_and_exit: RETRY <guide>, LOGIN, or REPORT: ...
    # The script checks the decision against the rules (only failed guides from this session, each
    # once) and runs the matching pipeline command itself, so a mistyped command can never cost a
    # round, and Cline never needs to poll (it stops after 5 identical commands, 30 s per command).
    # The guard hook (.clinerules/hooks/PreToolUse.js) still blocks anything else Cline tries.
    $rules = "RULES FOR THIS TASK: You manage a tool that only downloads study guides and fills them in through its pipeline, in the student's own writing style. Never open, take, answer or submit quizzes, tests, exams or DBQs, never use Canvas or browser tools, never edit files: a guard blocks anything but the pipeline's own commands and ends your session. Use only real command output. Never simulate, guess, or invent results. Do not write study-guide answers yourself. Never print or copy the Canvas login cookie."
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
        for ($i = 0; $i -lt 1440 -and (Test-PipelineRunning); $i++) { Start-Sleep 5 }
    }
    function Get-LastRunGuides {
        $lr = Join-Path $root "out\last-run.json"
        if (-not (Test-Path $lr)) { return @() }
        try { return @((Get-Content $lr -Raw | ConvertFrom-Json).guides) } catch { return @() }
    }
    function Get-Verdict($g) {
        $sp = Join-Path $root "out\$g-status.json"
        if (-not (Test-Path $sp)) { return "MISSING" }
        try { return [string](Get-Content $sp -Raw | ConvertFrom-Json).verdict } catch { return "UNREADABLE" }
    }
    function Get-Unsupported($g) {  # QC: answers with almost no support in the course material
        $qp = Join-Path $root "out\$g-qc.json"
        if (-not (Test-Path $qp)) { return 0 }
        try { return [int](Get-Content $qp -Raw -Encoding UTF8 | ConvertFrom-Json).unsupported } catch { return 0 }
    }
    function Start-Run([string[]]$runArgs) {
        Log ("starting: pipeline-bg.ps1 " + ($runArgs -join " "))
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "pipeline-bg.ps1") @runArgs | ForEach-Object { Log "$_" }
    }

    Log "new study guides in Downloads - starting the pipeline, Cline reviews each finished run"
    Start-Run @("-Inbox")
    $seen = New-Object System.Collections.Generic.List[string]
    $retried = New-Object System.Collections.Generic.List[string]
    $cookieTried = $false
    $reported = $false
    for ($round = 1; $round -le 10 -and -not $reported; $round++) {
        Wait-Pipeline
        foreach ($g in Get-LastRunGuides) { if ($g -and -not $seen.Contains($g)) { $seen.Add($g) } }
        # the guide check is a must: QC every guide of this session against its course material before
        # Cline sees the results (cheap, no AI), whatever the pipeline run did
        foreach ($g in $seen) {
            if (Test-Path (Join-Path $root "out\$g-draft.md")) {
                $q = (& { $ErrorActionPreference = "Continue"; & python (Join-Path $root "qc.py") $g 2>&1 } | Out-String) -split "`n" | Where-Object { $_ -match "QC " } | Select-Object -First 1
                if ($q) { Log ("  " + $q.Trim()) } else { Log "  QC could not check $g" }
            }
        }
        $st = (& python (Join-Path $root "status.py") 2>&1 | Out-String).Trim()
        # needs another run: a failed verdict, or QC found 2+ answers the course material does not back up
        $failed = @($seen | Where-Object { ((Get-Verdict $_) -match "^(FAIL|ERROR|TRUNCATED|MISSING|UNPARSEABLE)$" -or (Get-Unsupported $_) -ge 2) -and -not $retried.Contains($_) })
        $loginBad = $st -match "expired|could not be read|sign in to Canvas"
        Log ("run finished - Cline review round $round (not passed yet: " + $(if ($failed.Count) { $failed -join ", " } else { "none" }) + ")")
        $done = if ($retried.Count) { ($retried -join ", ") } else { "none" }
        $all = if ($seen.Count) { ($seen -join ", ") } else { "none" }
        $out = Invoke-ClineAgent ($rules + "`n`nTASK: Work in the folder $root. A study-guide pipeline run has finished. This is what python status.py printed just now:`n----`n$st`n----`n" +
            "Guides handled in this session: $all. Already retried (never again): $done.`n" +
            "Guides that need a retry now (failed verdict, or 2+ answers the material does not back up): " + $(if ($failed.Count) { ($failed -join ", ") + ". Choose RETRY for one of these; do not REPORT while this list is not empty." } else { "none - choose REPORT:." }) + "`n" +
            "Decide ONE next step and end your session by calling the submit_and_exit tool with a summary that starts with exactly one of these words:`n" +
            "LOGIN - if the output says the Canvas login expired or the course material could not be read" + $(if ($cookieTried) { " (already tried once: do not choose LOGIN again, say in your REPORT that I must sign in to Canvas in Chrome)" } else { "" }) + ".`n" +
            "RETRY <guide> - for ONE guide handled in this session whose verdict is FAIL, ERROR or TRUNCATED, or whose QC line shows 2 or more unsupported answers (answers the course material does not back up), and that was not retried yet, for example: RETRY apush1-m3`n" +
            "REPORT: - when nothing is left to retry. One line per guide handled in this session (verdict, grade, gaps, filled copy path), any file that was 'not recognised' (its course needs a 'match' in pipeline.config.json), the QC line for each guide (how many answers are backed by the course material), and anything I must do myself.`n" +
            "I run the commands for you; do not run pipeline commands yourself. The only commands you may run to look closer are exactly: python status.py, python qc.py <guide> (no other options), and reading files in out\\ or guides\\. Anything else ends your session. Decide within three tool calls; the lists above already say what to choose, and you do not need to read the code or the course material.")
        # Cline's last decision word in its output; checked against the rules before anything runs
        $dec = [regex]::Matches($out, "\b(RETRY\s+[A-Za-z0-9_]+-m\d+|LOGIN|REPORT:)")
        $choice = if ($dec.Count) { $dec[$dec.Count - 1].Value } else { "" }
        Log "Cline decided: $(if ($choice) { $choice } else { '(nothing)' })"
        if ($choice -eq "LOGIN" -and -not $cookieTried -and $loginBad) {
            $cookieTried = $true
            $r = & { $ErrorActionPreference = "Continue"; & python (Join-Path $root "refresh_cookie_pw.py") --force 2>&1 } | Out-String
            Log ("sign-in refresh: " + $r.Trim())
            if ($LASTEXITCODE -eq 0) { Start-Run @("-Inbox") }
            continue
        }
        if ($choice -match "^RETRY\s+(\S+)$") {
            $g = $Matches[1]
            if ($failed -contains $g) { $retried.Add($g); Start-Run @("-Guide", $g, "-Redo"); continue }
            Log "  $g is not a failed guide from this session that can still be retried - ignored"
        }
        if ($choice -eq "REPORT:" -and -not $failed.Count) { $reported = $true; continue }
        # no usable decision: keep the promise anyway (each failed guide retried once), then report
        if ($failed.Count) { $g = $failed[0]; Log "  retrying $g once (rule: each failed guide gets one retry)"; $retried.Add($g); Start-Run @("-Guide", $g, "-Redo"); continue }
        $reported = $true   # nothing left to retry: finish (the report falls back to the status output)
    }
    Wait-Pipeline
    $report = Join-Path $root "out\last-agent-report.txt"
    # the script's own summary, from the result files (never depends on what Cline wrote)
    $idx = $null; try { $idx = Get-Content (Join-Path $root "inbox\index.json") -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
    $lines = @("Study guides handled: $(if ($seen.Count) { $seen -join ', ' } else { 'none' })")
    foreach ($g in $seen) {
        $s = $null; try { $s = Get-Content (Join-Path $root "out\$g-status.json") -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
        $q = $null; try { $q = Get-Content (Join-Path $root "out\$g-qc.json") -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
        $l = "- ${g}: verdict $(if ($s) { $s.verdict } else { 'not run' }), grade $(if ($s -and $s.grade) { $s.grade } else { '-' })"
        if ($q) { $l += "; check: $($q.supported) of $($q.answers) answers backed by the course material, $($q.weak) weak, $($q.unsupported) unsupported, $($q.gaps) not covered" }
        if ($s -and $s.audit_note) { $l += "; note: $($s.audit_note)" }
        if ($retried.Contains($g)) { $l += "; retried once" }
        $lines += $l
    }
    $filledDir = Join-Path $env:USERPROFILE "Downloads\Completed Study Guides"
    $lines += "Filled copies: $filledDir"
    $lines += "Full log of this session: $log"
    $st = & python (Join-Path $root "status.py") 2>&1 | Out-String
    Set-Content -Path $report -Encoding utf8 -Value (($lines -join "`n") + "`n`n--- status ---`n" + $st.Trim())
} finally { Remove-Item -LiteralPath $lock -Force -ErrorAction SilentlyContinue }
