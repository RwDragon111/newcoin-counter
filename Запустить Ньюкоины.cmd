@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title Newcoins
pushd "%~dp0" || goto failed
if not exist "app\win_start.mjs" goto failed
echo Ньюкоины: подготовка кассы. При первом запуске нужен интернет.
set "NODE=node.exe"
where node.exe >nul 2>nul || goto portable
node.exe -e "process.exit(Number(process.versions.node.split('.')[0]) >= 20 ? 0 : 1)"
if not errorlevel 1 goto launch
:portable
set "NODE=%LOCALAPPDATA%\Newcoins\node-v24.24.0\node.exe"
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $hash='48d1892809ac34d21aed7b21b3fbf6d6a4273b34a6637215e02f2d8fcefcb38e'; $node=$env:NODE; if(!(Test-Path -LiteralPath $node)){[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($node)) | Out-Null; $temp=$node+[guid]::NewGuid().ToString(); try{$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri 'https://nodejs.org/dist/v24.24.0/win-x64/node.exe' -OutFile $temp; if((Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash -ne $hash){throw 'Node.js checksum mismatch'}; [IO.File]::Move($temp,$node)}finally{[IO.File]::Delete($temp)}}; if((Get-FileHash -LiteralPath $node -Algorithm SHA256).Hash -ne $hash){throw 'Node.js checksum mismatch'}"
if errorlevel 1 goto failed
:launch
"%NODE%" app\win_start.mjs
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo Запуск не завершён. Распакуйте весь архив, проверьте интернет и сообщения выше.
echo Если загрузка Node.js недоступна, установите Node.js LTS с https://nodejs.org/
pause
exit /b 1
