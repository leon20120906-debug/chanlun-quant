@echo off
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."

set "PYTHON_CMD=python"
if exist ".venv\Scripts\python.exe" set "PYTHON_CMD=.venv\Scripts\python.exe"

set "CONFIG_PATH=config\mt5_sync.defaults.json"
if exist "config\mt5_sync.local.json" set "CONFIG_PATH=config\mt5_sync.local.json"

"%PYTHON_CMD%" scripts\run_mt5_periodic_sync.py --config "%CONFIG_PATH%" --validate-mt5-json-contracts true --run-once %*
endlocal
