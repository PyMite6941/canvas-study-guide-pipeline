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
    if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) { "A pipeline run is already in progress (pid $old). Poll: python status.py --wait 20 --poll 1"; return }
}
$argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $root "run-pipeline.ps1")) + $args
$p = Start-Process powershell.exe -ArgumentList $argList -WindowStyle Hidden -PassThru -RedirectStandardOutput $log -RedirectStandardError "$log.err"
"Started the pipeline in the background (pid $($p.Id)) with: $($args -join ' ')"
"Now run: python status.py --wait 20 --poll 1   (repeat until it says the pipeline is idle)"
