<#
.SYNOPSIS
    Unregister driver DirectShow UnityCapture ("Webcam Aing") dari Windows.
#>
$ErrorActionPreference = "Stop"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", "`"$PSCommandPath`""
    )
    exit 0
}

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$DriverDir = Join-Path $ProjectRoot "drivers\unitycapture"
$Dll64 = Join-Path $DriverDir "UnityCaptureFilter64.dll"
$Dll32 = Join-Path $DriverDir "UnityCaptureFilter32.dll"

if (Test-Path $Dll64) {
    Start-Process -FilePath "$env:SystemRoot\System32\regsvr32.exe" -ArgumentList "/u", "/s", "`"$Dll64`"" -Wait
}
$SysWowReg = "$env:SystemRoot\SysWOW64\regsvr32.exe"
if ((Test-Path $SysWowReg) -and (Test-Path $Dll32)) {
    Start-Process -FilePath $SysWowReg -ArgumentList "/u", "/s", "`"$Dll32`"" -Wait
}

Write-Host "Driver Virtual Camera 'Webcam Aing' berhasil dihapus dari registrasi Windows." -ForegroundColor Green
Read-Host "Tekan Enter untuk menutup jendela ini"
