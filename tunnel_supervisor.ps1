param(
    [ValidateSet("auto", "cloudflare", "serveo")]
    [string]$Mode = "auto",
    [switch]$Background
)

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$RootDir = $PSScriptRoot
Set-Location $RootDir

$StorageDir = Join-Path $RootDir "storage"
$ScratchDir = Join-Path $RootDir "scratch"
New-Item -ItemType Directory -Force -Path $StorageDir, $ScratchDir | Out-Null

$ServerOutLog = Join-Path $StorageDir "phitutor_server.log"
$ServerErrLog = Join-Path $StorageDir "phitutor_server_err.log"
$CfLog = Join-Path $StorageDir "cloudflared_live.log"
$ServeoLog = Join-Path $StorageDir "serveo_live.log"
$SupervisorLog = Join-Path $StorageDir "tunnel_supervisor.log"
$ActiveUrlFile = Join-Path $StorageDir "active_public_url.txt"
$LocalHealthUrl = "http://127.0.0.1:8000/api/health"

function Write-SupLog([string]$Msg, [string]$Color = "Gray") {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Msg
    try { Add-Content -Path $SupervisorLog -Value $line -Encoding UTF8 } catch {}
    if (-not $Background) {
        Write-Host $Msg -ForegroundColor $Color
    }
}

$script:SupMutex = $null
$createdNew = $false
try {
    $script:SupMutex = New-Object System.Threading.Mutex($true, "Local\PhiTutorTunnelSupervisor", [ref]$createdNew)
} catch {
    $createdNew = $true
}
if (-not $createdNew) {
    if (-not $Background) {
        Write-Host "PhiTutor Tunnel Supervisor dang chay ngam san roi!" -ForegroundColor Green
        if (Test-Path $ActiveUrlFile) {
            $curUrl = (Get-Content $ActiveUrlFile -Raw -ErrorAction SilentlyContinue).Trim()
            if ($curUrl) {
                try { Set-Clipboard -Value $curUrl } catch {}
                Write-Host "Link cong khai hien tai (da copy vao Clipboard): $curUrl" -ForegroundColor Cyan
            }
        }
    }
    exit 0
}

# Prevent system sleep while tunnel window is active
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class PhiSleepGuard {
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint SetThreadExecutionState(uint esFlags);
}
"@ -ErrorAction SilentlyContinue

function Enable-Awake {
    try { [PhiSleepGuard]::SetThreadExecutionState([uint32]"0x80000001") | Out-Null } catch {}
}
function Disable-Awake {
    try { [PhiSleepGuard]::SetThreadExecutionState([uint32]"0x80000000") | Out-Null } catch {}
}

function Find-Python {
    $venvPy = Join-Path $RootDir ".venv\Scripts\python.exe"
    if (Test-Path $venvPy) {
        return @{ Exe = $venvPy; Prefix = @() }
    }
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        return @{ Exe = $pyCmd.Source; Prefix = @() }
    }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        return @{ Exe = $pyLauncher.Source; Prefix = @("-3") }
    }
    return $null
}

function Test-Url200([string]$Url, [int]$TimeoutSec = 3) {
    try {
        $resp = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec $TimeoutSec
        return ($resp.StatusCode -eq 200)
    } catch {
        return $false
    }
}

$script:ServerProc = $null
function Ensure-LocalServer {
    if (Test-Url200 -Url $LocalHealthUrl -TimeoutSec 2) {
        return $true
    }

    $py = Find-Python
    if (-not $py) {
        Write-Host "[LOI] Khong tim thay Python 3 tren may." -ForegroundColor Red
        return $false
    }

    Write-Host "[May chu] Dang khoi dong app.py tren cong 8000..." -ForegroundColor Yellow
    $env:PORT = "8000"
    $env:PHITUTOR_NO_RELOADER = "1"
    $env:PYTHONIOENCODING = "utf-8"

    $args = @()
    if ($py.Prefix.Count -gt 0) { $args += $py.Prefix }
    $args += @("-u", "app.py")

    $script:ServerProc = Start-Process -FilePath $py.Exe -ArgumentList $args -WorkingDirectory $RootDir -WindowStyle Hidden -PassThru -RedirectStandardOutput $ServerOutLog -RedirectStandardError $ServerErrLog

    for ($i = 0; $i -lt 120; $i++) {
        if ($script:ServerProc -and $script:ServerProc.HasExited) {
            Write-Host "[LOI] app.py bi thoat som. Xem log tai $ServerErrLog" -ForegroundColor Red
            if (Test-Path $ServerErrLog) {
                Get-Content $ServerErrLog -Tail 15 | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkRed }
            }
            return $false
        }
        if (Test-Url200 -Url $LocalHealthUrl -TimeoutSec 2) {
            Write-Host "[May chu] PhiTutor da san sang o http://127.0.0.1:8000" -ForegroundColor Green
            return $true
        }
        Start-Sleep -Milliseconds 500
    }
    Write-Host "[LOI] Qua thoi gian cho may chu o cong 8000." -ForegroundColor Red
    return $false
}

