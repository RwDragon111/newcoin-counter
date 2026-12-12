@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title Newcoins HTTPS
set "NEWCOINS_PREPARE="
if /i "%~1"=="--prepare" set "NEWCOINS_PREPARE=1"
where node.exe >nul 2>&1 || (echo Install Node.js 20 or newer first. & pause & exit /b 1)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $ips=@(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Private' } | ForEach-Object { $idx=$_.InterfaceIndex; if([int](Get-NetAdapter -InterfaceIndex $idx).NdisPhysicalMedium -eq 9){Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 | Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)' } | Select-Object -ExpandProperty IPAddress} }); if($ips.Count -ne 1){Write-Host 'Connect to exactly one trusted private Wi-Fi network.'; exit 1}; $dir=Join-Path $env:LOCALAPPDATA ('Newcoins\https\'+$ips[0]); $py=Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'; if(!(Test-Path -LiteralPath $py)){$py=Join-Path $env:LOCALAPPDATA 'Newcoins\runtime-4\Scripts\python.exe'}; & $py -X utf8 -B app/local_cert.py $ips[0] $dir; if($LASTEXITCODE){Write-Host 'Check Python and cryptography.';exit 1}; if($env:NEWCOINS_PREPARE){exit 0}; node.exe server.js --https $ips[0] $dir; exit $LASTEXITCODE"
if errorlevel 1 (
  if defined NEWCOINS_PREPARE exit /b 1
  pause
)
