from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
VER5_SRC = ROOT.parents[1] / "delivery" / "src"
for path in (SRC, VER5_SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def _win32_sharing_violation() -> PermissionError:
    error = PermissionError("simulated Windows sharing violation")
    setattr(error, "winerror", 32)
    return error


def test_post_publish_receipt_failure_rolls_back_all_rename_journals(
    tmp_path: Path,
) -> None:
    from chan_recursive_engine.pipeline import official_same_level_delivery as official
    from mt5_sync_support import higher_level

    symbol_dir = tmp_path / "symbol"
    mt5_dir = tmp_path / "mt5"
    symbol_dir.mkdir()
    mt5_dir.mkdir()
    stub = "XAUUSD_KL_TYPE_K_1M"
    old_local = symbol_dir / f"{stub}_L1.json"
    old_mt5 = mt5_dir / f"{stub}_L1.json"
    old_state = symbol_dir / f"{stub}_state.json"
    old_audit = symbol_dir / "sidepath_audit" / f"{stub}_manifest.json"
    retained_full = symbol_dir / f"{stub}_L0_to_L4_full.json"
    old_files = {
        old_local: b"old-local",
        old_mt5: b"old-mt5",
        old_state: b"old-state",
        old_audit: b"old-audit",
        retained_full: b"old-retained-full" * 100,
    }
    for path, payload in old_files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    # Simulate the real publisher's local/MT5 transactions and keep their
    # rollback names alive while the outer state/audit transaction proceeds.
    local_tx = official._begin_publish_transaction(
        symbol_dir,
        stub=stub,
        label="journal_local",
        payloads={"level": (old_local.name, {"new": "local"})},
        order=("level",),
    )
    mt5_tx = official._begin_publish_transaction(
        mt5_dir,
        stub=stub,
        label="journal_mt5",
        payloads={"level": (old_mt5.name, {"new": "mt5"})},
        order=("level",),
    )
    official._commit_publish_transaction(local_tx)
    official._commit_publish_transaction(mt5_tx)
    publication_journal = {
        "transactions": (local_tx, mt5_tx),
        "journal_dir": "",
    }

    state_stage = tmp_path / "state_stage.json"
    audit_stage = tmp_path / "audit_stage.json"
    state_stage.write_bytes(b"new-state")
    audit_stage.write_bytes(b"new-audit")
    commit_journal = higher_level._begin_commit_journal(symbol_dir, stub=stub)
    higher_level._commit_staged_files(
        commit_journal,
        [
            (audit_stage, old_audit),
            (state_stage, old_state),
        ],
    )

    # Failure is injected at the receipt boundary after publisher + state/audit
    # commits.  Both journals must restore every previous byte.
    try:
        raise RuntimeError("injected receipt commit failure")
    except RuntimeError:
        higher_level._rollback_commit_journal(commit_journal)
        official._rollback_publication_journal(publication_journal)

    for path, payload in old_files.items():
        assert path.read_bytes() == payload
    assert commit_journal["rollback_bytes_on_disk"] == 0
    assert commit_journal["rollback_method_counts"]["rename"] == 2
    assert not list(symbol_dir.glob(f".{stub}.production_rollback.*"))
    assert not list(symbol_dir.glob(f".{stub}.journal_local.rollback.*"))
    assert not list(mt5_dir.glob(f".{stub}.journal_mt5.rollback.*"))


def test_official_publish_retries_win32_sharing_violation_on_staged_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_recursive_engine.pipeline.publication_transaction as transaction_module
    from chan_recursive_engine.pipeline import official_same_level_delivery as official

    destination = tmp_path / "payload.json"
    destination.write_bytes(b"old")
    transaction = official._begin_publish_transaction(
        tmp_path,
        stub="X",
        label="win32_retry",
        payloads={"payload": (destination.name, {"value": "new"})},
        order=("payload",),
    )
    staged = Path(transaction["stage_dir"]) / destination.name
    real_replace = transaction_module.os.replace
    staged_calls = 0

    def flaky_replace(source: Path, target: Path) -> None:
        nonlocal staged_calls
        if source == staged and target == destination:
            staged_calls += 1
            if staged_calls <= 2:
                raise _win32_sharing_violation()
        real_replace(source, target)

    monkeypatch.setattr(transaction_module.os, "replace", flaky_replace)
    monkeypatch.setattr(transaction_module.time, "sleep", lambda _seconds: None)
    official._commit_publish_transaction(transaction)
    try:
        assert staged_calls == 3
        assert json.loads(destination.read_text(encoding="utf-8")) == {"value": "new"}
    finally:
        official._finalize_publish_transaction(transaction)


def test_official_publish_does_not_retry_non_win32_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_recursive_engine.pipeline.publication_transaction as transaction_module
    from chan_recursive_engine.pipeline import official_same_level_delivery as official

    destination = tmp_path / "payload.json"
    destination.write_bytes(b"old")
    transaction = official._begin_publish_transaction(
        tmp_path,
        stub="X",
        label="non_win32",
        payloads={"payload": (destination.name, {"value": "new"})},
        order=("payload",),
    )
    staged = Path(transaction["stage_dir"]) / destination.name
    real_replace = transaction_module.os.replace
    staged_calls = 0

    def denied_replace(source: Path, target: Path) -> None:
        nonlocal staged_calls
        if source == staged and target == destination:
            staged_calls += 1
            error = PermissionError("simulated access denied")
            setattr(error, "winerror", 5)
            raise error
        real_replace(source, target)

    monkeypatch.setattr(transaction_module.os, "replace", denied_replace)
    with pytest.raises(PermissionError, match="simulated access denied"):
        official._commit_publish_transaction(transaction)

    assert staged_calls == 1
    assert destination.read_bytes() == b"old"


def test_win32_retry_exhaustion_restores_old_file_and_retains_recovery_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_recursive_engine.pipeline.publication_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "payload.json"
    destination.write_bytes(b"old")
    source = tmp_path / "source.json"
    source.write_bytes(b"new")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="win32_exhausted")
    staged = tx.stage_file(source, destination)
    real_replace = transaction_module.os.replace
    staged_calls = 0

    def always_locked(source: Path, target: Path) -> None:
        nonlocal staged_calls
        if source == staged and target == destination:
            staged_calls += 1
            raise _win32_sharing_violation()
        real_replace(source, target)

    monkeypatch.setattr(transaction_module.time, "sleep", lambda _seconds: None)
    with pytest.raises(PermissionError, match="simulated Windows sharing violation"):
        tx.commit([(staged, destination)], replace_staged_file=always_locked)

    try:
        assert staged_calls == transaction_module.WIN32_RENAME_RETRIES
        assert destination.read_bytes() == b"old"
        assert tx.recovery_required is True
        assert tx.rollback_dir.exists()
        assert (tx.rollback_dir / "transaction_journal.json").is_file()
        assert (tx.rollback_dir / "recovery_journal.json").is_file()
    finally:
        tx.abort()


