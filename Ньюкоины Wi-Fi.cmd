@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title Newcoins Wi-Fi
where node.exe >nul 2>&1 || (echo Install Node.js 20 or newer first. & pause & exit /b 1)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $ips=@(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Private' } | ForEach-Object { $idx=$_.InterfaceIndex; if([int](Get-NetAdapter -InterfaceIndex $idx).NdisPhysicalMedium -eq 9){Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 | Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)' } | Select-Object -ExpandProperty IPAddress} }); if($ips.Count -ne 1){Write-Host 'Connect to exactly one trusted private Wi-Fi network.'; exit 1}; node.exe server.js --lan $ips[0]; exit $LASTEXITCODE"
if errorlevel 1 pause
