# Run once from an ELEVATED PowerShell. Lets other devices on your tailnet reach the
# dashboard (8443) and OmniRoute UI (8444) - and nothing else: Tailscale address ranges only.
#Requires -RunAsAdministrator
$name = "Canvas Study Helper (Caddy, tailnet only)"
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8443, 8444 `
    -RemoteAddress "100.64.0.0/10", "fd7a:115c:a1e0::/48" -Profile Any | Out-Null
# Windows may have auto-created broad "caddy.exe" allow/block rules from a first-run prompt; remove them
Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like "caddy*" -and $_.DisplayName -ne $name } |
    Remove-NetFirewallRule
Write-Host "Firewall rule '$name' in place."
