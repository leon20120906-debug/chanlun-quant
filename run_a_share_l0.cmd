@echo off
setlocal
cd /d "%~dp0"
python -B scripts\a_share\run_current_l0.py %*
exit /b %errorlevel%
