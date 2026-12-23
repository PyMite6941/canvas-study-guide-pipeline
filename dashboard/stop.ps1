# Stops the dashboard server and Caddy started by start.ps1 (by their recorded PIDs only).
$runDir = Join-Path $PSScriptRoot "run"
foreach ($name in "caddy", "server") {
    $pidFile = Join-Path $runDir "$name.pid"
    if (Test-Path $pidFile) {
        $id = [int](Get-Content $pidFile)
        if (Get-Process -Id $id -ErrorAction SilentlyContinue) {
            & taskkill.exe /PID $id /T /F | Out-Null
            Write-Host "stopped $name (pid $id)"
        }
        Remove-Item $pidFile -Force
    }
}
