@echo off
setlocal EnableExtensions
set "R4F_PYTHON=python"
if exist "%~dp0rust_core\.venv\Scripts\python.exe" set "R4F_PYTHON=%~dp0rust_core\.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "R4F_PYTHON=%~dp0.venv\Scripts\python.exe"
"%R4F_PYTHON%" -I -B -X utf8 -u "%~dp0scripts\v71_r4f\run_round.py" %*
exit /b %ERRORLEVEL%
