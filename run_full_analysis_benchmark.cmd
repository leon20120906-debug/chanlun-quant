@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "BENCHMARK_PYTHON=python"
if exist "%~dp0rust_core\.venv\Scripts\python.exe" set "BENCHMARK_PYTHON=%~dp0rust_core\.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "BENCHMARK_PYTHON=%~dp0.venv\Scripts\python.exe"
if "%~1"=="" (
    echo Usage: run_full_analysis_benchmark.cmd "D:\data\combined_klines.json"
    echo CSV:   run_full_analysis_benchmark.cmd "D:\data\analysis.csv" --symbol XAUUSD --all-bars-closed
    echo Add --rust-bin "D:\project\rust_core\target\release\seg_runner.exe" if needed.
    pause
    endlocal & exit /b 2
)
"%BENCHMARK_PYTHON%" -u "%~dp0scripts\benchmark_mt5_full_pipeline.py" %*
set "BENCHMARK_EXIT=%ERRORLEVEL%"
if not "%BENCHMARK_EXIT%"=="0" pause
endlocal & exit /b %BENCHMARK_EXIT%
