@echo off
setlocal
chcp 65001 >nul
set "REPO_ROOT=%~dp0.."
cd /d "%REPO_ROOT%"

rem V8 has one authoritative clone/bootstrap path.  This delivery wrapper is
rem retained for old operator bookmarks and delegates runtime setup to root.
powershell -NoProfile -ExecutionPolicy Bypass -File "%REPO_ROOT%\scripts\setup_clone.ps1"
if errorlevel 1 exit /b %ERRORLEVEL%

set "V8_PYTHON=%REPO_ROOT%\.venv\Scripts\python.exe"
if not exist "%V8_PYTHON%" set "V8_PYTHON=python"
"%V8_PYTHON%" "%REPO_ROOT%\delivery\scripts\setup_new_machine.py" --install-indicator %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
