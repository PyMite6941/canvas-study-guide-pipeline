# pipeline-bg.ps1 - start run-pipeline.ps1 in the background and return at once.
# For agents (Cline) whose commands time out: start with this, then poll `python status.py --wait 20 --poll 1`.
#   .\pipeline-bg.ps1 -Inbox
#   .\pipeline-bg.ps1 -Guide history1-m3 -Redo
$root = $PSScriptRoot
$log = Join-Path $root "logs\pipeline-last.log"
New-Item -ItemType Directory -Force -Path (Join-Path $root "logs") | Out-Null
$lock = Join-Path $root "out\.pipeline.lock"
if (Test-Path $lock) {
    $old = [int](Get-Content $lock -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) {
        if ($env:STUDY_AGENT_WAITS) { "A pipeline run is already in progress (pid $old). The agent script waits for it: end your session now with submit_and_exit." }
        else { "A pipeline run is already in progress (pid $old). Poll: python status.py --wait 20 --poll 1" }
        return
    }
}
# keep the previous run's output (a crashed run's error would otherwise be overwritten by the next run)
foreach ($ext in "", ".err") {
    if (Test-Path "$log$ext") { Copy-Item "$log$ext" (Join-Path $root "logs\pipeline-prev.log$ext") -Force -ErrorAction SilentlyContinue }
}
$argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $root "run-pipeline.ps1")) + $args
$p = Start-Process powershell.exe -ArgumentList $argList -WindowStyle Hidden -PassThru -RedirectStandardOutput $log -RedirectStandardError "$log.err"
"Started the pipeline in the background (pid $($p.Id)) with: $($args -join ' ')"
if ($env:STUDY_AGENT_WAITS) {
    # started by inbox-agent.ps1, which waits for the run and calls Cline back with the results
    "Do not poll. The agent script waits for this run and sends you the results: end your session now with submit_and_exit (summary STARTED)."
} else {
    "Now run: python status.py --wait 20 --poll 1   (repeat until it says the pipeline is idle)"
}