def test_win32_backup_rename_waits_past_old_200ms_window(tmp_path, monkeypatch):
    import chan_recursive_engine.pipeline.publication_transaction as module

    destination = tmp_path / "payload.json"
    destination.write_bytes(b"old")
    tx = module.SidepathPublicationTransaction(tmp_path, stub="DE40", label="backup_lock")
    staged = tx.stage_json(destination, {"value": "new"})
    real_replace = module.os.replace
    waited = 0.0
    backup_calls = 0

    def sleep(seconds):
        nonlocal waited
        waited += seconds

    def busy_reader(source, target):
        nonlocal backup_calls
        if Path(source) == destination and Path(target).parent == tx.rollback_dir:
            backup_calls += 1
            if waited < 0.6:
                raise _win32_sharing_violation()
        real_replace(source, target)

    monkeypatch.setattr(module.os, "replace", busy_reader)
    monkeypatch.setattr(module.time, "sleep", sleep)
    try:
        tx.commit([(staged, destination)])
        assert backup_calls > 5 and 0.6 <= waited <= 4.25
        assert json.loads(destination.read_text(encoding="utf-8")) == {"value": "new"}
        tx.abort()
        assert destination.read_bytes() == b"old"
    finally:
        tx.abort()


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows file-sharing semantics")
def test_win32_real_reader_lock_releases_before_retry_budget(tmp_path):
    import ctypes
    import threading
    from ctypes import wintypes
    import chan_recursive_engine.pipeline.publication_transaction as module

    source = tmp_path / "reader.json"
    target = tmp_path / "backup.json"
    source.write_bytes(b"published")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # Share reads/writes, but not deletion, as with MT5's shared JSON reader.
    handle = kernel.CreateFileW(str(source), 0x80000000, 0x1 | 0x2, None, 3, 0, None)
    assert handle != wintypes.HANDLE(-1).value, ctypes.get_last_error()
    release = threading.Timer(0.6, kernel.CloseHandle, args=(handle,))
    release.start()
    try:
        module._replace_with_win32_retry(source, target)
        assert target.read_bytes() == b"published"
        assert not source.exists()
    finally:
        release.join()


