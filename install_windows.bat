@echo off
rem DOMA - double-click to install or update (no administrator rights needed)
title DOMA - Setup
if not exist "%~dp0install_windows.ps1" goto incomplete
if not exist "%~dp0nd2fb\__init__.py" goto incomplete
if not exist "%~dp0plato\__init__.py" goto incomplete
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_windows.ps1"
echo.
pause
exit /b

:incomplete
echo.
echo   This DOMA folder is incomplete - the zip file was not extracted.
echo.
echo   Please right-click the zip file, choose "Extract All...", then open the
echo   extracted folder "DOMA" and double-click install_windows.bat there.
echo   (Everything DOMA needs - also PLATO - is inside the zip.)
echo.
pause
exit /b 1
