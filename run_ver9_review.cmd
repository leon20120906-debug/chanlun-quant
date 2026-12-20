@echo off
setlocal
set "PYTHON_EXE=python"
if exist "%~dp0rust_core\.venv\Scripts\python.exe" set "PYTHON_EXE=%~dp0rust_core\.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
"%PYTHON_EXE%" -B "%~dp0scripts\run_ver9_review.py" %*
exit /b %ERRORLEVEL%
