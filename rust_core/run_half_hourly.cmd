@echo off
setlocal EnableExtensions
if not "%~1"=="" (
    echo This production launcher uses the fixed 18-symbol config and does not accept CLI overrides.
    endlocal & exit /b 2
)
call "%~dp0..\run_mt5_sync_18_half_hourly.cmd"
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
