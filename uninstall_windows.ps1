# DOMA - uninstaller (called from Settings > Apps, or run it directly)
# Your projects, PDFs and ND2 files are NOT touched.
param([switch]$Quiet)

$AppName = "DOMA"
$AppId   = "DOMA"
$Dest    = Join-Path $env:LOCALAPPDATA "Programs\$AppName"

# run from a temporary copy so the install folder itself can be deleted
if ($MyInvocation.MyCommand.Path -like "$Dest*") {
    $tmp = Join-Path $env:TEMP "nd2fb_uninstall.ps1"
    Copy-Item $MyInvocation.MyCommand.Path $tmp -Force
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$tmp`""
    if ($Quiet) { $argList += " -Quiet" }
    Start-Process powershell.exe -ArgumentList $argList
    exit 0
}

if (-not $Quiet) {
    Add-Type -AssemblyName System.Windows.Forms
    $r = [System.Windows.Forms.MessageBox]::Show(
        "Uninstall $AppName?`n`nYour projects, PDFs and ND2 files are not deleted.",
        "Uninstall $AppName", "YesNo", "Question")
    if ($r -ne "Yes") { exit 0 }
}

Get-Process -Name $AppName -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 800

Remove-Item (Join-Path ([Environment]::GetFolderPath("Programs")) "$AppName.lnk") -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk") -Force -ErrorAction SilentlyContinue
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppId" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item "HKCU:\Software\Classes\$AppId.project" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item "HKCU:\Software\Classes\.doma" -Recurse -Force -ErrorAction SilentlyContinue
foreach ($ext in @(".nd2", ".lif", ".czi", ".tif", ".tiff")) {
    Remove-Item "HKCU:\Software\Classes\$AppId$ext" -Recurse -Force -ErrorAction SilentlyContinue
    Remove-ItemProperty -Path "HKCU:\Software\Classes\$ext\OpenWithProgids" -Name "$AppId$ext" -Force -ErrorAction SilentlyContinue
}
Remove-Item "HKCU:\Software\Classes\Applications\$AppName.exe" -Recurse -Force -ErrorAction SilentlyContinue
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\DirectX\UserGpuPreferences" -Name (Join-Path $Dest "$AppName.exe") -Force -ErrorAction SilentlyContinue
Remove-Item $Dest -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $env:LOCALAPPDATA "DOMA\build") -Recurse -Force -ErrorAction SilentlyContinue

# the private Python the installer set up for DOMA (only if it did so)
$privSetup = Join-Path $env:LOCALAPPDATA "DOMA\python-setup.exe"
if (Test-Path $privSetup) {
    try { Start-Process -FilePath $privSetup -ArgumentList "/uninstall", "/quiet" -Wait -ErrorAction Stop } catch { }
    Remove-Item $privSetup -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $env:LOCALAPPDATA "DOMA\python") -Recurse -Force -ErrorAction SilentlyContinue
}

if (-not $Quiet) {
    [System.Windows.Forms.MessageBox]::Show("$AppName was removed.", "Uninstall", "OK", "Information") | Out-Null
}
