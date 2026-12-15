# DOMA (Dominik's Microscopy Image Analyzer) - Windows installer (per user, no administrator rights needed)
#
# What it does:
#   1. finds Python (3.10 - 3.14, 64-bit) on this computer - or installs a private one from python.org
#   2. creates a private build environment in %LOCALAPPDATA%\DOMA\build
#   3. installs the required packages and builds a standalone program (PyInstaller)
#   4. installs it to %LOCALAPPDATA%\Programs\DOMA
#   5. adds Start menu + desktop shortcuts, an "Open with" entry for .nd2/.lif/.czi/.tif files and an
#      uninstall entry in Settings > Apps
#
# Run it by double-clicking install_windows.bat. Running it again updates the program.

# -Restart: used by DOMA's own update function - no questions, start DOMA when done.
param([switch]$Restart)

# "Continue": warnings that pip / PyInstaller print to stderr must not abort the script;
# every step checks $LASTEXITCODE or uses -ErrorAction Stop explicitly.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"

$AppName    = "DOMA"
$FullName   = "DOMA - Dominik's Microscopy Image Analyzer"
$AppId      = "DOMA"
$Publisher  = "Dominik Liebeck"
$Src        = Split-Path -Parent $MyInvocation.MyCommand.Path
$Work       = Join-Path $env:LOCALAPPDATA "DOMA\build"
$Venv       = Join-Path $Work "venv"
$VenvPy     = Join-Path $Venv "Scripts\python.exe"
$Dest       = Join-Path $env:LOCALAPPDATA "Programs\$AppName"
$Exe        = Join-Path $Dest "$AppName.exe"
$StartMenu  = Join-Path ([Environment]::GetFolderPath("Programs")) "$AppName.lnk"
$Desktop    = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
$UninstKey  = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$AppId"

function Step($n, $text) { Write-Host ""; Write-Host "[$n/7] $text" -ForegroundColor Cyan }
function Fail($text) {
    Write-Host ""
    Write-Host "ERROR: $text" -ForegroundColor Red
    Write-Host ""
    if ($Restart) { Read-Host "Press Enter to close this window" | Out-Null }
    exit 1
}

# ---------------------------------------------------------------- 0. complete folder?
# Everything DOMA needs is in this folder (PLATO, the plate analysis, is part of DOMA - nothing
# else has to be installed). A typical mistake: starting the installer from inside the zip file
# without extracting it - then the other files are not there.
$Need = @("doma.py", "requirements.txt", "nd2fb\__init__.py", "nd2fb\mainwindow.py",
          "plato\__init__.py", "plato\main.py", "plato\ui\mainwindow.py",
          "assets\app.ico", "assets\plato\plato.png")
$Missing = @($Need | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Src $_)) })
if ($Missing.Count -gt 0) {
    Write-Host ""
    Write-Host "This DOMA folder is incomplete:" -ForegroundColor Red
    $Missing | ForEach-Object { Write-Host "   missing: $_" -ForegroundColor Red }
    Write-Host ""
    Write-Host "Please extract the WHOLE zip file first:" -ForegroundColor Yellow
    Write-Host "   right-click the zip  >  'Extract All...'  >  Extract" -ForegroundColor Yellow
    Write-Host "then open the extracted folder 'DOMA' and double-click install_windows.bat there." -ForegroundColor Yellow
    Write-Host "(Started from: $Src)" -ForegroundColor DarkGray
    Fail "Files missing - the zip was not extracted completely."
}

