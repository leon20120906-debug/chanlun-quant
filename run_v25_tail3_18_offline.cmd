@echo off
setlocal
cd /d "%~dp0"
python -B "release\v25_tail3\run.py" --workers 2 %*
exit /b %errorlevel%
