@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\ashare_tasks.ps1"
set "CHAN9_TASK_RC=%ERRORLEVEL%"
echo.
if not "%CHAN9_TASK_RC%"=="0" echo 操作未完成，错误码 %CHAN9_TASK_RC%。
pause
exit /b %CHAN9_TASK_RC%
