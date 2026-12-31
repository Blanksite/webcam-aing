<#
.SYNOPSIS
    Install driver DirectShow UnityCapture dengan nama kamera custom "Webcam Aing".
.DESCRIPTION
    Mengunduh filter resmi UnityCapture (schellingb/UnityCapture) ke folder drivers\unitycapture
    lalu mendaftarkannya lewat regsvr32 dengan FriendlyName "Webcam Aing".
    Memerlukan izin Administrator (UAC Windows).
#>
param(
    [string]$CameraName = "Webcam Aing"
)

$ErrorActionPreference = "Stop"

# Minta elevasi Administrator (UAC resmi Windows) jika belum dijalankan sebagai Admin
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Write-Host "Meminta izin Administrator (UAC) untuk mendaftarkan driver Virtual Camera '$CameraName'..." -ForegroundColor Cyan
    Start-Process powershell.exe -Verb RunAs -ArgumentList @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", "`"$PSCommandPath`"",
        "-CameraName", "`"$CameraName`""
    )
    exit 0
}

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$DriverDir = Join-Path $ProjectRoot "drivers\unitycapture"
$Dll64 = Join-Path $DriverDir "UnityCaptureFilter64.dll"
$Dll32 = Join-Path $DriverDir "UnityCaptureFilter32.dll"

New-Item -ItemType Directory -Force -Path $DriverDir | Out-Null

if (-not (Test-Path $Dll64) -or -not (Test-Path $Dll32)) {
    Write-Host "[1/3] Mengunduh UnityCapture resmi dari GitHub (schellingb/UnityCapture)..." -ForegroundColor Cyan
    $ZipPath = Join-Path $env:TEMP "UnityCapture-master.zip"
    $ExtractDir = Join-Path $env:TEMP "UnityCapture-extract"
    if (Test-Path $ExtractDir) { Remove-Item -Recurse -Force $ExtractDir }

    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri "https://github.com/schellingb/UnityCapture/archive/refs/heads/master.zip" -OutFile $ZipPath
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force

    $InstallSrc = Join-Path $ExtractDir "UnityCapture-master\Install"
    Copy-Item (Join-Path $InstallSrc "UnityCaptureFilter64.dll") $Dll64 -Force
    Copy-Item (Join-Path $InstallSrc "UnityCaptureFilter32.dll") $Dll32 -Force
    Remove-Item $ZipPath -Force -ErrorAction SilentlyContinue
    Remove-Item $ExtractDir -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "[2/3] Mendaftarkan filter DirectShow dengan nama '$CameraName'..." -ForegroundColor Cyan
$RegArg = "/i:UnityCaptureName=$CameraName"

$p64 = Start-Process -FilePath "$env:SystemRoot\System32\regsvr32.exe" -ArgumentList "/s", "`"$RegArg`"", "`"$Dll64`"" -Wait -PassThru
if ($p64.ExitCode -ne 0) {
    throw "regsvr32 64-bit gagal dengan exit code $($p64.ExitCode)"
}

$SysWowReg = "$env:SystemRoot\SysWOW64\regsvr32.exe"
if (Test-Path $SysWowReg) {
    $p32 = Start-Process -FilePath $SysWowReg -ArgumentList "/s", "`"$RegArg`"", "`"$Dll32`"" -Wait -PassThru
    if ($p32.ExitCode -ne 0) {
        Write-Warning "regsvr32 32-bit mengembalikan exit code $($p32.ExitCode) (aplikasi 64-bit tetap berjalan)."
    }
}

Write-Host "[3/3] Memverifikasi registrasi kamera di Windows..." -ForegroundColor Cyan
$Found = Get-ItemProperty "HKLM:\SOFTWARE\Classes\CLSID\{860BB310-5D01-11d0-BD3B-00A0C911CE86}\Instance\*" -ErrorAction SilentlyContinue |
    Where-Object { $_.FriendlyName -eq $CameraName }

if ($Found) {
    Write-Host ""
    Write-Host "BERHASIL! Virtual Camera '$CameraName' sudah terdaftar di Windows." -ForegroundColor Green
    Write-Host "Catatan: Jangan hapus folder '$DriverDir' selama driver masih dipakai." -ForegroundColor Yellow
    Write-Host "Restart Webcam Aing (dan Zoom/Meet/Discord) untuk memakai kamera '$CameraName'." -ForegroundColor Green
} else {
    Write-Warning "Registrasi selesai, namun nama '$CameraName' belum terlihat di registry 64-bit."
}

Write-Host ""
Write-Host "Info Audio (Opsional): Jika ingin mikrofon HP muncul sebagai Virtual Mic di Zoom/Meet," -ForegroundColor DarkCyan
Write-Host "install VB-Audio Virtual Cable dari: https://vb-audio.com/Cable/" -ForegroundColor DarkCyan
Write-Host ""
Read-Host "Tekan Enter untuk menutup jendela ini"
