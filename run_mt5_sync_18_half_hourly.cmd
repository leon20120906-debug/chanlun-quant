@echo off
setlocal EnableExtensions
if not "%~1"=="" (
    echo This production launcher uses the fixed 18-symbol config and does not accept CLI overrides.
    endlocal & exit /b 2
)

chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "CHAN_L0_RULESET=ver9"
set "CHAN_L0_ENDPOINT_POLICY=legacy_compatible"
set "CHAN_INCREMENTAL_SCOPE=pending_only"
set "CHAN_PENDING_WINDOW_L2_COUNT=2"
set "REPO_ROOT=%~dp0"

pushd "%REPO_ROOT%rust_core" >nul
if errorlevel 1 (
    echo 无法进入运行目录 rust_core。
    pause
    endlocal & exit /b 1
)

set "PYTHON_EXE="
if exist "%REPO_ROOT%.venv\Scripts\python.exe" set "PYTHON_EXE=%REPO_ROOT%.venv\Scripts\python.exe"
if not defined PYTHON_EXE if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
if not defined PYTHON_EXE set "PYTHON_EXE=python"

set "CONFIG_PATH=config\mt5_sync.18.json"
set "RUST_BIN=target\release\seg_runner.exe"
set "LOG_DIR=%REPO_ROOT%artifacts\mt5_sync\logs"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1
for /f %%I in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss_fff"') do set "STAMP=%%I"
set "LAUNCH_LOG=%LOG_DIR%\mt5_launch_%STAMP%.log"

echo [%DATE% %TIME%] current-rule 18-symbol launch start>>"%LAUNCH_LOG%"
echo repo=%REPO_ROOT%>>"%LAUNCH_LOG%"
echo python=%PYTHON_EXE%>>"%LAUNCH_LOG%"
echo config=%CONFIG_PATH%>>"%LAUNCH_LOG%"
echo incremental_scope=%CHAN_INCREMENTAL_SCOPE%>>"%LAUNCH_LOG%"
echo rule_change_policy=verified_full_history_rebaseline>>"%LAUNCH_LOG%"
echo common_window_l2_count=%CHAN_PENDING_WINDOW_L2_COUNT% >>"%LAUNCH_LOG%"

echo 正在检查运行环境与当前规则，详情写入日志...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; try { $lines=@(& $env:PYTHON_EXE -u scripts\verify_mt5_runtime.py --config $env:CONFIG_PATH --rust-bin $env:RUST_BIN); $checkExit=$LASTEXITCODE } catch { Write-Host '环境预检无法执行。'; exit 2 }; try { $lines | Add-Content -LiteralPath $env:LAUNCH_LOG -Encoding UTF8 } catch { Write-Host '预检日志无法写入，继续按实际检查结果运行。' }; if ($checkExit -ne 0) { $lines | Write-Output }; exit $checkExit"
if errorlevel 1 (
    echo 环境检查失败，尚未开始同步。详情：%LAUNCH_LOG%
    echo [%DATE% %TIME%] preflight failed>>"%LAUNCH_LOG%"
    pause
    popd
    endlocal & exit /b 2
)
if "%MT5_PREFLIGHT_ONLY%"=="1" goto :preflight_only
if "%V24_PREFLIGHT_ONLY%"=="1" goto :preflight_only

echo 环境检查通过。启动18品种、1分钟行情分析。
echo 同规则只更新生成中；规则变化时重新核验并全历史重算。
echo 运行进度与预计时间将在状态面板显示。
set "RUN_MODE=periodic"
if "%MT5_RUN_ONCE%"=="1" set "RUN_MODE=once"
if "%V24_RUN_ONCE%"=="1" set "RUN_MODE=once"
set "MT5_SYNC_LOG_FILE=%LAUNCH_LOG%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%REPO_ROOT%rust_core\scripts\start_mt5_runtime.ps1" -RepoRoot "%REPO_ROOT%." -PythonExe "%PYTHON_EXE%" -RunMode "%RUN_MODE%"
set "EXIT_CODE=%ERRORLEVEL%"
echo [%DATE% %TIME%] launch end exit_code=%EXIT_CODE%>>"%LAUNCH_LOG%"
echo 运行退出码：%EXIT_CODE%
echo 详细日志：%LAUNCH_LOG%
if "%EXIT_CODE%"=="11" set "EXIT_CODE=0"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo 本次运行未全部成功，请查看上方异常摘要和详细日志。
    pause
)
popd
endlocal & exit /b %EXIT_CODE%

:preflight_only
echo 环境检查通过；本次仅检查，不启动同步。
popd
endlocal & exit /b 0
