@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "PORT=8000"
set "PHITUTOR_NO_RELOADER=1"
set "PYTHONIOENCODING=utf-8"

if not exist "storage" mkdir "storage"

set "PY_BIN=python"
if exist ".venv\Scripts\python.exe" (
    set "PY_BIN=%~dp0.venv\Scripts\python.exe"
)

powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "$env:PORT='8000'; $env:PHITUTOR_NO_RELOADER='1'; $env:PYTHONIOENCODING='utf-8'; Start-Process -FilePath '%PY_BIN%' -ArgumentList 'app.py' -WorkingDirectory '%~dp0' -WindowStyle Hidden -RedirectStandardOutput '%~dp0storage\phitutor_server.log' -RedirectStandardError '%~dp0storage\phitutor_server_err.log'"
)

powershell -NoProfile -Command "$ready = $false; for ($i = 0; $i -lt 50; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/api/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { $ready = $true; break } } catch {}; Start-Sleep -Milliseconds 400 }; if (-not $ready) { exit 1 }"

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
