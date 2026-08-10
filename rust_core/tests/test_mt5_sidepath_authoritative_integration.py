from __future__ import annotations

import sys
import inspect
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
VER5_SRC = ROOT.parents[1] / "delivery" / "src"
for path in (SRC, VER5_SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import mt5_sync_engine
from mt5_sync_support import higher_level, job
from mt5_sync_support.runtime_lock import Mt5RuntimeLock, SidepathRuntimeGuard


def _seg(idx: int, p1: float, p2: float) -> dict:
    return {
        "idx": idx,
        "name": f"seg{idx}",
        "t1": f"2026-01-01 00:0{idx - 1}:00",
        "p1": p1,
        "t2": f"2026-01-01 00:0{idx}:00",
        "p2": p2,
        "high": max(p1, p2),
        "low": min(p1, p2),
        "dir": "UP" if p2 > p1 else "DOWN",
        "is_sure": True,
    }


def _args(tmp_path: Path, mode: str) -> dict:
    return {
        "symbol": "EURUSD", "base_level": "1M",
        "output_dir": str(tmp_path / "local"), "mt5_dir": str(tmp_path / "mt5"),
        "rust_bin": "unused.exe", "window_days": 40, "overlap_days": 5,
        "fetch_chunk_days": 14, "max_depth": 2,
        "start_date": "2026-01-01", "end_date": "2026-01-02",
        "rust_timeout_seconds": 30, "fetch_chunk_timeout_seconds": 1,
        "auxiliary_enabled": False, "higher_level_engine": mode,
    }


def _patch_l0_pipeline(monkeypatch, l0_segments: list[dict]) -> None:
    rows = [
        {"time": "2026-01-01 00:00:00", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 1},
        {"time": "2026-01-01 00:01:00", "open": 2, "high": 2, "low": 1, "close": 1, "volume": 1},
    ]
    monkeypatch.setattr(job, "fetch_mt5_klines_chunked", lambda *a, **k: rows)
    monkeypatch.setattr(job, "run_cache_filter", lambda *a, **k: rows)
    monkeypatch.setattr(job, "run_rust_l0", lambda *a, **k: {"segments": l0_segments})


def test_authoritative_sidepath_skips_legacy_l1_l2_and_returns_l0_to_l4_counts(tmp_path, monkeypatch) -> None:
    l0 = [_seg(1, 1, 2), _seg(2, 2, 1), _seg(3, 1, 3)]
    _patch_l0_pipeline(monkeypatch, l0)
    monkeypatch.setattr(job, "run_python_l1l2", lambda *a, **k: (_ for _ in ()).throw(AssertionError("legacy must not run")))
    captured = {}

    def fake_sidepath(segments, **kwargs):
        captured["segments"] = list(segments)
        captured.update(kwargs)
        return {
            "status": "published", "counts": {"L0": 3, "L1": 1, "L2": 0, "L3": 0, "L4": 0},
            "manifest_path": str(tmp_path / "manifest.json"),
            "quality_gate": {"sidepath_core_stable": True},
                "published_paths": {
                    "local:L1": str(tmp_path / "L1.json"),
                    "local:bsp_events": str(tmp_path / "bsp_events.json"),
            },
            "signal_status": "ok",
            "signal_failures": {},
        }

    monkeypatch.setattr(mt5_sync_engine, "run_sidepath_high_level", fake_sidepath)
    result = mt5_sync_engine.process_symbol(_args(tmp_path, "sidepath"))

    assert result["status"] == "ok"
    assert result["ok"] is True
    assert [result[f"L{i}"] for i in range(5)] == [3, 1, 0, 0, 0]
    assert result["authoritative_higher_level_engine"] == "sidepath_same_level"
    assert result["auxiliary_status"] == "ok"
    assert captured["mode"] == "sidepath"
    assert "bsp_live_enabled" not in captured
    assert "ea_signal_enabled" not in captured
    # The final fetched row has no strictly later-row closure proof and is
    # excluded from both MACD/BSP and the online decision clock.
    assert len(captured["klines"]) == 1
    assert len(captured["segments"]) == 3
    assert result["manifest"]["actual_range"]["end"] == "2026-01-01 00:00:00"
    assert result["manifest"]["files"]["local_bsp_events_json"].endswith("bsp_events.json")
    assert {
        "kline_snapshot_load",
        "overlay_merge",
        "closed_view_build",
        "analysis_slice",
        "cache_generation_commit",
    } <= set(result["stage_timing"])
    assert result["contract_validation_calls"] == 0


def test_shadow_keeps_legacy_official_and_runs_sidepath_only_for_audit(tmp_path, monkeypatch) -> None:
    l0 = [_seg(1, 1, 2), _seg(2, 2, 1), _seg(3, 1, 3)]
    _patch_l0_pipeline(monkeypatch, l0)
    legacy_called = {"value": False}

    def fake_legacy(*args, **kwargs):
        legacy_called["value"] = True
        return {
            "l1_projection": {"final_l1_segments": [l0[0]]},
            "l2_projection": {"final_l2_segments": []},
            "segment_provenance": {},
        }

    monkeypatch.setattr(job, "run_python_l1l2", fake_legacy)
    monkeypatch.setattr(
        mt5_sync_engine,
        "run_sidepath_high_level",
        lambda *a, **k: {
            "status": "complete", "counts": {"L0": 3, "L1": 1, "L2": 0, "L3": 0, "L4": 0},
            "manifest_path": str(tmp_path / "shadow.json"), "quality_gate": {}, "published_paths": {},
        },
    )
    result = mt5_sync_engine.process_symbol(_args(tmp_path, "shadow"))
    assert result["status"] == "ok"
    assert legacy_called["value"] is True
    assert result["authoritative_higher_level_engine"] == "legacy"
    assert result["high_level_engine_status"] == "complete"


def test_process_symbol_recovers_before_unlocked_state_reads_and_invalidates_stable_shortcut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module

    calls: list[object] = []

    def recover(root, *, stub, force_live=False, **kwargs):
        calls.append(("recover", Path(root), stub, force_live))
        return {
            "scanned": 1,
            "recovered": 1,
            "committed_cleaned": 0,
            "cleanup_pending": 0,
            "recovery_failed": 0,
            "skipped_live": 0,
            "unresolved": 0,
            "active": 0,
        }

    def unlocked(args):
        guard = args.get("_sidepath_runtime_guard")
        calls.append(("unlocked", bool(getattr(guard, "recovery_happened", False))))
        return {"status": "ok", "ok": True}

    monkeypatch.setattr(transaction_module, "recover_incomplete_sidepath_transactions", recover)
    monkeypatch.setattr(mt5_sync_engine, "_process_symbol_unlocked", unlocked)
    result = mt5_sync_engine.process_symbol(_args(tmp_path, "sidepath"))

    assert result["ok"] is True
    assert calls[0][0] == "recover"
    assert calls[0][3] is True
    assert calls[1] == ("unlocked", True)


def test_process_symbol_fails_closed_on_recovery_failure_before_business_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mt5_sync_support.sidepath_transaction as transaction_module

    called = {"value": False}

    monkeypatch.setattr(
        transaction_module,
        "recover_incomplete_sidepath_transactions",
        lambda *a, **k: {
            "scanned": 1,
            "recovered": 0,
            "committed_cleaned": 0,
            "cleanup_pending": 0,
            "recovery_failed": 1,
            "skipped_live": 0,
            "unresolved": 0,
            "active": 0,
        },
    )

    def unlocked(_args):
        called["value"] = True
        raise AssertionError("business path must not run")

    monkeypatch.setattr(mt5_sync_engine, "_process_symbol_unlocked", unlocked)
    with pytest.raises(RuntimeError, match="recovery unresolved"):
        mt5_sync_engine.process_symbol(_args(tmp_path, "sidepath"))
    assert called["value"] is False


def test_runtime_guard_factory_rejects_direct_or_forged_instances(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        SidepathRuntimeGuard(  # type: ignore[call-arg]
            symbol_dir=tmp_path,
            stub="X",
            runtime_lock=None,
            _token=object(),
        )

    forged = object.__new__(SidepathRuntimeGuard)
    with pytest.raises(RuntimeError, match="guard"):
        forged.assert_scope(tmp_path, "X")


def test_runtime_guard_requires_its_own_recovery_before_high_level_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard = SidepathRuntimeGuard.create(tmp_path / "symbol", tmp_path / "mt5", "X")
    guard.acquire()
    try:
        monkeypatch.setattr(
            higher_level,
            "_run_sidepath_high_level_unlocked",
            lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError("unlocked business path must not run")
            ),
        )
        with pytest.raises(RuntimeError, match="recovery"):
            higher_level.run_sidepath_high_level(
                [],
                symbol="X",
                base_level="1M",
                stub="X",
                symbol_dir=tmp_path / "symbol",
                mt5_dir=tmp_path / "mt5",
                mode="sidepath",
                _runtime_guard=guard,
            )
    finally:
        guard.release()


def test_runtime_guard_factory_records_read_only_recovery_summary(tmp_path: Path) -> None:
    guard = SidepathRuntimeGuard.create(tmp_path / "symbol", tmp_path / "mt5", "X")
    guard.acquire()
    try:
        guard.recover_and_validate(tmp_path / "symbol", "X")
        assert guard.recovery_summary["scanned"] == 0
        with pytest.raises(TypeError):
            guard.recovery_summary["active"] = 1  # type: ignore[index]
        with pytest.raises((AttributeError, TypeError)):
            guard.recovery_summary = {}  # type: ignore[misc]
    finally:
        guard.release()


def test_runtime_guard_recovery_proof_is_real_and_fail_closed(tmp_path: Path) -> None:
    symbol_dir = tmp_path / "symbol"
    symbol_dir.mkdir()
    unresolved = symbol_dir / ".X.production_rollback.partial"
    unresolved.mkdir()
    (unresolved / "transaction_journal.json").write_bytes(b"corrupt")
    guard = SidepathRuntimeGuard.create(symbol_dir, tmp_path / "mt5", "X")
    guard.acquire()
    try:
        with pytest.raises(RuntimeError, match="recovery unresolved"):
            guard.recover_and_validate(symbol_dir, "X")
        assert guard.recovery_summary is None
    finally:
        guard.release()


def test_runtime_guard_recovery_api_has_no_callback_injection() -> None:
    assert "_recover_fn" not in inspect.signature(
        SidepathRuntimeGuard.recover_and_validate
    ).parameters


def test_runtime_lock_and_guard_are_strictly_non_reentrant(tmp_path: Path) -> None:
    lock = Mt5RuntimeLock(tmp_path / "mt5", scope="non-reentrant")
    assert lock.acquire() is True
    with pytest.raises(RuntimeError, match="already held|reentrant"):
        lock.acquire()
    lock.release()

    guard = SidepathRuntimeGuard.create(tmp_path / "symbol", tmp_path / "mt5", "X")
    guard.acquire()
    with pytest.raises(RuntimeError, match="already held|reentrant"):
        guard.acquire()
    with pytest.raises(RuntimeError, match="already held|reentrant"):
        with guard:
            pass
    assert guard.held is True
    guard.release()


def test_process_symbol_release_failure_preserves_business_runtime_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        mt5_sync_engine,
        "_process_symbol_unlocked",
        lambda _args: (_ for _ in ()).throw(RuntimeError("business failure")),
    )
    original_release = SidepathRuntimeGuard.release

    def release_then_fail(self: SidepathRuntimeGuard) -> None:
        original_release(self)
        raise OSError("guard unlock failed")

    monkeypatch.setattr(SidepathRuntimeGuard, "release", release_then_fail)
    with pytest.raises(RuntimeError, match="business failure") as caught:
        mt5_sync_engine.process_symbol(_args(tmp_path, "sidepath"))
    assert any("guard unlock failed" in note for note in getattr(caught.value, "__notes__", []))


