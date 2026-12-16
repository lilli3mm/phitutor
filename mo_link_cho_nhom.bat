@echo off
chcp 65001 >nul
cd /d "%~dp0"
title PhiTutor - Mo link web cong khai cho nhom

echo ========================================================
echo   PHITUTOR - KHOI DONG TRANG WEB VA TAO LINK CONG KHAI
echo ========================================================
echo.

:: 1. Kiem tra may chu PhiTutor tren cong 8000
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/api/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel% neq 0 (
    echo [1/3] Dang bat may chu PhiTutor tren may...
    start "PhiTutor Server" /min cmd /k "cd /d "%~dp0" && python -u app.py"
    set /a tries=0
    :wait_server
    set /a tries+=1
    timeout /t 2 /nobreak >nul
    powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/api/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
    if %errorlevel% equ 0 goto server_ready
    if %tries% lss 15 goto wait_server
    echo [LOI] Khong bat duoc may chu PhiTutor o cong 8000. Vui long kiem tra Python.
    pause
    exit /b 1
) else (
    echo [1/3] May chu PhiTutor dang chay san o cong 8000.
)

:server_ready
echo [2/3] May chu PhiTutor da san sang!
echo.

:: 2. Tim cloudflared
set "CF_EXE="
where cloudflared >nul 2>nul
if %errorlevel% equ 0 (
    set "CF_EXE=cloudflared"
) else if exist "%~dp0scratch\cloudflared.exe" (
    set "CF_EXE=%~dp0scratch\cloudflared.exe"
)

if "%CF_EXE%"=="" (
    echo [2/3] Chua thay cloudflared, dang thu tai ban chay truc tiep...
    if not exist "%~dp0scratch" mkdir "%~dp0scratch"
    powershell -NoProfile -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' -OutFile '%~dp0scratch\cloudflared.exe' -UseBasicParsing } catch { exit 1 }"
    if exist "%~dp0scratch\cloudflared.exe" (
        set "CF_EXE=%~dp0scratch\cloudflared.exe"
    )
)

if not "%CF_EXE%"=="" (
    echo [3/3] Dang tao link cong khai qua Cloudflare...
    echo Hay copy duong link https://....trycloudflare.com ben duoi de gui cho nhom!
    echo LUU Y: Giu nguyen cua so nay va may tinh mo trong suot thoi gian nhom test.
    echo --------------------------------------------------------
    "%CF_EXE%" tunnel --url http://127.0.0.1:8000
    goto end_tunnel
)

echo [3/3] Khong dung duoc Cloudflare, dang chuyen sang kenh du phong nhanh...
echo Hay copy duong link https://... ben duoi de gui cho nhom!
echo LUU Y: Giu nguyen cua so nay va may tinh mo trong suot thoi gian nhom test.
echo --------------------------------------------------------
if exist "%~dp0scratch\serveo_key" (
    ssh -i "%~dp0scratch\serveo_key" -o IdentitiesOnly=yes -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -R 80:127.0.0.1:8000 serveo.net
) else (
    ssh -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -R 80:127.0.0.1:8000 serveo.net
)
if %errorlevel% neq 0 (
    ssh -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -R 80:127.0.0.1:8000 nokey@localhost.run
)

:end_tunnel
echo.
echo Ket noi da dong.
pause