def test_state_commit_failure_rolls_back_reverse_rename_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mt5_sync_support import higher_level

    stub = "XAUUSD_KL_TYPE_K_1M"
    root = tmp_path / "symbol"
    root.mkdir()
    first = root / f"{stub}_state_1.json"
    second = root / f"{stub}_state_2.json"
    first.write_text("old-1", encoding="utf-8")
    second.write_text("old-2", encoding="utf-8")
    source1 = tmp_path / "stage_1.json"
    source2 = tmp_path / "stage_2.json"
    source1.write_text("new-1", encoding="utf-8")
    source2.write_text("new-2", encoding="utf-8")

    journal = higher_level._begin_commit_journal(root, stub=stub)
    real_replace = higher_level.os.replace
    failed = False

    def fail_second_once(source: str, destination: str) -> None:
        nonlocal failed
        if Path(destination).name == second.name and not failed:
            failed = True
            raise OSError("injected state commit failure")
        real_replace(source, destination)

    monkeypatch.setattr(higher_level.os, "replace", fail_second_once)
    with pytest.raises(OSError, match="injected state commit failure"):
        higher_level._commit_staged_files(
            journal,
            [(source1, first), (source2, second)],
        )

    assert first.read_text(encoding="utf-8") == "old-1"
    assert second.read_text(encoding="utf-8") == "old-2"
    recovery_dirs = list(root.glob(f".{stub}.production_rollback.*"))
    assert recovery_dirs
    assert (recovery_dirs[0] / "recovery_journal.json").is_file()


def _blocked_state(clock: int, *, lane: str) -> dict[str, object]:
    return {
        "schema_version": f"{lane}_state_v1",
        "last_clock": {"as_of_bar_seq": clock},
        "pending_blocked_gap_recovery": True,
        "observation_status": "blocked",
        "lane": lane,
    }


def test_blocked_barrier_equal_retry_rechecks_bsp_macd_and_prewatch_files(tmp_path: Path) -> None:
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    online = tmp_path / "online.json"
    macd = tmp_path / "macd.json"
    prewatch = tmp_path / "prewatch.json"
    states = {
        online: _blocked_state(7, lane="bsp"),
        macd: _blocked_state(7, lane="macd_early"),
        prewatch: _blocked_state(7, lane="macd_prewatch"),
    }
    # First retry may have only persisted the formal and early lanes.
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="blocked")
    tx.commit_blocked_barrier(
        online_state=states[online], online_state_path=online,
        macd_state=states[macd], macd_state_path=macd,
    )
    assert not prewatch.exists()
    tx2 = SidepathPublicationTransaction(tmp_path, stub="X", label="blocked")
    result = tx2.commit_blocked_barrier(
        online_state=states[online], online_state_path=online,
        macd_state=states[macd], macd_state_path=macd,
        prewatch_state=states[prewatch], prewatch_state_path=prewatch,
    )
    assert result["status"] == "blocked_barrier_committed"
    assert prewatch.is_file()
    tx3 = SidepathPublicationTransaction(tmp_path, stub="X", label="blocked")
    noop = tx3.commit_blocked_barrier(
        online_state=states[online], online_state_path=online,
        macd_state=states[macd], macd_state_path=macd,
        prewatch_state=states[prewatch], prewatch_state_path=prewatch,
    )
    assert noop["status"] == "blocked_barrier_noop"


