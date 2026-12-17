@echo off
chcp 65001 >nul
cd /d "%~dp0"
title PhiTutor - Mo link web cong khai cho nhom (Tu dong chong 502)

echo ========================================================
echo   PHITUTOR - KHOI DONG MAY CHU VA TAO LINK NHOM
echo ========================================================
echo.

set "TUNNEL_MODE=auto"
if /I "%~1"=="cloudflare" set "TUNNEL_MODE=cloudflare"
if /I "%~1"=="serveo" set "TUNNEL_MODE=serveo"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tunnel_supervisor.ps1" -Mode "%TUNNEL_MODE%"

echo.
echo Ket noi da dong.
pause
