from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
import ctypes
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share_scanner.production_runtime import (  # noqa: E402
    CalendarDataError,
    LockHeldError,
    ProcessTerminationUnconfirmed,
    RunLock,
    RunManifestStore,
    TradingCalendar,
    process_identity_state,
    terminate_process_tree,
)
import a_share_scanner.production_runtime as runtime  # noqa: E402


def test_calendar_unknown_fails_closed_and_digest_is_verified() -> None:
    calendar = TradingCalendar(ROOT / "rust_core/config/a_share_trading_calendar_2026.json")
    assert calendar.status("2026-07-31") == "OPEN"
    assert calendar.status("2026-08-01") == "CLOSED"
    assert calendar.status("2027-01-01") == "UNKNOWN"
    with pytest.raises(CalendarDataError):
        calendar.require_open("2027-01-01")


def test_run_lock_and_manifest_state_machine(tmp_path: Path) -> None:
    lock_path = tmp_path / "run.lock"
    lock = RunLock(lock_path)
    lock.acquire()
    try:
        with pytest.raises(LockHeldError):
            RunLock(lock_path).acquire()
    finally:
        lock.release()
    store = RunManifestStore(tmp_path / "manifest.json", run_id="r1")
    assert store.start()["status"] == "STARTED"
    assert store.heartbeat()["status"] == "HEARTBEAT"
    assert store.finalize(ok=True)["status"] == "SUCCEEDED"
    with pytest.raises(Exception):
        store.heartbeat()


def test_unverified_false_identity_cannot_confirm_termination(monkeypatch) -> None:
    class FakeProcess:
        pid = 424242

        def poll(self):
            return None

    monkeypatch.setattr(
        runtime,
        "process_identity",
        lambda _pid: {
            "pid": 424242,
            "alive": False,
            "identity_verified": False,
            "process_start_marker": "unknown",
        },
    )
    assert process_identity_state(424242) == runtime.PROCESS_IDENTITY_UNKNOWN
    with pytest.raises(ProcessTerminationUnconfirmed):
        terminate_process_tree(FakeProcess())


def _stale_manifest(
    root: Path,
    *,
    owner_pid: int = 101,
    child_pid: int = 202,
) -> tuple[RunManifestStore, dict[str, object], dict[str, object]]:
    path = root / "2026-08-03" / "run" / "manifest.json"
    store = RunManifestStore(path, run_id="run")
    owner_identity: dict[str, object] = {
        "pid": owner_pid,
        "identity_verified": True,
        "process_start_marker": "owner-marker",
    }
    child_identity: dict[str, object] = {
        "pid": child_pid,
        "identity_verified": True,
        "process_start_marker": "child-marker",
    }
    store.start(
        trade_date="2026-08-03",
        owner_pid=owner_pid,
        owner_identity=owner_identity,
        child_pid=child_pid,
        child_identity=child_identity,
    )
    payload = store.read()
    assert payload is not None
    payload["updated_at"] = "2026-01-01T00:00:00+08:00"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return store, owner_identity, child_identity


