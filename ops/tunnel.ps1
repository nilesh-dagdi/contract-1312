param(
  [int]$LocalPort = 18096,
  [string]$RemoteHost = "nilesh@vaultstackai"
)

$ErrorActionPreference = "Stop"
$existing = Get-NetTCPConnection -LocalPort $LocalPort -State Listen -ErrorAction SilentlyContinue
if ($existing) {
  Write-Host "Port $LocalPort already has a listener; opening http://localhost:$LocalPort"
  Start-Process "http://localhost:$LocalPort"
  exit 0
}

Write-Host "Opening tunnel http://localhost:$LocalPort -> ${RemoteHost}:8096"
Start-Process -FilePath "ssh" -ArgumentList @(
  "-N",
  "-o", "BatchMode=yes",
  "-o", "ExitOnForwardFailure=yes",
  "-o", "ServerAliveInterval=30",
  "-L", "127.0.0.1:${LocalPort}:127.0.0.1:8096",
  $RemoteHost
)
Start-Sleep -Seconds 3
Start-Process "http://localhost:$LocalPort"
