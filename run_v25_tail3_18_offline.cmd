@echo off
setlocal
echo [Offline] This compatibility command runs V71 R4F, all 18 symbols, historical L0 to L3.
call "%~dp0run_v71_r4f_18_offline.cmd" %*
exit /b %ERRORLEVEL%
