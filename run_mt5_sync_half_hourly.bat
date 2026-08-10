@echo off
setlocal
call "%~dp0rust_core\run_half_hourly.cmd" %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
