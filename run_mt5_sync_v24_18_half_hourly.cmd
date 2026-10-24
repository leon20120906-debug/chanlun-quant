@echo off
rem Compatibility entry: all launches now use the current production rule.
call "%~dp0run_mt5_sync_18_half_hourly.cmd" %*
exit /b %ERRORLEVEL%
