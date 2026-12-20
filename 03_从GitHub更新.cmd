@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\start_update.ps1"
set "rc=%ERRORLEVEL%"
echo.
if not "%~1"=="--no-pause" pause
exit /b %rc%