$Version = (Select-String -LiteralPath (Join-Path $Src "nd2fb\__init__.py") -Pattern 'APP_VERSION\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
Write-Host "==============================================" -ForegroundColor DarkCyan
Write-Host "  $FullName $Version - installation" -ForegroundColor White
Write-Host "==============================================" -ForegroundColor DarkCyan

# ---------------------------------------------------------------- 1. Python
# Any Python 3.10 - 3.14 (64-bit) on this computer is used; ready-made packages (PySide6, SciPy ...)
# exist for these. If there is none, a private Python only DOMA uses is installed automatically
# (official installer from python.org, only for this user, no administrator rights).
$PrivPyDir  = Join-Path $env:LOCALAPPDATA "DOMA\python"
$PrivPyInst = Join-Path $env:LOCALAPPDATA "DOMA\python-setup.exe"      # kept for the uninstaller
$Preferred  = @("3.13", "3.12", "3.14", "3.11", "3.10")
$PyDownloads = @(
    @{ Ver = "3.13.17"; Url = "https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe" },
    @{ Ver = "3.12.10"; Url = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe" }
)

function Test-Py($exe) {
    # "3.13" etc. for a usable 64-bit Python, otherwise $null
    if (-not $exe) { return $null }
    if ($exe -match "WindowsApps") { return $null }                      # Microsoft Store stub
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { return $null }
    try {
        $v = (& $exe -c "import sys, struct; print('%d.%d' % sys.version_info[:2] if struct.calcsize('P') == 8 else 'x86')" 2>$null)
        if ($LASTEXITCODE -ne 0 -or -not $v) { return $null }
        $v = "$v".Trim()
        if ($Preferred -contains $v) { return $v }
        if ($v -eq "x86") { Write-Host "  (not used: 32-bit Python $exe)" -ForegroundColor DarkGray }
        else { Write-Host "  (not used: Python $v - no ready-made packages for it: $exe)" -ForegroundColor DarkGray }
    } catch { }
    return $null
}

function Find-Pythons {
    $c = New-Object System.Collections.Generic.List[string]
    $c.Add((Join-Path $PrivPyDir "python.exe"))
    if (Get-Command py -ErrorAction SilentlyContinue) {                   # Python launcher
        foreach ($v in $Preferred) {
            try {
                $p = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null)
                if ($LASTEXITCODE -eq 0 -and $p) { $c.Add("$p".Trim()) }
            } catch { }
        }
    }
    foreach ($cmd in @(Get-Command python, python3 -All -CommandType Application -ErrorAction SilentlyContinue)) {
        if ($cmd.Path) { $c.Add($cmd.Path) }                             # on PATH
    }
    foreach ($root in @("HKCU:\Software\Python", "HKLM:\Software\Python", "HKLM:\Software\WOW6432Node\Python")) {
        if (-not (Test-Path $root)) { continue }                         # registered (also without PATH)
        foreach ($company in @(Get-ChildItem $root -ErrorAction SilentlyContinue)) {
            foreach ($tag in @(Get-ChildItem $company.PSPath -ErrorAction SilentlyContinue)) {
                try {
                    $k = Get-ItemProperty -Path ($tag.PSPath + "\InstallPath") -ErrorAction Stop
                    if ($k.ExecutablePath) { $c.Add($k.ExecutablePath) }
                    elseif ($k.'(default)') { $c.Add((Join-Path $k.'(default)' "python.exe")) }
                } catch { }
            }
        }
    }
    foreach ($base in @((Join-Path $env:LOCALAPPDATA "Programs\Python"), $env:ProgramFiles, ${env:ProgramFiles(x86)}, "C:\")) {
        if (-not $base -or -not (Test-Path $base)) { continue }          # usual folders
        foreach ($d in @(Get-ChildItem $base -Directory -Filter "Python3*" -ErrorAction SilentlyContinue)) {
            $c.Add((Join-Path $d.FullName "python.exe"))
        }
    }
    return ,$c
}

function Select-Python {
    $found = @{}
    foreach ($exe in (Find-Pythons)) {
        $v = Test-Py $exe
        if ($v -and -not $found.ContainsKey($v)) { $found[$v] = $exe }
    }
    foreach ($v in $Preferred) { if ($found.ContainsKey($v)) { return $found[$v] } }
    return $null
}

function Get-File($url, $file) {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch { }
    try {
        Invoke-WebRequest -Uri $url -OutFile $file -UseBasicParsing -ErrorAction Stop
    } catch {
        if (Get-Command curl.exe -ErrorAction SilentlyContinue) { & curl.exe -L -s -f -o $file $url 2>$null }
    }
    return ((Test-Path -LiteralPath $file) -and ((Get-Item -LiteralPath $file).Length -gt 5MB))
}

function Install-PrivatePython {
    New-Item -ItemType Directory -Force -Path (Split-Path $PrivPyInst) | Out-Null
    foreach ($d in $PyDownloads) {
        $file = Join-Path $env:TEMP ("python-" + $d.Ver + "-amd64.exe")
        Write-Host ("  downloading Python " + $d.Ver + " from python.org (~30 MB) ...")
        if (-not (Get-File $d.Url $file)) {
            Write-Host "  download failed" -ForegroundColor Yellow
            continue
        }
        Write-Host ("  installing Python " + $d.Ver + " for DOMA (only for this user, about 1 minute) ...")
        $instArgs = @("/quiet", "InstallAllUsers=0", "TargetDir=`"$PrivPyDir`"", "PrependPath=0",
                      "AppendPath=0", "Include_launcher=0", "InstallLauncherAllUsers=0", "Shortcuts=0",
                      "AssociateFiles=0", "Include_doc=0", "Include_test=0", "Include_tcltk=0")
        $proc = Start-Process -FilePath $file -ArgumentList $instArgs -Wait -PassThru
        if (Test-Py (Join-Path $PrivPyDir "python.exe")) {
            Move-Item -LiteralPath $file -Destination $PrivPyInst -Force -ErrorAction SilentlyContinue
            return (Join-Path $PrivPyDir "python.exe")
        }
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
        $sel = Select-Python                     # e.g. the same version was already installed elsewhere
        if ($sel) { return $sel }
        Write-Host ("  the Python installation did not work (code " + $proc.ExitCode + ")") -ForegroundColor Yellow
    }
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "  trying winget ..."
        & winget install -e --id Python.Python.3.13 --scope user --silent --accept-package-agreements --accept-source-agreements
        $sel = Select-Python
        if ($sel) { return $sel }
    }
    return $null
}

Step 1 "Looking for Python ..."
$Py = Select-Python
if (-not $Py) {
    Write-Host "  No suitable Python (3.10 - 3.14, 64-bit) on this computer." -ForegroundColor Yellow
    $doIt = $true
    if (-not $Restart) {
        $answer = Read-Host "  Install Python for DOMA automatically now (python.org, only for this user)? [Y/n]"
        $doIt = ($answer -eq "" -or $answer -match "^[yYjJ]")
    }
    if ($doIt) { $Py = Install-PrivatePython }
    if (-not $Py) {
        Fail ("Python could not be installed automatically (internet connection?).`n" +
              "Please install Python 3.13 (64-bit) from https://www.python.org/downloads/windows/`n" +
              "(tick 'Add python.exe to PATH'), then run install_windows.bat again.")
    }
}
Write-Host "  using $Py"

# ---------------------------------------------------------------- 2. build environment
Step 2 "Preparing the build environment (outside OneDrive) ..."
New-Item -ItemType Directory -Force -Path $Work | Out-Null
$needVenv = $true
if (Test-Path $VenvPy) {
    & $VenvPy -c "import sys" 2>$null
    if ($LASTEXITCODE -eq 0) { $needVenv = $false }
}
if ($needVenv) {
    if (Test-Path $Venv) { Remove-Item $Venv -Recurse -Force }
    & $Py -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail "Could not create the build environment." }
}
Write-Host "  $Venv"

# ---------------------------------------------------------------- 3. packages
Step 3 "Installing packages (first run downloads ~150 MB, please wait) ..."
& $VenvPy -m pip install --disable-pip-version-check -q --upgrade pip
& $VenvPy -m pip install --disable-pip-version-check -q --upgrade -r (Join-Path $Src "requirements.txt") pyinstaller
if ($LASTEXITCODE -ne 0) { Fail "Package installation failed (check the internet connection)." }

# ---------------------------------------------------------------- 4. self test (source)
Step 4 "Testing the program ..."
$buildSrc = Join-Path $Work "src"
if (Test-Path $buildSrc) { Remove-Item $buildSrc -Recurse -Force }
New-Item -ItemType Directory -Force -Path $buildSrc | Out-Null
try {
    Copy-Item -LiteralPath (Join-Path $Src "doma.py") $buildSrc -ErrorAction Stop
    Copy-Item -LiteralPath (Join-Path $Src "nd2fb") $buildSrc -Recurse -ErrorAction Stop
    Copy-Item -LiteralPath (Join-Path $Src "plato") $buildSrc -Recurse -ErrorAction Stop
    Copy-Item -LiteralPath (Join-Path $Src "assets") $buildSrc -Recurse -ErrorAction Stop
} catch { Fail "Could not copy the source files ($_)." }
Get-ChildItem $buildSrc -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
$env:QT_QPA_PLATFORM = "offscreen"
& $VenvPy (Join-Path $buildSrc "doma.py") --selftest
$rc = $LASTEXITCODE
Remove-Item Env:\QT_QPA_PLATFORM
if ($rc -ne 0) { Fail "Self test failed - see the messages above." }

# ---------------------------------------------------------------- 5. build
Step 5 "Building the program (takes 1-3 minutes) ..."
$dist = Join-Path $Work "dist"
$pyiWork = Join-Path $Work "pyi"
$assets = Join-Path $buildSrc "assets"
$pyiArgs = @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--log-level", "WARN",
    "--name", $AppName, "--paths", $buildSrc,
    "--icon", (Join-Path $assets "app.ico"),
    "--add-data", "$assets;assets",
    "--collect-submodules", "nd2", "--collect-data", "nd2", "--copy-metadata", "nd2",
    "--collect-submodules", "dask.array", "--collect-data", "dask", "--copy-metadata", "dask",
    "--hidden-import", "resource_backed_dask_array",
    "--collect-submodules", "readlif", "--hidden-import", "czifile",
    "--collect-submodules", "imagecodecs", "--copy-metadata", "tifffile",
    "--collect-submodules", "pyqtgraph.opengl", "--hidden-import", "OpenGL.platform.win32",
    "--hidden-import", "OpenGL.GL.shaders", "--hidden-import", "PySide6.QtOpenGL",
    "--hidden-import", "PySide6.QtOpenGLWidgets", "--hidden-import", "nd2fb.classify3d",
    "--collect-submodules", "OpenGL.arrays", "--hidden-import", "scipy.ndimage",
    "--hidden-import", "scipy.stats", "--hidden-import", "scipy.special",
    "--hidden-import", "scipy.fft", "--hidden-import", "matplotlib.backends.backend_qtagg",
    "--collect-submodules", "plato", "--hidden-import", "xlrd", "--hidden-import", "openpyxl",
    "--collect-submodules", "pptx", "--collect-data", "pptx", "--copy-metadata", "python-pptx",
    "--collect-data", "imageio_ffmpeg", "--hidden-import", "imageio_ffmpeg",
    "--exclude-module", "tkinter", "--exclude-module", "pytest", "--exclude-module", "IPython",
    "--distpath", $dist, "--workpath", $pyiWork, "--specpath", $Work,
    (Join-Path $buildSrc "doma.py")
)
& $VenvPy @pyiArgs
if ($LASTEXITCODE -ne 0) { Fail "Building the program failed - see the messages above." }
$built = Join-Path $dist $AppName
$builtExe = Join-Path $built "$AppName.exe"
if (-not (Test-Path $builtExe)) { Fail "The program file was not created." }

