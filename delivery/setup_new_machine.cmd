@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "REPO_ROOT=%~dp0.."
call "%REPO_ROOT%\setup_new_machine.cmd" %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
