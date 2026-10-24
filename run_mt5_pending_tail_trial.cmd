@echo off
setlocal
cd /d "%~dp0"
set "CHAN_V30_INCREMENTAL_MODE=pending_tail"
set "CHAN_PENDING_TAIL_TRIAL_OUTPUT=%~dp0review\mt5_pending_incremental_20261003\cmd_trial_%RANDOM%_%RANDOM%"
python -B "%~dp0review\mt5_pending_incremental_20261003\run_saved_market_trial.py"
exit /b %ERRORLEVEL%