def test_stale_verified_alive_owner_and_child_remain_blocked(monkeypatch, tmp_path: Path) -> None:
    store, owner_identity, child_identity = _stale_manifest(tmp_path)

    def fake_identity(pid: int) -> dict[str, object]:
        is_owner = int(pid) == int(owner_identity["pid"])
        return {
            "pid": int(pid),
            "alive": True,
            "identity_verified": True,
            "process_start_marker": owner_identity["process_start_marker"] if is_owner else child_identity["process_start_marker"],
        }

    monkeypatch.setattr(runtime, "process_identity", fake_identity)
    recovered = RunManifestStore.recover_abandoned(
        tmp_path,
        stale_after_seconds=60,
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    assert len(recovered) == 1
    payload = store.read()
    assert payload is not None
    assert payload["status"] == "TERMINATION_UNCONFIRMED"
    assert payload["recovery"]["owner_identity_state"] == runtime.PROCESS_IDENTITY_ALIVE
    assert payload["recovery"]["child_identity_state"] == runtime.PROCESS_IDENTITY_ALIVE
    assert payload["recovery"]["termination_unconfirmed"] is True


def test_stale_dead_owner_live_child_cannot_be_abandoned(monkeypatch, tmp_path: Path) -> None:
    store, owner_identity, child_identity = _stale_manifest(tmp_path)

    def fake_identity(pid: int) -> dict[str, object]:
        is_owner = int(pid) == int(owner_identity["pid"])
        return {
            "pid": int(pid),
            "alive": not is_owner,
            "identity_verified": True,
            "process_start_marker": owner_identity["process_start_marker"] if is_owner else child_identity["process_start_marker"],
        }

    monkeypatch.setattr(runtime, "process_identity", fake_identity)
    # Avoid touching a real process; the post-termination identity check must
    # still see the child alive and keep the manifest blocked.
    monkeypatch.setattr(runtime, "terminate_process_tree", lambda *args, **kwargs: None)
    recovered = RunManifestStore.recover_abandoned(
        tmp_path,
        stale_after_seconds=60,
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    assert len(recovered) == 1
    payload = store.read()
    assert payload is not None
    assert payload["status"] == "TERMINATION_UNCONFIRMED"
    assert payload["recovery"]["owner_identity_state"] == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
    assert payload["recovery"]["child_identity_state"] == runtime.PROCESS_IDENTITY_ALIVE
    assert payload["recovery"]["child_verified_dead"] is False


def test_only_verified_dead_owner_and_child_can_be_abandoned(monkeypatch, tmp_path: Path) -> None:
    store, owner_identity, child_identity = _stale_manifest(tmp_path)

    def fake_identity(pid: int) -> dict[str, object]:
        is_owner = int(pid) == int(owner_identity["pid"])
        marker = owner_identity["process_start_marker"] if is_owner else child_identity["process_start_marker"]
        return {"pid": int(pid), "alive": False, "identity_verified": True, "process_start_marker": marker}

    monkeypatch.setattr(runtime, "process_identity", fake_identity)
    recovered = RunManifestStore.recover_abandoned(
        tmp_path,
        stale_after_seconds=60,
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    assert len(recovered) == 1
    payload = store.read()
    assert payload is not None
    assert payload["status"] == "ABANDONED"
    assert payload["recovery"]["child_verified_dead"] is True


def _termination_blocker(
    root: Path,
    *,
    owner_pid: int = 101,
    child_pid: int = 202,
) -> tuple[RunManifestStore, dict[str, object], dict[str, object]]:
    store = RunManifestStore(root / "run" / "manifest.json", run_id="run")
    owner_identity: dict[str, object] = {
        "pid": owner_pid,
        "identity_verified": True,
        "process_start_marker": "owner-marker",
    }
    child_identity: dict[str, object] = {
        "pid": child_pid,
        "identity_verified": True,
        "process_start_marker": "child-marker",
    }
    store.start(
        trade_date="2026-08-03",
        owner_pid=owner_pid,
        owner_identity=owner_identity,
        child_pid=child_pid,
        child_identity=child_identity,
    )
    store.finalize(ok=False, status="TERMINATION_UNCONFIRMED", reason="timeout")
    return store, owner_identity, child_identity


def test_termination_auditor_owner_alive_child_dead_remains_blocked(monkeypatch, tmp_path: Path) -> None:
    store, owner_identity, child_identity = _termination_blocker(tmp_path)

    def fake_identity(pid: int) -> dict[str, object]:
        if int(pid) == int(owner_identity["pid"]):
            return {
                "pid": int(pid),
                "alive": True,
                "identity_verified": True,
                "process_start_marker": owner_identity["process_start_marker"],
            }
        return {
            "pid": int(pid),
            "alive": False,
            "identity_verified": True,
            "process_start_marker": child_identity["process_start_marker"],
        }

    monkeypatch.setattr(runtime, "process_identity", fake_identity)
    outcomes = RunManifestStore.audit_termination_unconfirmed(tmp_path)

    assert len(outcomes) == 1
    assert outcomes[0]["resolved"] is False
    assert outcomes[0]["reason"] == "owner_still_alive"
    assert outcomes[0]["owner_identity_state"] == runtime.PROCESS_IDENTITY_ALIVE
    assert outcomes[0]["child_identity_state"] == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
    payload = store.read()
    assert payload is not None
    assert payload["status"] == "TERMINATION_UNCONFIRMED"
    assert payload["resolution"] is None


def test_termination_auditor_owner_unknown_child_dead_remains_blocked(monkeypatch, tmp_path: Path) -> None:
    store, owner_identity, child_identity = _termination_blocker(tmp_path)

    def fake_identity(pid: int) -> dict[str, object]:
        if int(pid) == int(owner_identity["pid"]):
            return {
                "pid": int(pid),
                "alive": False,
                "identity_verified": False,
                "process_start_marker": owner_identity["process_start_marker"],
            }
        return {
            "pid": int(pid),
            "alive": False,
            "identity_verified": True,
            "process_start_marker": child_identity["process_start_marker"],
        }

    monkeypatch.setattr(runtime, "process_identity", fake_identity)
    outcomes = RunManifestStore.audit_termination_unconfirmed(tmp_path)

    assert len(outcomes) == 1
    assert outcomes[0]["resolved"] is False
    assert outcomes[0]["reason"] == "owner_identity_query_unverified"
    assert outcomes[0]["owner_identity_state"] == runtime.PROCESS_IDENTITY_UNKNOWN
    assert outcomes[0]["child_identity_state"] == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
    payload = store.read()
    assert payload is not None
    assert payload["status"] == "TERMINATION_UNCONFIRMED"
    assert payload["resolution"] is None


@pytest.mark.skipif(os.name != "nt", reason="Windows OpenProcess identity contract")
def test_windows_dead_owner_and_child_are_verified_after_handles_close(tmp_path: Path) -> None:
    """Exercise the real OpenProcess ERROR_INVALID_PARAMETER death proof."""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(0.4)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(2)
    ]
    try:
        captured: list[dict[str, object]] = []
        deadline = time.monotonic() + 3.0
        while len(captured) != len(processes) and time.monotonic() < deadline:
            captured = [runtime.process_identity(process.pid) for process in processes]
            if len(captured) != len(processes) or not all(
                item.get("alive") is True and item.get("identity_verified") is True
                for item in captured
            ):
                time.sleep(0.01)
        assert len(captured) == 2
        assert all(item.get("alive") is True for item in captured)
        assert all(item.get("identity_verified") is True for item in captured)
        for process in processes:
            assert process.wait(timeout=3) is not None
            # Explicitly close the last Popen process handle before auditing;
            # otherwise a surviving user-mode handle can make OpenProcess
            # return a dead process object instead of ERROR_INVALID_PARAMETER.
            process._handle.Close()  # type: ignore[attr-defined]

        owner_pid, child_pid = (process.pid for process in processes)
        store = RunManifestStore(tmp_path / "run" / "manifest.json", run_id="run")
        store.start(
            trade_date="2026-08-03",
            owner_pid=owner_pid,
            owner_identity=captured[0],
            child_pid=child_pid,
            child_identity=captured[1],
        )
        store.finalize(ok=False, status="TERMINATION_UNCONFIRMED", reason="timeout")

        assert runtime.process_identity_state(owner_pid, expected_identity=captured[0]) == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
        assert runtime.process_identity_state(child_pid, expected_identity=captured[1]) == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
        outcomes = RunManifestStore.resolve_unconfirmed_terminations(tmp_path)
        assert len(outcomes) == 1
        assert outcomes[0]["resolved"] is True
        assert outcomes[0]["owner_identity_state"] == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
        assert outcomes[0]["child_identity_state"] == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
            handle = getattr(process, "_handle", None)
            if handle is not None:
                try:
                    handle.Close()
                except Exception:
                    pass


@pytest.mark.skipif(os.name != "nt", reason="Windows GetLastError contract")
@pytest.mark.parametrize("error_code", [5, 87, 6])
def test_windows_open_process_error_is_read_immediately_and_fail_closed(
    monkeypatch,
    error_code: int,
) -> None:
    class _Callable:
        def __init__(self, result: int) -> None:
            self.result = result

        def __call__(self, *_args):
            ctypes.set_last_error(error_code)
            return self.result

    class _Kernel:
        OpenProcess = _Callable(0)

    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: _Kernel())
    # ``process_identity`` imports ctypes locally; patching the module object
    # above therefore controls the exact OpenProcess/GetLastError call path.
    expected = {
        "pid": 12345,
        "identity_verified": True,
        "process_start_marker": "captured-marker",
    }
    actual = runtime.process_identity(12345, expected_identity=expected)
    state = runtime.process_identity_state(12345, expected_identity=expected)
    if error_code == 87:
        assert actual["alive"] is False
        assert actual["identity_verified"] is True
        assert state == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
    else:
        assert actual["alive"] is None
        assert actual["identity_verified"] is False
        assert state == runtime.PROCESS_IDENTITY_UNKNOWN


def test_termination_summary_is_not_a_second_audit_blocker(monkeypatch, tmp_path: Path) -> None:
    source_path = tmp_path / "source" / "manifest.json"
    source = RunManifestStore(source_path, run_id="source")
    owner_identity = {
        "pid": 101,
        "identity_verified": True,
        "process_start_marker": "source-owner",
    }
    child_identity = {
        "pid": 303,
        "identity_verified": True,
        "process_start_marker": "source-child",
    }
    source.start(
        trade_date="2026-08-03",
        owner_pid=101,
        owner_identity=owner_identity,
        child_pid=303,
        child_identity=child_identity,
    )
    source.finalize(
        ok=False,
        status="TERMINATION_UNCONFIRMED",
        reason="timeout",
    )
    summary = RunManifestStore(tmp_path / "summary" / "manifest.json", run_id="summary")
    summary.finalize(
        ok=False,
        status="FAILED_PREFLIGHT",
        reason="TERMINATION_UNCONFIRMED",
        termination_summary_record=True,
        blocker_refs=[str(source_path)],
    )

    def fake_identity(pid: int) -> dict[str, object]:
        marker = owner_identity["process_start_marker"] if int(pid) == 101 else child_identity["process_start_marker"]
        return {
            "pid": int(pid),
            "alive": False,
            "identity_verified": True,
            "process_start_marker": marker,
        }

    monkeypatch.setattr(runtime, "process_identity", fake_identity)
    outcomes = RunManifestStore.resolve_unconfirmed_terminations(tmp_path)
    assert [item["path"] for item in outcomes] == [str(source_path)]
    assert outcomes[0]["resolved"] is True
    assert outcomes[0]["owner_identity_state"] == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
    assert outcomes[0]["child_identity_state"] == runtime.PROCESS_IDENTITY_VERIFIED_DEAD
    assert summary.read()["status"] == "FAILED_PREFLIGHT"
    assert RunManifestStore.resolve_unconfirmed_terminations(tmp_path) == []


@pytest.mark.skipif(os.name != "nt", reason="msvcrt byte-range lock contract is Windows-specific")
def test_run_lock_cross_process_second_owner_is_lockheld(tmp_path: Path) -> None:
    lock_path = tmp_path / "cross-process.lock"
    module_path = ROOT / "rust_core" / "src"
    scripts_path = ROOT / "scripts"
    holder = tmp_path / "holder.py"
    holder.write_text(
        textwrap.dedent(
            f"""
            import sys, time
            sys.path.insert(0, {str(scripts_path)!r})
            from _paths import add_project_paths
            add_project_paths()
            sys.path.insert(0, {str(module_path)!r})
            from a_share_scanner.production_runtime import RunLock
            with RunLock(sys.argv[1]):
                print('HELD', flush=True)
                time.sleep(1.5)
            """
        ),
        encoding="utf-8",
    )
    contender = tmp_path / "contender.py"
    contender.write_text(
        textwrap.dedent(
            f"""
            import sys
            sys.path.insert(0, {str(scripts_path)!r})
            from _paths import add_project_paths
            add_project_paths()
            sys.path.insert(0, {str(module_path)!r})
            from a_share_scanner.production_runtime import LockHeldError, RunLock
            try:
                RunLock(sys.argv[1]).acquire()
            except LockHeldError:
                print('LOCKHELD')
                raise SystemExit(0)
            raise SystemExit('second process acquired the Windows lock')
            """
        ),
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [sys.executable, str(holder), str(lock_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == "HELD"
        result = subprocess.run(
            [sys.executable, str(contender), str(lock_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "LOCKHELD"
    finally:
        process.wait(timeout=10)
