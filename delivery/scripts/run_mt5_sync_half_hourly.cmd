@echo off
setlocal
chcp 65001 >nul
set "REPO_ROOT=%~dp0..\.."
set "RUST_FLOW=%REPO_ROOT%\rust_core\run_half_hourly.cmd"
if not exist "%RUST_FLOW%" (
  echo Missing authoritative V8 runner: %RUST_FLOW%
  exit /b 1
)
echo Delegating to V8 rust_core sidepath runner:
echo %RUST_FLOW%
call "%RUST_FLOW%" %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
