@echo off
setlocal
cd /d "%~dp0"
set "CHAN_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%CHAN_PYTHON%" set "CHAN_PYTHON=python"
"%CHAN_PYTHON%" scripts\run_ver9_review.py %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
