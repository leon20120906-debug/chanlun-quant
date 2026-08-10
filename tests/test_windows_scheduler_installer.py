from __future__ import annotations

import os
import json
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "a_share" / "install_windows_tasks.ps1"
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()
from a_share_scanner.historical_ledger import (  # noqa: E402
    HistoricalLedger,
    LEDGER_MODE,
    historical_rules_fingerprint,
)


def _valid_production_local(tmp_path: Path) -> Path:
    db_path = tmp_path / "historical.sqlite"
    ledger = HistoricalLedger(db_path)
    base_generation = "installer-baseline"
    rules = historical_rules_fingerprint()
    ledger.bootstrap(
        base_generation=base_generation,
        rules_fingerprint=rules,
        explicit=True,
        no_send=True,
    )
    ledger.propose(
        run_id="installer-bootstrap",
        trade_date="2026-08-02",
        base_generation=base_generation,
        rules_fingerprint=rules,
        events=[],
        coverage_passed=True,
        mode=LEDGER_MODE,
    )
    committed = ledger.commit(
        run_id="installer-bootstrap",
        terminal_status="SUCCEEDED",
        delivery_state="SENT",
    )
    config_path = tmp_path / "production.local.json"
    config_path.write_text(
        json.dumps(
            {
                "historical_ledger": {
                    "enabled": True,
                    "path": str(db_path),
                    "base_generation": committed["generation"],
                    "rules_fingerprint": rules,
                }
            }
        ),
        encoding="utf-8",
    )
    return config_path


def _incomplete_production_local(tmp_path: Path) -> Path:
    db_path = tmp_path / "incomplete.sqlite"
    ledger = HistoricalLedger(db_path)
    base_generation = "installer-baseline"
    rules = historical_rules_fingerprint()
    ledger.bootstrap(
        base_generation=base_generation,
        rules_fingerprint=rules,
        explicit=True,
        no_send=True,
    )
    config_path = tmp_path / "incomplete.production.local.json"
    config_path.write_text(
        json.dumps(
            {
                "historical_ledger": {
                    "enabled": True,
                    "path": str(db_path),
                    "base_generation": base_generation,
                    "rules_fingerprint": rules,
                }
            }
        ),
        encoding="utf-8",
    )
    return config_path


def _powershell(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            *arguments,
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )


@pytest.mark.skipif(os.name != "nt", reason="Windows ScheduledTasks contract")
def test_installer_whatif_is_read_only_and_does_not_create_task(tmp_path: Path) -> None:
    task_name = "ChanPy_Ver7_Test_WhatIf_NoWrite"
    local_config = _valid_production_local(tmp_path)
    result = _powershell(
        "-WhatIf",
        "-TaskName",
        task_name,
        "-ProductionLocal",
        str(local_config),
        "-BackupTaskName",
        "ChanPy_Missing_Predecessor",
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "no scheduler registration/state change performed" in result.stdout
    query = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", f"Get-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert not query.stdout.strip()


@pytest.mark.skipif(os.name != "nt", reason="Windows ScheduledTasks contract")
def test_installer_enable_rejects_incomplete_bootstrap_before_registration(tmp_path: Path) -> None:
    local_config = _incomplete_production_local(tmp_path)
    task_name = "ChanPy_Ver7_Test_Enable_Requires_Bootstrap"
    result = _powershell(
        "-WhatIf",
        "-Enable",
        "-TaskName",
        task_name,
        "-ProductionLocal",
        str(local_config),
    )
    assert result.returncode != 0
    combined = f"{result.stdout}\n{result.stderr}"
    assert "bootstrap_complete is not true" in combined
    query = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            f"Get-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert not query.stdout.strip()


@pytest.mark.skipif(os.name != "nt", reason="Windows ScheduledTasks contract")
def test_installer_non_admin_real_mode_fails_before_backup_or_task_write() -> None:
    # The test environment is intentionally non-elevated.  If a future CI
    # worker is elevated, this assertion is not applicable and is skipped to
    # avoid registering a real task as part of the unit suite.
    whoami = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)"],
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if whoami.stdout.strip().lower() == "true":
        pytest.skip("test worker is elevated; do not register a real SYSTEM task")
    task_name = "ChanPy_Ver7_Test_NonAdmin_NoWrite"
    result = _powershell("-TaskName", task_name, "-BackupTaskName", "ChanPy_Missing_Predecessor")
    assert result.returncode != 0
    combined = f"{result.stdout}\n{result.stderr}"
    assert "Administrator elevation is required" in combined
    query = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", f"Get-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert not query.stdout.strip()


def test_installer_uses_cim_disabled_registration_and_fail_fast_order() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "New-ScheduledTaskAction" in source
    assert "New-ScheduledTaskTrigger" in source
    assert "New-ScheduledTaskSettingsSet" in source
    assert "-Disable" in source
    assert "New-ScheduledTaskPrincipal" in source
    assert "-LogonType ServiceAccount" in source
    assert "-RunLevel Highest" in source
    assert "Register-ScheduledTask" in source
    assert "-Force" in source
    assert "-ErrorAction Stop" in source
    assert "Unregister-ScheduledTask" not in source
    assert "$disabledTaskXml" not in source
    register_index = source.index("Register-ScheduledTask `")
    readback_index = source.index("$registered = Get-ScheduledTask")
    assert register_index < readback_index
    assert "$registered.Principal" in source
    assert "WeeksInterval" in source
    assert "DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday" in source


def test_v8_wrappers_prefer_root_venv_and_fail_clearly_without_python() -> None:
    for relative in ("rust_core/run_once.cmd", "rust_core/run_half_hourly.cmd"):
        source = (ROOT / relative).read_text(encoding="utf-8")
        assert "%REPO_ROOT%\\.venv\\Scripts\\python.exe" in source
        assert "%~dp0.venv\\Scripts\\python.exe" in source
        assert "where python" in source
        assert "No Python interpreter found" in source
    assert 'call "%~dp0rust_core\\run_half_hourly.cmd"' in (
        (ROOT / "run_mt5_sync_half_hourly.bat").read_text(encoding="utf-8")
    )
