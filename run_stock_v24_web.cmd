@echo off
setlocal
cd /d "%~dp0"
set "CHAN_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%CHAN_PYTHON%" (
  echo Run setup_new_machine.cmd first.
  exit /b 1
)
"%CHAN_PYTHON%" -B -m uvicorn delivery.web.app:app --host 127.0.0.1 --port 8769
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