function Find-Cloudflared {
    $cf = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cf) { return $cf.Source }
    $localCf = Join-Path $ScratchDir "cloudflared.exe"
    if (Test-Path $localCf) { return $localCf }

    Write-Host "[Tunnel] Chua co cloudflared, dang tai ban moi nhat..." -ForegroundColor Yellow
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" -OutFile $localCf -UseBasicParsing -TimeoutSec 60
        if (Test-Path $localCf) { return $localCf }
    } catch {}
    return $null
}

function Choose-TunnelMode([string]$Requested) {
    if ($Requested -ne "auto") { return $Requested }
    if ($Background) { return "serveo" }
    Write-Host ""
    Write-Host "Chon kenh tao link cong khai (tu chon [1] sau 5 giay):" -ForegroundColor Cyan
    Write-Host "  [1] Serveo Tunnel - Giu link cu co dinh (vd: cortex.serveousercontent.com) [Mac dinh]"
    Write-Host "  [2] Cloudflare Tunnel - Tao link moi (trycloudflare.com)"
    Write-Host -NoNewline "Lua chon cua ban [1/2]: "

    $deadline = (Get-Date).AddSeconds(5)
    while ((Get-Date) -lt $deadline) {
        try {
            if ([Console]::KeyAvailable) {
                $k = [Console]::ReadKey($true)
                if ($k.KeyChar -eq '2') {
                    Write-Host "2"
                    return "cloudflare"
                }
                if ($k.KeyChar -eq '1' -or $k.Key -eq 'Enter') {
                    Write-Host "1"
                    return "serveo"
                }
            }
        } catch {
            break
        }
        Start-Sleep -Milliseconds 120
    }
    Write-Host "1 (Mac dinh: Serveo)"
    return "serveo"
}

function Publish-ActiveUrl([string]$Url) {
    try { Set-Content -Path $ActiveUrlFile -Value $Url -Encoding UTF8 } catch {}
    Write-SupLog "Link cong khai san sang: $Url" "Green"
    if ($Background) { return }
    try { Set-Clipboard -Value $Url } catch {}
    Write-Host ""
    Write-Host "========================================================" -ForegroundColor Green
    Write-Host "  LINK CONG KHAI DA SAN SANG (DA COPY VAO CLIPBOARD):" -ForegroundColor Green
    Write-Host "  $Url" -ForegroundColor White
    Write-Host "========================================================" -ForegroundColor Green
    Write-Host "  * Luu vao: storage\active_public_url.txt" -ForegroundColor DarkGray
    Write-Host "  * Giu cua so nay mo va may tinh bat trong luc nhom test." -ForegroundColor DarkGray
    Write-Host "  * Nhan Ctrl+C de dung." -ForegroundColor DarkGray
    Write-Host ""
}

function Stop-ProcSafe($Proc) {
    if ($Proc -and -not $Proc.HasExited) {
        try { $Proc.Kill() } catch {}
        try { $Proc.WaitForExit(3000) | Out-Null } catch {}
    }
}

