[CmdletBinding()]
param(
    [string]$Dir = "",
    [string]$Port = "9220",
    [string]$CookieName = "canvas_session",
    [string]$DomainHint = "instructure.com"
)
$ErrorActionPreference = "Continue"
if (-not $Dir) {
    if ($PSScriptRoot) { $Dir = $PSScriptRoot }
    elseif ($MyInvocation.MyCommand.Path) { $Dir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    else { $Dir = (Get-Location).Path }
}
$Dir = [IO.Path]::GetFullPath($Dir)
Set-Location -LiteralPath $Dir
$cursorPath = Join-Path $env:USERPROFILE ".cursor\mcp.json"
$clinePath  = Join-Path $env:USERPROFILE ".cline\data\settings\cline_mcp_settings.json"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$jsPath = Join-Path $Dir "cdp-cookie.js"
if (-not (Test-Path -LiteralPath $jsPath)) {
    $b = Join-Path $Dir "omniboot.ps1"
    if (Test-Path -LiteralPath $b) { & powershell -ExecutionPolicy Bypass -File $b emit | Out-Null }
}
if (-not (Test-Path -LiteralPath $jsPath)) { Write-Host "  cdp-cookie.js missing - run: .\omniboot.ps1 emit" -ForegroundColor Red; exit 3 }
$cursor = Get-Content -LiteralPath $cursorPath -Raw | ConvertFrom-Json
$canvasBase = ""
try { $canvasBase = [string]((Get-Content -LiteralPath (Join-Path $Dir "pipeline.config.json") -Raw | ConvertFrom-Json).canvas_base_url) } catch { }
try { if ($cursor.mcpServers.canvas.env.CANVAS_BASE_URL) { $canvasBase = [string]$cursor.mcpServers.canvas.env.CANVAS_BASE_URL } } catch { }
$cdpOk = $false
try { $null = Invoke-WebRequest -Uri ("http://127.0.0.1:" + $Port + "/json/version") -UseBasicParsing -TimeoutSec 3; $cdpOk = $true } catch { $cdpOk = $false }
if (-not $cdpOk) {
    Write-Host "  CDP 127.0.0.1:$Port not reachable." -ForegroundColor Yellow
    Write-Host "  In Chrome open chrome://inspect/#remote-debugging and tick" -ForegroundColor Yellow
    Write-Host "  'Allow remote debugging for this browser instance', then re-run." -ForegroundColor Yellow
    exit 2
}
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) { Write-Host "  node not on PATH" -ForegroundColor Red; exit 3 }
$out = & $node.Source $jsPath $Port $CookieName $DomainHint 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) { Write-Host ("  cookie pull failed: " + ($out -replace "\s+", " ")) -ForegroundColor Red; exit 4 }
$m = [regex]::Match($out, "\{.*\}")
if (-not $m.Success) { Write-Host "  no JSON from cdp-cookie.js" -ForegroundColor Red; exit 4 }
$info = $m.Value | ConvertFrom-Json
$cookie = $CookieName + "=" + $info.value
if ($cookie.Length -lt 30) { Write-Host "  cookie too short" -ForegroundColor Red; exit 4 }
$bk = $cursorPath + ".bak." + (Get-Date -Format "yyyyMMdd-HHmmss")
Copy-Item -LiteralPath $cursorPath -Destination $bk -Force
$cursor.mcpServers.canvas.env.CANVAS_COOKIE = $cookie
[IO.File]::WriteAllText($cursorPath, ($cursor | ConvertTo-Json -Depth 14), $utf8)
Write-Host ("  cursor mcp.json updated (backup " + (Split-Path -Leaf $bk) + ")") -ForegroundColor Green
if (Test-Path -LiteralPath $clinePath) {
    $cline = Get-Content -LiteralPath $clinePath -Raw | ConvertFrom-Json
    $srv = $cline.mcpServers.canvas
    if ($srv) {
        if ($srv.PSObject.Properties.Name -contains "transport") { $srv.transport.env.CANVAS_COOKIE = $cookie }
        elseif ($srv.PSObject.Properties.Name -contains "env") { $srv.env.CANVAS_COOKIE = $cookie }
        Copy-Item -LiteralPath $clinePath -Destination ($clinePath + ".bak." + (Get-Date -Format "yyyyMMdd-HHmmss")) -Force
        [IO.File]::WriteAllText($clinePath, ($cline | ConvertTo-Json -Depth 14), $utf8)
        Write-Host "  cline settings updated" -ForegroundColor Green
    }
}
try {
    $r = Invoke-WebRequest -Uri ($canvasBase.TrimEnd("/") + "/api/v1/courses?per_page=1") -Headers @{ Cookie = $cookie } -UseBasicParsing -TimeoutSec 20
    if ($r.StatusCode -eq 200) { Write-Host "  verify: Canvas API 200 - cookie is live" -ForegroundColor Green; exit 0 }
} catch {
    Write-Host "  verify FAILED - cookie rejected. Log into Canvas in Chrome again, then re-run." -ForegroundColor Red
    exit 5
}