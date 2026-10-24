from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
PERIODIC_SCRIPT = REPO_ROOT / "rust_core" / "scripts" / "run_mt5_periodic_sync.py"


def _load_periodic_module():
    sys.path.insert(0, str(PERIODIC_SCRIPT.parent))
    spec = importlib.util.spec_from_file_location(
        "run_mt5_periodic_sync_code_health", PERIODIC_SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _begin_official_transaction(
    root: Path, *, label: str, group: dict[str, str], value: str
):
    from chan_recursive_engine.pipeline import official_same_level_delivery as official

    return official._begin_publish_transaction(
        root,
        stub="X",
        label=label,
        payloads={"payload": ("official.json", {"value": value})},
        order=("payload",),
        transaction_group=group,
    )


def test_publication_group_recovers_all_roots_before_decision_and_keeps_all_after_decision(
    tmp_path: Path,
) -> None:
    from chan_recursive_engine.pipeline import official_same_level_delivery as official
    from mt5_sync_support.sidepath_transaction import (
        SidepathPublicationTransaction,
        cleanup_transaction_group,
        commit_transaction_group,
        create_transaction_group,
        recover_incomplete_sidepath_transactions,
    )

    local = tmp_path / "local"
    mt5 = tmp_path / "mt5"
    local.mkdir()
    mt5.mkdir()
    local_file = local / "official.json"
    mt5_file = mt5 / "official.json"
    state_file = local / "state.json"
    for path in (local_file, mt5_file, state_file):
        path.write_text(json.dumps({"value": "old"}), encoding="utf-8")

    # A parent-process interruption before the group decision rolls official
    # local/MT5 files and the outer state transaction back to one old generation.
    rollback_group = create_transaction_group(local, stub="X")
    local_tx = _begin_official_transaction(
        local, label="official_same_level_output", group=rollback_group, value="new"
    )
    mt5_tx = _begin_official_transaction(
        mt5, label="official_same_level_mt5", group=rollback_group, value="new"
    )
    outer = SidepathPublicationTransaction(local, stub="X", label="production")
    outer.bind_transaction_group(rollback_group)
    state_stage = outer.stage_json(state_file, {"value": "new"})
    official._commit_publish_transaction(local_tx)
    official._commit_publish_transaction(mt5_tx)
    outer.commit([(state_stage, state_file)])

    local_recovery = recover_incomplete_sidepath_transactions(
        local, stub="X", force_live=True
    )
    mt5_recovery = recover_incomplete_sidepath_transactions(
        mt5, stub="X", force_live=True
    )
    assert local_recovery["recovered"] == 2
    assert mt5_recovery["recovered"] == 1
    assert json.loads(local_file.read_text(encoding="utf-8"))["value"] == "old"
    assert json.loads(mt5_file.read_text(encoding="utf-8"))["value"] == "old"
    assert json.loads(state_file.read_text(encoding="utf-8"))["value"] == "old"

    # Once the single durable decision exists, recovery retains every new
    # destination even when no in-memory transaction object survives.
    commit_group = create_transaction_group(local, stub="X")
    local_tx = _begin_official_transaction(
        local, label="official_same_level_output", group=commit_group, value="committed"
    )
    mt5_tx = _begin_official_transaction(
        mt5, label="official_same_level_mt5", group=commit_group, value="committed"
    )
    outer = SidepathPublicationTransaction(local, stub="X", label="production")
    outer.bind_transaction_group(commit_group)
    state_stage = outer.stage_json(state_file, {"value": "committed"})
    official._commit_publish_transaction(local_tx)
    official._commit_publish_transaction(mt5_tx)
    outer.commit([(state_stage, state_file)])
    commit_transaction_group(commit_group)

    local_recovery = recover_incomplete_sidepath_transactions(
        local, stub="X", force_live=True
    )
    mt5_recovery = recover_incomplete_sidepath_transactions(
        mt5, stub="X", force_live=True
    )
    assert local_recovery["committed_cleaned"] == 2
    assert mt5_recovery["committed_cleaned"] == 1
    assert json.loads(local_file.read_text(encoding="utf-8"))["value"] == "committed"
    assert json.loads(mt5_file.read_text(encoding="utf-8"))["value"] == "committed"
    assert json.loads(state_file.read_text(encoding="utf-8"))["value"] == "committed"
    cleanup_transaction_group(commit_group)


def test_delivery_publication_imports_without_rust_core_on_fresh_pythonpath() -> None:
    delivery_src = REPO_ROOT / "delivery" / "src"
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(delivery_src)
    probe = subprocess.run(
        [
            sys.executable,
            "-S",
            "-c",
            (
                "import sys; "
                "from chan_recursive_engine.pipeline import "
                "official_same_level_delivery as official; "
                "from chan_recursive_engine.pipeline import "
                "publication_transaction as transaction; "
                "assert official.SidepathPublicationTransaction is "
                "transaction.SidepathPublicationTransaction; "
                "assert not any('rust_core' in p.replace('\\\\', '/') "
                "for p in sys.path)"
            ),
        ],
        cwd=str(REPO_ROOT),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr or probe.stdout


def test_committed_cleanup_interruption_keeps_wal_and_next_recovery_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module
    from mt5_sync_support.sidepath_transaction import (
        SidepathPublicationTransaction,
        recover_incomplete_sidepath_transactions,
    )

    destination = tmp_path / "state.json"
    destination.write_text('{"value":"old"}', encoding="utf-8")
    tx = SidepathPublicationTransaction(tmp_path, stub="X", label="cleanup_order")
    staged = tx.stage_json(destination, {"value": "new"})
    tx.commit([(staged, destination)])
    real_unlink = Path.unlink
    interrupted = False

    def interrupt_last_wal(path: Path, *args, **kwargs) -> None:
        nonlocal interrupted
        if path == tx._journal_path and not interrupted:
            interrupted = True
            raise PermissionError("simulated cleanup interruption")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", interrupt_last_wal)
    with pytest.raises(OSError, match="cleanup interruption"):
        tx.finalize()
    assert json.loads(destination.read_text(encoding="utf-8"))["value"] == "new"
    assert tx.rollback_dir.exists()
    assert (tx.rollback_dir / "transaction_journal.json").is_file()
    persisted = json.loads(
        (tx.rollback_dir / "transaction_journal.json").read_text(encoding="utf-8")
    )
    assert persisted["status"] == "committed"

    monkeypatch.setattr(Path, "unlink", real_unlink)
    recovered = recover_incomplete_sidepath_transactions(
        tmp_path, stub="X", force_live=True
    )
    assert recovered["committed_cleaned"] == 1
    assert json.loads(destination.read_text(encoding="utf-8"))["value"] == "new"
    assert not tx.rollback_dir.exists()
    assert transaction_module is sys.modules["mt5_sync_support.sidepath_transaction"]


def test_manifest_atomic_write_keeps_latest_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    periodic = _load_periodic_module()
    manifest = {"ok": 1, "failed": 0}
    latest, cycle = periodic._prepare_cycle_manifest_paths(manifest, tmp_path, 1)
    latest.write_text("old-valid-manifest", encoding="utf-8")
    real_replace = periodic.os.replace

    def fail_latest(source: str | Path, destination: str | Path) -> None:
        if Path(destination) == latest:
            raise PermissionError("latest is locked")
        real_replace(source, destination)

    monkeypatch.setattr(periodic.os, "replace", fail_latest)
    with pytest.raises(PermissionError, match="latest is locked"):
        periodic._persist_cycle_manifest(manifest)
    assert latest.read_text(encoding="utf-8") == "old-valid-manifest"
    assert json.loads(cycle.read_text(encoding="utf-8"))["ok"] == 1
    assert not list(tmp_path.rglob("*.tmp"))


def test_atomic_json_replace_failure_preserves_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.io as io_module

    destination = tmp_path / "state.json"
    destination.write_text('{"value":"old"}', encoding="utf-8")

    def fail_replace(*_args, **_kwargs):
        raise PermissionError("destination is locked")

    monkeypatch.setattr(io_module, "_replace_path_with_retry", fail_replace)
    with pytest.raises(PermissionError, match="destination is locked"):
        io_module._write_json_atomic(destination, {"value": "new"})
    assert json.loads(destination.read_text(encoding="utf-8"))["value"] == "old"
    assert not list(tmp_path.glob("*.tmp"))


def test_explicit_mt5_path_is_rejected_and_only_auto_discovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.io as io_module

    terminal = tmp_path / "terminal"
    files_dir = terminal / "MQL5" / "Files"
    files_dir.mkdir(parents=True)
    missing = tmp_path / "missing"
    monkeypatch.delenv("MT5_FILES_DIR", raising=False)
    monkeypatch.setattr(io_module, "_discover_mt5_terminal_roots", lambda: [terminal])

    with pytest.raises(FileNotFoundError, match="explicit config"):
        io_module.resolve_mt5_files_dir(missing)
    monkeypatch.setenv("MT5_FILES_DIR", str(missing))
    with pytest.raises(FileNotFoundError, match="explicit MT5_FILES_DIR"):
        io_module.resolve_mt5_files_dir("AUTO")
    monkeypatch.delenv("MT5_FILES_DIR", raising=False)
    assert io_module.resolve_mt5_files_dir("AUTO") == files_dir.resolve()
