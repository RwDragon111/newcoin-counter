@echo off
setlocal
cd /d "%~dp0app" || exit /b 1
set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
if exist "%PY%" (
  "%PY%" -c "import cv2, numpy, google.auth, requests, os, pathlib, importlib.util; assert not (pathlib.Path('oauth.local.json').exists() or os.getenv('NEWCOINS_OAUTH_FILE')) or importlib.util.find_spec('keyring')" >nul 2>&1
  if not errorlevel 1 goto installed
)
if not exist "runtime\win\uv.exe" (
  echo Downloading and verifying uv from PyPI...
  powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $wheel=Join-Path $env:TEMP ([guid]::NewGuid().ToString()+'.zip'); Invoke-WebRequest -UseBasicParsing -Uri 'https://files.pythonhosted.org/packages/08/a0/ab5b1850197bf407d095361b214352e40805441791fed35b891621cb1562/uv-0.9.17-py3-none-win_amd64.whl' -OutFile $wheel; if((Get-FileHash -Algorithm SHA256 -LiteralPath $wheel).Hash -ne '22fcc26755abebdf366becc529b2872a831ce8bb14b36b6a80d443a1d7f84d3b'){throw 'Hash mismatch'}; Add-Type -AssemblyName System.IO.Compression.FileSystem; $archive=[IO.Compression.ZipFile]::OpenRead($wheel); try{$target=[IO.Directory]::CreateDirectory((Join-Path (Get-Location) 'runtime\win')); $item=$archive.Entries | Where-Object Name -eq 'uv.exe'; [IO.Compression.ZipFileExtensions]::ExtractToFile($item,(Join-Path $target.FullName 'uv.exe'))}finally{$archive.Dispose(); Remove-Item -LiteralPath $wheel}"
  if errorlevel 1 goto failed
)
set "ENVROOT=%LocalAppData%\Newcoins\runtime-4"
if not exist "%ENVROOT%\ready" (
  echo Preparing local camera tools. Internet is needed once.
  "runtime\win\uv.exe" venv --python 3.12 --allow-existing "%ENVROOT%" || goto failed
  "runtime\win\uv.exe" pip install --link-mode copy --python "%ENVROOT%\Scripts\python.exe" --only-binary :all: -r requirements.txt || goto failed
  echo ready>"%ENVROOT%\ready"
)
set "PY=%ENVROOT%\Scripts\python.exe"
:installed
"%PY%" -X utf8 counter.py %1
if not errorlevel 1 exit /b 0
:failed
echo Check your connection and try again.
pause
exit /b 1
