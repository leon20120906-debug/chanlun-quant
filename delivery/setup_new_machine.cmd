@echo off
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  py -3.11 -m venv .venv 2>nul || python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install --no-index --find-links "wheelhouse" --upgrade pip setuptools wheel
".venv\Scripts\python.exe" -m pip install --no-index --find-links "wheelhouse" -e .
".venv\Scripts\python.exe" scripts\setup_new_machine.py --install-indicator %*
echo.
echo OK. Next: run_once.cmd --symbols XAUUSD
endlocal
