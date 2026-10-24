@echo off
setlocal EnableExtensions
call "%~dp0run_mt5_sync_18_half_hourly.cmd" %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