function Run-CloudflareLoop([string]$CfExe) {
    $useHttp2 = $false
    $attempt = 0
    while ($true) {
        $attempt++
        if (-not (Ensure-LocalServer)) {
            Start-Sleep -Seconds 5
            continue
        }

        if (Test-Path $CfLog) { Remove-Item $CfLog -Force -ErrorAction SilentlyContinue }
        $protoArgs = @("tunnel", "--url", "http://127.0.0.1:8000", "--no-autoupdate", "--logfile", $CfLog)
        if ($useHttp2) {
            $protoArgs += @("--protocol", "http2")
            Write-Host "[Cloudflare #$attempt] Dang mo kenh (HTTP/2)..." -ForegroundColor Cyan
        } else {
            Write-Host "[Cloudflare #$attempt] Dang mo kenh..." -ForegroundColor Cyan
        }

        $cfProc = Start-Process -FilePath $CfExe -ArgumentList $protoArgs -WorkingDirectory $RootDir -WindowStyle Hidden -PassThru
        $publicUrl = $null
        $urlWaitStart = Get-Date
        while (-not $cfProc.HasExited -and ((Get-Date) - $urlWaitStart).TotalSeconds -lt 25) {
            if (Test-Path $CfLog) {
                $raw = Get-Content $CfLog -Raw -ErrorAction SilentlyContinue
                if ($raw -match 'https://[a-z0-9-]+\.trycloudflare\.com') {
                    $publicUrl = $Matches[0]
                    break
                }
            }
            Start-Sleep -Milliseconds 500
        }

        if (-not $publicUrl) {
            Write-Host "[Canh bao] Chua lay duoc link Cloudflare, chuyen giao thuc va thu lai..." -ForegroundColor Yellow
            Stop-ProcSafe $cfProc
            $useHttp2 = -not $useHttp2
            Start-Sleep -Seconds 2
            continue
        }

        $verified = $false
        for ($v = 0; $v -lt 10; $v++) {
            if (Test-Url200 -Url "$publicUrl/api/health" -TimeoutSec 4) {
                $verified = $true
                break
            }
            Start-Sleep -Seconds 2
        }

        if ($verified) {
            Publish-ActiveUrl $publicUrl
        } else {
            Write-Host "[Canh bao] Da tao link $publicUrl (dang cho DNS cap nhat...)" -ForegroundColor Yellow
            Publish-ActiveUrl $publicUrl
        }

        $localFailCount = 0
        $publicFailCount = 0
        $lastPublicCheck = Get-Date
        while (-not $cfProc.HasExited) {
            Start-Sleep -Seconds 5
            if (Test-Url200 -Url $LocalHealthUrl -TimeoutSec 2) {
                $localFailCount = 0
            } else {
                $localFailCount++
                if ($localFailCount -ge 2) {
                    Write-Host "[Watchdog] May chu noi bo ngung phan hoi, dang tu bat lai app.py..." -ForegroundColor Yellow
                    Ensure-LocalServer | Out-Null
                    $localFailCount = 0
                }
            }

            if (((Get-Date) - $lastPublicCheck).TotalSeconds -ge 40) {
                $lastPublicCheck = Get-Date
                if (Test-Url200 -Url "$publicUrl/api/health" -TimeoutSec 5) {
                    $publicFailCount = 0
                } else {
                    $publicFailCount++
                    Write-Host "[Watchdog] Link cong khai khong phan hoi ($publicFailCount/3)..." -ForegroundColor Yellow
                    if ($publicFailCount -ge 3) {
                        Write-Host "[Watchdog] Khoi dong lai tunnel de tranh loi 502..." -ForegroundColor Yellow
                        break
                    }
                }
            }
        }

        Stop-ProcSafe $cfProc
        Write-Host "[Cloudflare] Kenh da ngat, tu dong ket noi lai sau 3 giay..." -ForegroundColor Yellow
        Start-Sleep -Seconds 3
    }
}

