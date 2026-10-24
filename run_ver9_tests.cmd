@echo off
cd /d "%~dp0"
set CHAN_L0_RULESET=ver9
python -m pytest tests\ver9 -q
exit /b %errorlevel%
