param(
    [switch]$CopyToDesktop
)

$ProjectDir = $PSScriptRoot
$TargetBat = Join-Path $ProjectDir "PhiTutor_App.bat"
$IconPath = Join-Path $ProjectDir "static\logo-phitutor.ico"
$LocalShortcut = Join-Path $ProjectDir "PhiTutor.lnk"

if (-not (Test-Path $TargetBat)) {
    Write-Error "Khong tim thay PhiTutor_App.bat tai $TargetBat"
    exit 1
}

$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($LocalShortcut)
$Shortcut.TargetPath = $TargetBat
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = "PhiTutor - Gia su Vat ly AI (Lớp 6-12)"
$Shortcut.WindowStyle = 7
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = "$IconPath,0"
}
$Shortcut.Save()

Write-Output "Da tao shortcut tai: $LocalShortcut"

if ($CopyToDesktop) {
    $DesktopDir = [Environment]::GetFolderPath("Desktop")
    $DesktopShortcut = Join-Path $DesktopDir "PhiTutor.lnk"
    Copy-Item -Path $LocalShortcut -Destination $DesktopShortcut -Force
    Write-Output "Da sao chep shortcut ra Desktop: $DesktopShortcut"
} else {
    Write-Output "De dua ra man hinh Desktop, hay sao chep file PhiTutor.lnk ra Desktop hoac chay: powershell -ExecutionPolicy Bypass -File create_shortcut.ps1 -CopyToDesktop"
}
