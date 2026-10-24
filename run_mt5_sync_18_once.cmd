@echo off
set "MT5_RUN_ONCE=1"
call "%~dp0run_mt5_sync_18_half_hourly.cmd" %*
exit /b %ERRORLEVEL%
