@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "PORT=8000"
set "PHITUTOR_NO_RELOADER=1"
set "PYTHONIOENCODING=utf-8"
set "SERVER_ONLY=0"
if /I "%~1"=="--server-only" set "SERVER_ONLY=1"

if not exist "storage" mkdir "storage"

set "PY_EXE="
set "PY_PREFIX_ARG="
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
) else (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PY_EXE set "PY_EXE=%%P"
    )
)
if not defined PY_EXE (
    where py >nul 2>&1
    if %errorlevel%==0 (
        set "PY_EXE=py"
        set "PY_PREFIX_ARG=-3"
    )
)

if not defined PY_EXE (
    echo [LOI] Khong tim thay Python tren may. Vui long cai Python 3 roi thu lai.
    if "%SERVER_ONLY%"=="0" pause
    exit /b 1
)

powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel%==0 goto open_app

echo Dang khoi dong may chu PhiTutor o cong 8000...
powershell -NoProfile -Command ^
  "$ProgressPreference='SilentlyContinue';" ^
  "$env:PORT='8000'; $env:PHITUTOR_NO_RELOADER='1'; $env:PYTHONIOENCODING='utf-8';" ^
  "$argList = @(); if ('%PY_PREFIX_ARG%' -ne '') { $argList += '%PY_PREFIX_ARG%' }; $argList += @('-u', 'app.py');" ^
  "$proc = Start-Process -FilePath '%PY_EXE%' -ArgumentList $argList -WorkingDirectory '%~dp0' -WindowStyle Hidden -PassThru -RedirectStandardOutput '%~dp0storage\phitutor_server.log' -RedirectStandardError '%~dp0storage\phitutor_server_err.log';" ^
  "$ready = $false;" ^
  "for ($i = 0; $i -lt 120; $i++) {" ^
  "  if ($proc.HasExited) { break }" ^
  "  try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { $ready = $true; break } } catch {};" ^
  "  Start-Sleep -Milliseconds 500" ^
  "};" ^
  "if (-not $ready) { exit 1 } else { exit 0 }"

if %errorlevel% neq 0 (
    echo.
    echo [LOI] May chu PhiTutor chua san sang hoac da dung dot ngot.
    if exist "storage\phitutor_server_err.log" (
        echo --- Chi tiet loi gan nhat ---
        powershell -NoProfile -Command "Get-Content 'storage\phitutor_server_err.log' -Tail 20"
    )
    if "%SERVER_ONLY%"=="0" pause
    exit /b 1
)

:open_app
if "%SERVER_ONLY%"=="1" exit /b 0

set "APP_URL=http://127.0.0.1:8000"

where msedge >nul 2>&1
if %errorlevel%==0 (
    start "" msedge --app=%APP_URL%
    exit /b 0
)

if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" (
    start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" --app=%APP_URL%
    exit /b 0
)

if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" (
    start "" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" --app=%APP_URL%
    exit /b 0
)

where chrome >nul 2>&1
if %errorlevel%==0 (
    start "" chrome --app=%APP_URL%
    exit /b 0
)

if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" (
    start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" --app=%APP_URL%
    exit /b 0
)

if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" (
    start "" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" --app=%APP_URL%
    exit /b 0
)

if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" (
    start "" "%LocalAppData%\Google\Chrome\Application\chrome.exe" --app=%APP_URL%
    exit /b 0
)

start "" %APP_URL%
exit /b 0