# test the packaged program as well
$log = Join-Path $env:TEMP "nd2fb_selftest.log"
if (Test-Path $log) { Remove-Item $log -Force }
$env:ND2FB_SELFTEST_LOG = $log
$env:QT_QPA_PLATFORM = "offscreen"
$p = Start-Process -FilePath $builtExe -ArgumentList "--selftest" -Wait -PassThru -WindowStyle Hidden
Remove-Item Env:\QT_QPA_PLATFORM
Remove-Item Env:\ND2FB_SELFTEST_LOG
if ($p.ExitCode -ne 0 -or -not (Test-Path $log) -or -not ((Get-Content $log -Raw) -match "SELFTEST OK")) {
    if (Test-Path $log) { Get-Content $log | Write-Host }
    Fail "The packaged program did not pass its self test."
}
Write-Host "  packaged program OK"
# remember the source folder + its fingerprint (used by Help > Check for Updates)
& $VenvPy -c "import sys; sys.path.insert(0, sys.argv[1]); from nd2fb.updater import write_build_info; write_build_info(sys.argv[2], sys.argv[3])" $buildSrc $Src $built
if ($LASTEXITCODE -ne 0) { Write-Host "  (could not write the update information)" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 6. install
Step 6 "Installing to $Dest ..."
# DOMA replaces "ND2 Figure Builder 2" (the original "ND2 Figure Builder" is left alone)
$oldName = "ND2 Figure Builder 2"; $oldId = "ND2FigureBuilder2"
$oldDest = Join-Path $env:LOCALAPPDATA "Programs\$oldName"
if ((Test-Path $oldDest) -or (Test-Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$oldId")) {
    Write-Host "  removing the previous version '$oldName' ..."
    Get-Process -Name $oldName -ErrorAction SilentlyContinue | ForEach-Object {
        $_.CloseMainWindow() | Out-Null; Start-Sleep -Seconds 2
        if (-not $_.HasExited) { $_ | Stop-Process -Force }
    }
    Remove-Item (Join-Path ([Environment]::GetFolderPath("Programs")) "$oldName.lnk") -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path ([Environment]::GetFolderPath("Desktop")) "$oldName.lnk") -Force -ErrorAction SilentlyContinue
    Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$oldId" -Recurse -Force -ErrorAction SilentlyContinue
    foreach ($ext in @(".nd2", ".lif", ".czi", ".tif", ".tiff")) {
        Remove-Item "HKCU:\Software\Classes\$oldId$ext" -Recurse -Force -ErrorAction SilentlyContinue
        Remove-ItemProperty -Path "HKCU:\Software\Classes\$ext\OpenWithProgids" -Name "$oldId$ext" -Force -ErrorAction SilentlyContinue
    }
    Remove-Item "HKCU:\Software\Classes\Applications\$oldName.exe" -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item $oldDest -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $env:LOCALAPPDATA "$oldId\build") -Recurse -Force -ErrorAction SilentlyContinue
}
# close every running DOMA (also one waiting invisibly behind a dialog) and wait until
# Windows has really released its files - otherwise the old version cannot be replaced
$running = @(Get-Process -Name $AppName -ErrorAction SilentlyContinue)
if ($running.Count) {
    Write-Host "  closing the running program ..."
    $running | ForEach-Object { try { $_.CloseMainWindow() | Out-Null } catch { } }
    $running | ForEach-Object { try { $_.WaitForExit(8000) | Out-Null } catch { } }
    Get-Process -Name $AppName -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Get-Process -Name $AppName -ErrorAction SilentlyContinue | Wait-Process -Timeout 15 -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
}
# remove the old version - retried, because a virus scanner or the Explorer may hold a file
# for a moment
for ($i = 1; ($i -le 10) -and (Test-Path $Dest); $i++) {
    try { Remove-Item $Dest -Recurse -Force -ErrorAction Stop }
    catch {
        if ($i -eq 1) { Write-Host "  waiting for Windows to release the old program files ..." }
        Get-Process -Name $AppName -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    }
}
if (Test-Path $Dest) {
    Fail ("The old version in $Dest could not be removed - a file is still in use. " +
          "Close DOMA (also in the Task Manager: 'DOMA'), then double-click install_windows.bat again.")
}
try {
    New-Item -ItemType Directory -Force -Path (Split-Path $Dest) -ErrorAction Stop | Out-Null
    Copy-Item $built $Dest -Recurse -ErrorAction Stop
    Copy-Item -LiteralPath (Join-Path $Src "uninstall_windows.ps1") (Join-Path $Dest "uninstall.ps1") -ErrorAction Stop
} catch {
    Fail "Could not copy the program to $Dest ($_). Please double-click install_windows.bat again."
}
Copy-Item -LiteralPath (Join-Path $Src "README.md") $Dest -ErrorAction SilentlyContinue
foreach ($f in @("LICENSE", "THIRD_PARTY_LICENSES.md")) {
    Copy-Item -LiteralPath (Join-Path $Src $f) $Dest -ErrorAction SilentlyContinue
}
Copy-Item -LiteralPath (Join-Path $Src "licenses") $Dest -Recurse -ErrorAction SilentlyContinue