def test_process_symbol_release_failure_on_normal_return_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mt5_sync_engine, "_process_symbol_unlocked", lambda _args: {"ok": True})
    original_release = SidepathRuntimeGuard.release

    def release_then_fail(self: SidepathRuntimeGuard) -> None:
        original_release(self)
        raise OSError("guard unlock failed")

    monkeypatch.setattr(SidepathRuntimeGuard, "release", release_then_fail)
    with pytest.raises(OSError, match="guard unlock failed"):
        mt5_sync_engine.process_symbol(_args(tmp_path, "sidepath"))


def test_runtime_context_release_failure_preserves_body_exception(tmp_path: Path) -> None:
    lock = Mt5RuntimeLock(tmp_path / "mt5", scope="context-release")
    original_release = lock.release

    def release_then_fail() -> None:
        original_release()
        raise OSError("context lock release failed")

    lock.release = release_then_fail  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="body failure") as caught:
        with lock:
            raise RuntimeError("body failure")
    assert any("context lock release failed" in note for note in getattr(caught.value, "__notes__", []))


def test_guard_context_release_failure_preserves_body_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard = SidepathRuntimeGuard.create(tmp_path / "symbol", tmp_path / "mt5", "X")
    original_release = SidepathRuntimeGuard.release

    def release_then_fail(self: SidepathRuntimeGuard) -> None:
        original_release(self)
        raise OSError("context guard release failed")

    monkeypatch.setattr(SidepathRuntimeGuard, "release", release_then_fail)
    with pytest.raises(RuntimeError, match="body failure") as caught:
        with guard:
            raise RuntimeError("body failure")
    assert any("context guard release failed" in note for note in getattr(caught.value, "__notes__", []))
