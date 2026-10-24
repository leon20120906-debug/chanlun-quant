@echo off
cd /d "%~dp0"
python -B tools\run_nested_live.py --mt5-symbol XAUUSD --broker-utc-offset-minutes 180 --watch --interval 5 --output var\nested_live_xau
pause
