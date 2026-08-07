@echo off
setlocal
chcp 65001 >nul
rem Repo-relative: delivery\ -> repo root -> rust_core
set "REPO_ROOT=%~dp0.."
set "RUST_FLOW=%REPO_ROOT%\rust_core\run_once.cmd"
if not exist "%RUST_FLOW%" (
  echo Missing: %RUST_FLOW%
  exit /b 1
)
echo Delegating to Rust-L0 MT5 flow:
echo %RUST_FLOW%
call "%RUST_FLOW%" %*
endlocal