def test_blocked_barrier_rename_and_rollback_fault_retains_recovery_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    online = tmp_path / "online.json"
    macd = tmp_path / "macd.json"
    online.write_text(json.dumps({"last_clock": {"as_of_bar_seq": 6}}), encoding="utf-8")
    macd.write_text(json.dumps({"last_clock": {"as_of_bar_seq": 6}}), encoding="utf-8")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="fault")
    real_replace = transaction_module.os.replace
    failed_commit = False
    failed_restore = False

    def fault_once(source: str | Path, destination: str | Path) -> None:
        nonlocal failed_commit, failed_restore
        source_path, destination_path = Path(source), Path(destination)
        if destination_path == macd and not failed_commit:
            failed_commit = True
            raise OSError("injected macd rename fault")
        if failed_commit and destination_path == online and source_path.parent == tx.rollback_dir and not failed_restore:
            failed_restore = True
            raise OSError("injected rollback fault")
        real_replace(source, destination)

    monkeypatch.setattr(transaction_module.os, "replace", fault_once)
    with pytest.raises(OSError, match="rollback failed|rename fault"):
        tx.commit_blocked_barrier(
            online_state=_blocked_state(7, lane="bsp"), online_state_path=online,
            macd_state=_blocked_state(7, lane="macd_early"), macd_state_path=macd,
        )
    assert (tx.rollback_dir / "recovery_journal.json").is_file()
    assert tx.rollback_dir.exists()
    recovery_dir = tx.rollback_dir

    # A retry recovers and cleans a fully restored rollback namespace before
    # allocating its own transaction namespace.
    retry = SidepathPublicationTransaction(tmp_path, stub="X", label="fault")
    assert not recovery_dir.exists()
    assert retry.rollback_dir != recovery_dir


def test_wal_entry_restore_failure_keeps_backup_journal_and_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "state.json"
    destination.write_text("old", encoding="utf-8")
    staged = tmp_path / "staged.json"
    staged.write_text("new", encoding="utf-8")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="wal")
    real_replace = transaction_module.os.replace
    restore_failed = False

    def fail_restore(source: str | Path, target: str | Path) -> None:
        nonlocal restore_failed
        source_path, target_path = Path(source), Path(target)
        if restore_failed is False and source_path.parent == tx.rollback_dir and target_path == destination:
            restore_failed = True
            raise OSError("injected restore failure")
        real_replace(source, target)

    tx.commit([(staged, destination)])
    monkeypatch.setattr(transaction_module.os, "replace", fail_restore)
    with pytest.raises(OSError, match="restore failure|recovery evidence"):
        tx.abort()
    assert tx.recovery_required is True
    assert tx.rollback_dir.exists()
    assert (tx.rollback_dir / "recovery_journal.json").is_file()
    assert any(path.name.endswith(destination.name) for path in tx.rollback_dir.iterdir())
    tx.close()
    assert tx.rollback_dir.exists()
    assert (tx.rollback_dir / "recovery_journal.json").is_file()


def test_new_transaction_recovers_incomplete_wal_after_process_interruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "state.json"
    destination.write_text("old", encoding="utf-8")
    staged = tmp_path / "staged.json"
    staged.write_text("new", encoding="utf-8")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="restart")
    real_replace = transaction_module.os.replace

    def interrupt_after_backup(source: str | Path, target: str | Path) -> None:
        source_path, target_path = Path(source), Path(target)
        real_replace(source, target)
        if source_path == destination and target_path.parent == tx.rollback_dir:
            raise KeyboardInterrupt("simulated process interruption")

    monkeypatch.setattr(transaction_module.os, "replace", interrupt_after_backup)
    with pytest.raises(KeyboardInterrupt):
        tx.commit([(staged, destination)])
    assert (tx.rollback_dir / "recovery_journal.json").is_file()
    # A fresh process/instance must repair the incomplete entry before use.
    monkeypatch.setattr(transaction_module.os, "replace", real_replace)
    recovered = SidepathPublicationTransaction(tmp_path, stub="X", label="restart")
    assert destination.read_text(encoding="utf-8") == "old"
    assert recovered.rollback_dir != tx.rollback_dir
    assert not tx.rollback_dir.exists()