function Run-ServeoLoop {
    $sshCmd = Get-Command ssh -ErrorAction SilentlyContinue
    if (-not $sshCmd) {
        Write-Host "[LOI] Khong tim thay lenh ssh tren Windows." -ForegroundColor Red
        return
    }
    $serveoKey = Join-Path $ScratchDir "serveo_key"
    $attempt = 0
    while ($true) {
        $attempt++
        if (-not (Ensure-LocalServer)) {
            Start-Sleep -Seconds 5
            continue
        }

        if (Test-Path $ServeoLog) { Remove-Item $ServeoLog -Force -ErrorAction SilentlyContinue }
        $sshArgs = @()
        if (Test-Path $serveoKey) {
            $sshArgs += @("-i", $serveoKey, "-o", "IdentitiesOnly=yes")
        }
        $sshArgs += @(
            "-o", "StrictHostKeyChecking=no",
            "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=3",
            "-o", "ExitOnForwardFailure=yes",
            "-o", "TCPKeepAlive=yes",
            "-R", "80:127.0.0.1:8000",
            "serveo.net"
        )

        Write-Host "[Serveo #$attempt] Dang mo kenh SSH toi serveo.net..." -ForegroundColor Cyan
        $sshErrLog = Join-Path $StorageDir "serveo_err.log"
        $sshProc = Start-Process -FilePath $sshCmd.Source -ArgumentList $sshArgs -WorkingDirectory $RootDir -WindowStyle Hidden -PassThru -RedirectStandardOutput $ServeoLog -RedirectStandardError $sshErrLog

        $publicUrl = $null
        $waitStart = Get-Date
        while (-not $sshProc.HasExited -and ((Get-Date) - $waitStart).TotalSeconds -lt 25) {
            $combined = ""
            if (Test-Path $ServeoLog) { $combined += (Get-Content $ServeoLog -Raw -ErrorAction SilentlyContinue) + "`n" }
            if (Test-Path $sshErrLog) { $combined += (Get-Content $sshErrLog -Raw -ErrorAction SilentlyContinue) }
            if ($combined -match 'https://[a-z0-9-]+\.(?:serveousercontent\.com|serveo\.net)') {
                $publicUrl = $Matches[0]
                break
            }
            Start-Sleep -Milliseconds 500
        }

        if (-not $publicUrl) {
            Write-Host "[Canh bao] Serveo chua cap duoc link (co the dang qua tai). Thu lai sau 4 giay..." -ForegroundColor Yellow
            Stop-ProcSafe $sshProc
            Start-Sleep -Seconds 4
            continue
        }

        $verified = $false
        for ($v = 0; $v -lt 8; $v++) {
            if (Test-Url200 -Url "$publicUrl/api/health" -TimeoutSec 5) {
                $verified = $true
                break
            }
            Start-Sleep -Seconds 2
        }

        if (-not $verified) {
            Write-Host "[Watchdog] Link Serveo $publicUrl dang tra ve 502/khong phan hoi, dang tao lai..." -ForegroundColor Yellow
            Stop-ProcSafe $sshProc
            Start-Sleep -Seconds 3
            continue
        }

        Publish-ActiveUrl $publicUrl

        $localFailCount = 0
        $publicFailCount = 0
        $lastPublicCheck = Get-Date
        while (-not $sshProc.HasExited) {
            Start-Sleep -Seconds 5
            if (Test-Url200 -Url $LocalHealthUrl -TimeoutSec 2) {
                $localFailCount = 0
            } else {
                $localFailCount++
                if ($localFailCount -ge 2) {
                    Write-Host "[Watchdog] May chu noi bo ngung phan hoi, dang tu bat lai app.py..." -ForegroundColor Yellow
                    Ensure-LocalServer | Out-Null
                    $localFailCount = 0
                }
            }

            if (((Get-Date) - $lastPublicCheck).TotalSeconds -ge 30) {
                $lastPublicCheck = Get-Date
                if (Test-Url200 -Url "$publicUrl/api/health" -TimeoutSec 5) {
                    $publicFailCount = 0
                } else {
                    $publicFailCount++
                    Write-Host "[Watchdog] Serveo khong phan hoi/502 ($publicFailCount/2)..." -ForegroundColor Yellow
                    if ($publicFailCount -ge 2) {
                        Write-Host "[Watchdog] Tu dong khoi dong lai SSH Serveo de xoa loi 502..." -ForegroundColor Yellow
                        break
                    }
                }
            }
        }

        Stop-ProcSafe $sshProc
        Write-Host "[Serveo] Ket noi da ngat, tu dong noi lai sau 3 giay..." -ForegroundColor Yellow
        Start-Sleep -Seconds 3
    }
}

try {
    Enable-Awake
    Write-SupLog "Khoi dong PhiTutor Tunnel Supervisor (Mode=$Mode, Background=$Background)..." "Cyan"
    while (-not (Ensure-LocalServer)) {
        if (-not $Background) {
            Read-Host "Nhan Enter de dong"
            exit 1
        }
        Write-SupLog "May chu noi bo chua san sang, thu lai sau 5 giay..." "Yellow"
        Start-Sleep -Seconds 5
    }

    $selected = Choose-TunnelMode -Requested $Mode
    if ($selected -eq "serveo") {
        Run-ServeoLoop
    } else {
        $cfExe = Find-Cloudflared
        if ($cfExe) {
            Run-CloudflareLoop -CfExe $cfExe
        } else {
            Write-SupLog "[Canh bao] Khong tai duoc cloudflared, chuyen sang Serveo..." "Yellow"
            Run-ServeoLoop
        }
    }
} finally {
    Disable-Awake
    if ($script:SupMutex) {
        try { $script:SupMutex.ReleaseMutex() } catch {}
        try { $script:SupMutex.Dispose() } catch {}
    }
}