# ---------------------------------------------------------------- 7. shortcuts + registry
Step 7 "Creating shortcuts and registering the program ..."
$shell = New-Object -ComObject WScript.Shell
foreach ($lnk in @($StartMenu, $Desktop)) {
    $s = $shell.CreateShortcut($lnk)
    $s.TargetPath = $Exe
    $s.WorkingDirectory = $Dest
    $s.IconLocation = "$Exe,0"
    $s.Description = "Dominik's Microscopy Image Analyzer - figures, classification, TIFF export"
    $s.Save()
}

# uninstall entry (Settings > Apps)
$size = [int]((Get-ChildItem $Dest -Recurse | Measure-Object -Property Length -Sum).Sum / 1KB)
New-Item -Path $UninstKey -Force | Out-Null
$uninstCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$Dest\uninstall.ps1`""
$props = @{
    "DisplayName" = $FullName; "DisplayVersion" = $Version; "Publisher" = $Publisher;
    "DisplayIcon" = "$Exe,0"; "InstallLocation" = $Dest; "UninstallString" = $uninstCmd;
    "QuietUninstallString" = "$uninstCmd -Quiet"
}
foreach ($k in $props.Keys) { New-ItemProperty -Path $UninstKey -Name $k -Value $props[$k] -PropertyType String -Force | Out-Null }
New-ItemProperty -Path $UninstKey -Name "NoModify" -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $UninstKey -Name "NoRepair" -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $UninstKey -Name "EstimatedSize" -Value $size -PropertyType DWord -Force | Out-Null

# Laptops with two graphics chips: run DOMA on the fast one (3D views, volume rendering).
# Same as Settings > System > Display > Graphics > DOMA > "High performance"; harmless with one chip.
try {
    $gpuKey = "HKCU:\Software\Microsoft\DirectX\UserGpuPreferences"
    if (-not (Test-Path $gpuKey)) { New-Item -Path $gpuKey -Force | Out-Null }
    New-ItemProperty -Path $gpuKey -Name $Exe -Value "GpuPreference=2;" -PropertyType String -Force | Out-Null
} catch { }

# "Open with" for microscopy files (does NOT replace NIS-Elements / LAS X / ZEN as default)
$appKey = "HKCU:\Software\Classes\Applications\$AppName.exe"
New-Item -Path "$appKey\SupportedTypes" -Force | Out-Null
$types = @{ ".nd2" = "Nikon ND2 image"; ".lif" = "Leica LIF image"; ".czi" = "Zeiss CZI image";
            ".tif" = "TIFF image"; ".tiff" = "TIFF image" }
foreach ($ext in $types.Keys) {
    $prog = "HKCU:\Software\Classes\$AppId$ext"
    New-Item -Path "$prog\shell\open\command" -Force | Out-Null
    Set-Item -Path $prog -Value $types[$ext]
    New-Item -Path "$prog\DefaultIcon" -Force | Out-Null
    Set-Item -Path "$prog\DefaultIcon" -Value "$Exe,0"
    Set-Item -Path "$prog\shell\open\command" -Value "`"$Exe`" `"%1`""
    New-ItemProperty -Path "$prog\shell\open" -Name "FriendlyAppName" -Value $AppName -PropertyType String -Force | Out-Null
    New-Item -Path "HKCU:\Software\Classes\$ext\OpenWithProgids" -Force | Out-Null
    New-ItemProperty -Path "HKCU:\Software\Classes\$ext\OpenWithProgids" -Name "$AppId$ext" -Value "" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path "$appKey\SupportedTypes" -Name $ext -Value "" -PropertyType String -Force | Out-Null
}
New-ItemProperty -Path $appKey -Name "FriendlyAppName" -Value $AppName -PropertyType String -Force | Out-Null
# DOMA's own project files (.doma) open with DOMA by double-click
$prog = "HKCU:\Software\Classes\$AppId.project"
New-Item -Path "$prog\shell\open\command" -Force | Out-Null
Set-Item -Path $prog -Value "DOMA project"
New-Item -Path "$prog\DefaultIcon" -Force | Out-Null
Set-Item -Path "$prog\DefaultIcon" -Value "$Exe,0"
Set-Item -Path "$prog\shell\open\command" -Value "`"$Exe`" `"%1`""
New-Item -Path "HKCU:\Software\Classes\.doma" -Force | Out-Null
Set-Item -Path "HKCU:\Software\Classes\.doma" -Value "$AppId.project"
New-ItemProperty -Path "$appKey\SupportedTypes" -Name ".doma" -Value "" -PropertyType String -Force | Out-Null

Write-Host ""
Write-Host "==============================================" -ForegroundColor Green
Write-Host "  $AppName $Version is installed." -ForegroundColor Green
Write-Host "  Start it from the Start menu or the desktop icon." -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Green
Write-Host ""
if ($Restart) {
    Start-Process -FilePath $Exe
    Start-Sleep -Seconds 2
    exit 0
}
$answer = Read-Host "Start the program now? [Y/n]"
if ($answer -eq "" -or $answer -match "^[yYjJ]") { Start-Process -FilePath $Exe }