def test_new_transaction_recovers_wal_even_when_recovery_marker_was_not_written(
    tmp_path: Path,
) -> None:
    """A crash between the pre-rename WAL and marker write is recoverable."""
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "state.json"
    destination.write_text("new", encoding="utf-8")
    rollback = tmp_path / ".X.restart_rollback.manual"
    rollback.mkdir()
    backup = rollback / "0000_state.json"
    backup.write_text("old", encoding="utf-8")
    journal = {
        "schema_version": "sidepath_transaction_wal_v1",
        "status": "active",
        "stub": "X",
        "transaction_label": "restart",
        "entries": [
            {
                "index": 0,
                "source": str(tmp_path / "stage_state.json"),
                "destination": str(destination),
                "backup": str(backup),
                "existed": True,
                "backup_created": True,
                "destination_replaced": True,
            }
        ],
    }
    (rollback / "transaction_journal.json").write_text(
        json.dumps(journal), encoding="utf-8"
    )
    # No recovery_journal.json exists: this is the crash window under test.
    recovered = SidepathPublicationTransaction(tmp_path, stub="X", label="restart")
    assert destination.read_text(encoding="utf-8") == "old"
    assert not rollback.exists()
    recovered.close()


def test_empty_constructor_rollback_namespace_is_safe_to_recover_and_restart(
    tmp_path: Path,
) -> None:
    """A crash after mkdir but before the first WAL must not brick startup."""

    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    empty_rollback = tmp_path / ".X.production_rollback.constructor-crash"
    empty_rollback.mkdir()
    # No journal/marker and no payload is the only recoverable empty state.
    restarted = SidepathPublicationTransaction(tmp_path, stub="X", label="production")
    assert not empty_rollback.exists()
    restarted.close()


def test_journalless_partial_rollback_evidence_is_unresolved_and_blocks_startup(
    tmp_path: Path,
) -> None:
    from mt5_sync_support.sidepath_transaction import (
        assert_recovery_summary_clean,
        recover_incomplete_sidepath_transactions,
    )

    rollback = tmp_path / ".X.production_rollback.partial"
    rollback.mkdir()
    # Zero-byte WAL plus a hidden temp file is evidence, not an empty
    # constructor namespace; it must remain for operator recovery.
    (rollback / "transaction_journal.json").write_bytes(b"")
    (rollback / ".transaction_journal.tmp").write_bytes(b"partial")
    summary = recover_incomplete_sidepath_transactions(tmp_path, stub="X")
    assert summary["unresolved"] == 1
    assert rollback.exists()
    with pytest.raises(RuntimeError, match="recovery unresolved"):
        assert_recovery_summary_clean(summary)


