from __future__ import annotations

import subprocess
import sys

from mt5_sync_support.runtime_lock import Mt5RuntimeLock
from mt5_sync_support.mt5_broker import Mt5BrokerError, _validate_terminal_files_dir
from mt5_sync_support.mt5_broker import Mt5BrokerSupervisor, _safe_component
from mt5_sync_support.sidepath_transaction import _pid_is_alive, _process_identity


def test_mt5_runtime_lock_is_exclusive_and_releases(tmp_path):
    runtime_dir = tmp_path / "terminal" / "MQL5" / "Files"
    first = Mt5RuntimeLock(runtime_dir)
    second = Mt5RuntimeLock(runtime_dir)
    assert first.lock_name.startswith("Global\\")
    assert first.acquire() is True
    assert second.acquire() is False
    first.release()
    assert second.acquire() is True
    second.release()
    assert first.is_held is False
    assert second.is_held is False


def test_scoped_sidepath_locks_are_per_stub_and_still_cross_process(tmp_path):
    runtime_dir = tmp_path / "terminal" / "MQL5" / "Files"
    first = Mt5RuntimeLock(runtime_dir, scope="sidepath:XAUUSD_KL_TYPE_K_1M")
    second = Mt5RuntimeLock(runtime_dir, scope="sidepath:EURUSD_KL_TYPE_K_1M")
    assert first.lock_name != second.lock_name
    assert first.acquire() is True
    assert second.acquire() is True
    first.release()
    second.release()


def test_broker_terminal_identity_must_match_configured_files_dir(tmp_path):
    data_path = tmp_path / "Terminal" / "instance"

    class FakeMt5:
        @staticmethod
        def terminal_info():
            return type("Info", (), {"data_path": str(data_path)})()

    _validate_terminal_files_dir(FakeMt5, data_path / "MQL5" / "Files")
    try:
        _validate_terminal_files_dir(FakeMt5, tmp_path / "other" / "MQL5" / "Files")
    except Mt5BrokerError as exc:
        assert "mismatch" in str(exc)
    else:
        raise AssertionError("terminal identity mismatch was accepted")


def test_broker_cleanup_is_cycle_scoped(tmp_path):
    root = tmp_path / "stages"
    cycle = root / _safe_component("cycle")
    cycle.mkdir(parents=True)
    (cycle / "payload.json").write_text("{}", encoding="utf-8")
    outside = root / "other" / "keep.json"
    outside.parent.mkdir(parents=True)
    outside.write_text("keep", encoding="utf-8")
    supervisor = Mt5BrokerSupervisor(stage_root=root, cycle_id="cycle")
    supervisor.cleanup_stage_files()
    assert not cycle.exists()
    assert outside.exists()


def test_windows_pid_probe_uses_creation_token_without_disturbing_sleep_process() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
    try:
        identity = _process_identity(child.pid)
        assert identity["alive"] is True
        assert identity.get("creation_token")
        assert _pid_is_alive(child.pid) is True
        assert child.poll() is None
    finally:
        child.terminate()
        child.wait(timeout=5)
    assert _pid_is_alive(child.pid) is False
