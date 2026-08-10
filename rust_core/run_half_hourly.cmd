@echo off
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PYTHONUNBUFFERED=1
cd /d "%~dp0"

set "REPO_ROOT=%~dp0.."
set "PYTHON_CMD=%REPO_ROOT%\.venv\Scripts\python.exe"
if not exist "%PYTHON_CMD%" set "PYTHON_CMD=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON_CMD%" (
  where python >nul 2>&1
  if errorlevel 1 (
    echo No Python interpreter found. Expected %REPO_ROOT%\.venv\Scripts\python.exe or rust_core\.venv\Scripts\python.exe.
    exit /b 1
  )
  set "PYTHON_CMD=python"
)

set "CONFIG_PATH=config\mt5_sync.defaults.json"
if exist "config\mt5_sync.local.json" set "CONFIG_PATH=config\mt5_sync.local.json"

echo Starting V8 MT5 periodic sync (compatibility task name preserved)...
echo Config: %CONFIG_PATH%
echo.

"%PYTHON_CMD%" scripts\run_mt5_periodic_sync.py --config "%CONFIG_PATH%" %*

echo Script exited with code %ERRORLEVEL%.
endlocal
