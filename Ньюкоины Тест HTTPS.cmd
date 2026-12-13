@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title Newcoins Test HTTPS (18539 / 18541)
set "NEWCOINS_PREPARE="
set "NEWCOINS_IP="
if /i "%~1"=="--prepare" (
  set "NEWCOINS_PREPARE=1"
) else if not "%~1"=="" (
  set "NEWCOINS_IP=%~1"
)
set "NEWCOINS_PORT=18539"
set "NEWCOINS_PHONE_PORT=18541"
set "NEWCOINS_ISOLATED=1"
set "NEWCOINS_DATA_DIR=%LOCALAPPDATA%\Newcoins\test-antigravity"
if not defined NEWCOINS_OAUTH_FILE if not exist "%~dp0app\oauth.local.json" if exist "%~dp0..\app\oauth.local.json" set "NEWCOINS_OAUTH_FILE=%~dp0..\app\oauth.local.json"
where node.exe >nul 2>&1 || (echo Install Node.js 20 or newer first. & pause & exit /b 1)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; if($env:NEWCOINS_IP){$ip=$env:NEWCOINS_IP}else{$ips=@(Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq 'Private' } | ForEach-Object { $idx=$_.InterfaceIndex; if([int](Get-NetAdapter -InterfaceIndex $idx).NdisPhysicalMedium -eq 9){Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 | Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)' } | Select-Object -ExpandProperty IPAddress} }); if($ips.Count -ne 1){Write-Host 'Connect to exactly one trusted private Wi-Fi network or pass IPv4 as first argument.'; exit 1}; $ip=$ips[0]}; $dir=Join-Path $env:LOCALAPPDATA ('Newcoins\https-test\'+$ip); $py=Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'; if(!(Test-Path -LiteralPath $py)){$py=Join-Path $env:LOCALAPPDATA 'Newcoins\runtime-4\Scripts\python.exe'}; & $py -X utf8 -B app/local_cert.py $ip $dir; if($LASTEXITCODE){Write-Host 'Check Python and cryptography.';exit 1}; if($env:NEWCOINS_PREPARE){exit 0}; node.exe server.js --https $ip $dir; exit $LASTEXITCODE"
if errorlevel 1 (
  if defined NEWCOINS_PREPARE exit /b 1
  pause
)
