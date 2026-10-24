@echo off
setlocal
cd /d "%~dp0"
set "CHAN_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%CHAN_PYTHON%" (
  echo Run setup_new_machine.cmd first.
  exit /b 1
)
"%CHAN_PYTHON%" -B scripts\a_share\run_workbench.py --watch %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
