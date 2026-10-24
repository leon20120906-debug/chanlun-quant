@echo off
rem Compatibility entry: preserve the old variable and use the current rule.
set "V24_RUN_ONCE=1"
call "%~dp0run_mt5_sync_18_once.cmd" %*
exit /b %ERRORLEVEL%