def test_new_destination_replace_interrupt_is_removed_only_after_digest_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful replace before its phase WAL reaches disk is reversible."""
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "new_state.json"
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="new_dest")
    staged = tx.stage_json(destination, {"new": True, "clock": 1})
    real_replace = transaction_module.os.replace

    def interrupt_after_real_replace(source: str | Path, target: str | Path) -> None:
        source_path, target_path = Path(source), Path(target)
        real_replace(source, target)
        if source_path == staged and target_path == destination:
            raise KeyboardInterrupt("replace completed before phase WAL")

    monkeypatch.setattr(transaction_module.os, "replace", interrupt_after_real_replace)
    # Simulate the crashed writer losing its in-process rollback opportunity;
    # the next instance must use the durable intended digest.
    monkeypatch.setattr(tx, "_restore_entries", lambda: None)
    with pytest.raises(KeyboardInterrupt):
        tx.commit([(staged, destination)])
    monkeypatch.setattr(transaction_module.os, "replace", real_replace)
    assert destination.exists()

    recovered = SidepathPublicationTransaction(tmp_path, stub="X", label="new_dest")
    assert not destination.exists()
    recovered.close()


def test_new_destination_digest_mismatch_fails_closed_and_keeps_wal(
    tmp_path: Path,
) -> None:
    from mt5_sync_support.sidepath_transaction import (
        _sha256_file,
        recover_incomplete_sidepath_transactions,
    )

    destination = tmp_path / "new_state.json"
    destination.write_text("attacker", encoding="utf-8")
    rollback = tmp_path / ".X.mismatch_rollback.manual"
    rollback.mkdir()
    intended = tmp_path / "intended.json"
    intended.write_text("intended", encoding="utf-8")
    payload = {
        "schema_version": "sidepath_transaction_wal_v1",
        "status": "failed",
        "phase": "recovery_pending",
        "pid": 0,
        "entries": [
            {
                "destination": str(destination),
                "backup": str(rollback / "0000_new_state.json"),
                "existed": False,
                "destination_replaced": False,
                "phase": "replacing",
                "intended_digest": _sha256_file(intended),
            }
        ],
    }
    (rollback / "transaction_journal.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    result = recover_incomplete_sidepath_transactions(tmp_path, stub="X")
    assert result["recovery_failed"] == 1
    assert destination.read_text(encoding="utf-8") == "attacker"
    assert rollback.exists()
    marker = json.loads((rollback / "recovery_journal.json").read_text(encoding="utf-8"))
    assert marker["phase"] == "recovery_failed"


def test_finalize_requires_durable_committed_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "state.json"
    destination.write_text("old", encoding="utf-8")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="finalize")
    staged = tx.stage_json(destination, {"new": True})
    tx.commit([(staged, destination)])
    real_write = transaction_module._write_json_atomic

    def fail_committed_phase(path: Path, payload: dict[str, object]) -> None:
        if payload.get("phase") == "committed":
            raise OSError("injected committed phase fsync failure")
        real_write(path, payload)

    monkeypatch.setattr(transaction_module, "_write_json_atomic", fail_committed_phase)
    with pytest.raises(OSError, match="committed phase fsync failure"):
        tx.finalize()
    assert tx.rollback_dir.exists()
    assert (tx.rollback_dir / "transaction_journal.json").is_file()


def test_wal_fsync_failure_propagates_and_retains_recovery_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "state.json"
    destination.write_text("old", encoding="utf-8")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="fsync")
    staged = tx.stage_json(destination, {"new": True})

    def fail_fsync(_fd: int) -> None:
        raise OSError("injected WAL fsync failure")

    monkeypatch.setattr(transaction_module.os, "fsync", fail_fsync)
    with pytest.raises(OSError, match="fsync failure"):
        tx.commit([(staged, destination)])
    assert tx.rollback_dir.exists()
    assert any(
        path.name == "transaction_journal.json"
        or path.name.startswith(".transaction_journal.json.")
        for path in tx.rollback_dir.iterdir()
    )
    assert tx.closed is False


def test_committed_cleanup_failure_never_rolls_back_on_next_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    destination = tmp_path / "state.json"
    destination.write_text("old", encoding="utf-8")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="cleanup")
    staged = tx.stage_json(destination, {"new": True})
    tx.commit([(staged, destination)])
    real_unlink = Path.unlink

    def fail_journal_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path in {tx._journal_path, tx._recovery_marker}:
            raise PermissionError("injected journal cleanup failure")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_journal_unlink)
    with pytest.raises(OSError, match="cleanup|injected"):
        tx.finalize()
    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert json.loads(destination.read_text(encoding="utf-8"))["new"] is True
    retry = SidepathPublicationTransaction(tmp_path, stub="X", label="cleanup")
    assert json.loads(destination.read_text(encoding="utf-8"))["new"] is True
    retry.close()


def test_explicit_recovery_scans_blocked_before_production_and_skips_live_writer(
    tmp_path: Path,
) -> None:
    from mt5_sync_support.sidepath_transaction import (
        SidepathPublicationTransaction,
        recover_incomplete_sidepath_transactions,
    )

    destination = tmp_path / "state.json"
    destination.write_text("old", encoding="utf-8")
    blocked = SidepathPublicationTransaction(tmp_path, stub="X", label="blocked_barrier")
    staged = blocked.stage_json(destination, {"new": "blocked"})
    blocked.commit([(staged, destination)])
    # A committed live writer is not an orphan and must not be rolled back by
    # an early production recovery scan.
    live_result = recover_incomplete_sidepath_transactions(tmp_path, stub="X")
    assert json.loads(destination.read_text(encoding="utf-8"))["new"] == "blocked"
    assert live_result["skipped_live"] >= 1
    # A normal constructor cannot continue over an active writer's WAL; the
    # caller must hold the outer guard (or wait for the writer) first.
    with pytest.raises(RuntimeError, match="recovery unresolved"):
        SidepathPublicationTransaction(tmp_path, stub="X", label="blocked_barrier")
    assert json.loads(destination.read_text(encoding="utf-8"))["new"] == "blocked"
    blocked.finalize()


def test_blocked_incomplete_wal_is_recovered_before_production_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import (
        SidepathPublicationTransaction,
        recover_incomplete_sidepath_transactions,
    )

    destination = tmp_path / "state.json"
    destination.write_text("old", encoding="utf-8")
    blocked = SidepathPublicationTransaction(tmp_path, stub="X", label="blocked_barrier")
    staged = blocked.stage_json(destination, {"blocked": True})
    real_replace = transaction_module.os.replace

    def interrupt_after_backup(source: str | Path, target: str | Path) -> None:
        source_path, target_path = Path(source), Path(target)
        real_replace(source, target)
        if source_path == destination and target_path.parent == blocked.rollback_dir:
            raise KeyboardInterrupt("blocked WAL interruption")

    monkeypatch.setattr(transaction_module.os, "replace", interrupt_after_backup)
    with pytest.raises(KeyboardInterrupt):
        blocked.commit([(staged, destination)])
    monkeypatch.setattr(transaction_module.os, "replace", real_replace)
    result = recover_incomplete_sidepath_transactions(tmp_path, stub="X")
    assert result["recovered"] == 1
    assert destination.read_text(encoding="utf-8") == "old"
    production = SidepathPublicationTransaction(tmp_path, stub="X", label="production")
    next_stage = production.stage_json(destination, {"production": True})
    production.commit([(next_stage, destination)])
    production.finalize()
    assert json.loads(destination.read_text(encoding="utf-8"))["production"] is True


def test_blocked_barrier_same_clock_different_tombstone_rewrites_state(
    tmp_path: Path,
) -> None:
    from mt5_sync_support.sidepath_transaction import SidepathPublicationTransaction

    online = tmp_path / "online.json"
    macd = tmp_path / "macd.json"
    prewatch = tmp_path / "prewatch.json"
    first = {
        path: {**_blocked_state(9, lane=lane), "tombstone": "first"}
        for path, lane in ((online, "bsp"), (macd, "macd_early"), (prewatch, "macd_prewatch"))
    }
    second = {
        path: {**_blocked_state(9, lane=lane), "tombstone": "second"}
        for path, lane in ((online, "bsp"), (macd, "macd_early"), (prewatch, "macd_prewatch"))
    }
    SidepathPublicationTransaction(tmp_path, stub="X", label="same_clock").commit_blocked_barrier(
        online_state=first[online], online_state_path=online,
        macd_state=first[macd], macd_state_path=macd,
        prewatch_state=first[prewatch], prewatch_state_path=prewatch,
    )
    changed = SidepathPublicationTransaction(tmp_path, stub="X", label="same_clock").commit_blocked_barrier(
        online_state=second[online], online_state_path=online,
        macd_state=second[macd], macd_state_path=macd,
        prewatch_state=second[prewatch], prewatch_state_path=prewatch,
    )
    assert changed["status"] == "blocked_barrier_committed"
    assert json.loads(online.read_text(encoding="utf-8"))["tombstone"] == "second"
    noop = SidepathPublicationTransaction(tmp_path, stub="X", label="same_clock").commit_blocked_barrier(
        online_state=second[online], online_state_path=online,
        macd_state=second[macd], macd_state_path=macd,
        prewatch_state=second[prewatch], prewatch_state_path=prewatch,
    )
    assert noop["status"] == "blocked_barrier_noop"
