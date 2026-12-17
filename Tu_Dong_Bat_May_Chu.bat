@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title PhiTutor - Tu dong bat App va Web khi mo Windows

echo ========================================================
echo   PHITUTOR - TU DONG KHOI DONG CUNG WINDOWS
echo ========================================================
echo.
echo Che do nay giup ban chi can mo may Windows la CA:
echo   - Ung dung PhiTutor (http://127.0.0.1:8000)
echo   - Duong link web cong khai Serveo (https://cortex.serveousercontent.com)
echo tu dong chay ngam san sang, khong can bam chay thu cong.
echo.
echo   [1] BAT tu dong khoi dong ca App + Link Web Serveo khi mo Windows
echo   [2] TAT che do tu dong khoi dong
echo   [3] Tao lai loi tat PhiTutor.lnk tren man hinh Desktop
echo.
set /p "CH=Chon (1/2/3): "

if "%CH%"=="1" (
    powershell -NoProfile -Command "$st = [Environment]::GetFolderPath('Startup'); $lnk = Join-Path $st 'PhiTutor_AutoStart.lnk'; $ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut($lnk); $s.TargetPath = 'powershell.exe'; $s.Arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File \"%~dp0tunnel_supervisor.ps1\" -Mode serveo -Background'; $s.WorkingDirectory = '%~dp0'; $s.WindowStyle = 7; $s.Description = 'Tu dong bat may chu PhiTutor va link Serveo'; $s.Save(); Write-Host 'Da BAT tu dong khoi dong tai:' $lnk"
    echo Dang kich hoat chay ngam ngay bay gio...
    start "" /min powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0tunnel_supervisor.ps1" -Mode serveo -Background
    echo [OK] Da bat tu dong khoi dong! Sau nay moi lan mo may Windows, ca App va Link Web se tu chay ngam.
    pause
    exit /b 0
)

if "%CH%"=="2" (
    powershell -NoProfile -Command "$st = [Environment]::GetFolderPath('Startup'); $lnk = Join-Path $st 'PhiTutor_AutoStart.lnk'; if (Test-Path $lnk) { Remove-Item $lnk -Force; Write-Host 'Da TAT tu dong khoi dong.' } else { Write-Host 'Hien khong bat che do tu dong khoi dong.' }"
    pause
    exit /b 0
)

if "%CH%"=="3" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1" -CopyToDesktop
    pause
    exit /b 0
)

echo Khong co thay doi nao.
pause
exit /b 0
