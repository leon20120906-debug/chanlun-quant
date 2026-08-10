@echo off
setlocal
call "%~dp0delivery\setup_new_machine.cmd" %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
