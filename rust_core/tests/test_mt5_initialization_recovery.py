from __future__ import annotations

import json
import gzip
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mt5_sync_support import higher_level, job
from mt5_sync_support.fetch import resolve_incremental_fetch_plan
from mt5_sync_support.initialization_recovery import (
    CACHE_ONLY_NO_FORMAL, DAMAGED_FORMAL_HISTORY, NO_CACHE_NO_FORMAL,
    VALID_FORMAL_NO_L2, read_initialization_journal,
)
from mt5_sync_support.kline_cache_store import commit_full_baseline

STUB = "R_1M"


@pytest.fixture(autouse=True)
def runtime_policy(monkeypatch):
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "pending_only")
    monkeypatch.setenv("CHAN_PENDING_WINDOW_L2_COUNT", "2")
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    # The recovery contract is independent from the fractal-signal fixture.
    # Keep a valid staged signal shape so these tests exercise publication and
    # failure recovery rather than the unrelated closed-kline requirement.
    monkeypatch.setattr(higher_level, "_build_mt5_fractal_signals", lambda **kwargs: {
        "events": [], "diagnostics": {"status": "ok"}, "state": {},
        "display": {"status": "ok", "reason": "", "markers": []},
    })


def source_rows():
    values = [100, 110, 104, 114, 108, 118, 112, 122, 116, 126]
    start = datetime(2026, 1, 1)
    return [{"idx": i + 1, "t1": (start + timedelta(minutes=i)).isoformat(sep=" "),
             "t2": (start + timedelta(minutes=i + 1)).isoformat(sep=" "),
             "p1": a, "p2": b, "high": max(a, b), "low": min(a, b),
             "direction": "up" if b > a else "down", "is_sure": True}
            for i, (a, b) in enumerate(zip(values, values[1:]))]


def seed_observer_state(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{STUB}_bsp_prewatch_state.json").write_text(json.dumps({
        "schema_version": "chan_bsp_macd_prewatch_warning_state_v1",
        "scope": {"symbol": "RECOVERY", "base_level": "1M"}, "last_clock": {},
        "predictions": {}, "journal": [], "alerts": [], "emitted_alert_ids": [],
        "blocked_observations": [], "pending_blocked_gap_recovery": False,
        "current_advisory": {"alerted": False, "alert": None, "visible_prediction_ids": []},
    }), encoding="utf-8")


def run(root: Path, rows=None, **kwargs):
    return higher_level.run_sidepath_high_level(
        source_rows() if rows is None else rows,
        symbol="RECOVERY", base_level="1M", stub=STUB,
        symbol_dir=root / "symbol", mt5_dir=root / "mt5", mode="sidepath", **kwargs)


def append_source_row(rows, p2, *, is_sure=True):
    result = [dict(row) for row in rows]
    last = result[-1]
    start = datetime.fromisoformat(str(last["t2"]))
    p1 = last["p2"]
    result.append({
        "idx": len(result) + 1,
        "t1": start.isoformat(sep=" "),
        "t2": (start + timedelta(minutes=1)).isoformat(sep=" "),
        "p1": p1,
        "p2": p2,
        "high": max(p1, p2),
        "low": min(p1, p2),
        "direction": "up" if p2 > p1 else "down",
        "is_sure": bool(is_sure),
    })
    return result


def extend_live_source_row(rows, p2):
    result = [dict(row) for row in rows]
    last = result[-1]
    last["t2"] = (
        datetime.fromisoformat(str(last["t2"])) + timedelta(minutes=1)
    ).isoformat(sep=" ")
    last["p2"] = p2
    last["high"] = max(last["p1"], p2)
    last["low"] = min(last["p1"], p2)
    return result


def closed_source_rows(count):
    start = datetime(2026, 1, 1)
    return [
        {
            "time": (start + timedelta(minutes=i)).isoformat(sep=" "),
            "open": 100 + i,
            "high": 102 + i,
            "low": 99 + i,
            "close": 101 + i,
        }
        for i in range(count)
    ]


def runtime_snapshot(rows, closed_klines):
    clock = {
        "market_input_revision": higher_level.canonical_market_input_revision(
            closed_klines,
            base_level="1M",
            rows_are_proven_closed=True,
        ),
        "latest_closed_time": str(closed_klines[-1]["time"]),
        "closed_merkle_revision": "",
    }
    return {
        "l0_segments": [dict(row) for row in rows],
        "closed_klines": [dict(row) for row in closed_klines],
        "market_clock": clock,
    }


def seal_test_publication_receipt(root: Path):
    """Complete the narrow fixture's otherwise optional live-positioning output."""
    symbol_dir, mt5_dir = root / "symbol", root / "mt5"
    (mt5_dir / f"{STUB}_live_nesting.json").write_text("{}", encoding="utf-8")
    manifest = json.loads((symbol_dir / f"{STUB}_L0_to_L4_manifest.json").read_text(encoding="utf-8"))
    state = json.loads((symbol_dir / f"{STUB}_L0_to_L4_sidepath_state.json").read_text(encoding="utf-8"))
    audit_dir = symbol_dir / "sidepath_audit"
    receipt = higher_level._build_publication_receipt(
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, audit_dir=audit_dir, stub=STUB,
        manifest=manifest, state=state,
        market_input_revision=str(state.get("market_input_revision") or ""),
        audit_names=sorted(path.name for path in audit_dir.glob(f"{STUB}_*") if path.is_file()),
        include_full=True,
    )
    assert receipt is not None
    path = symbol_dir / f"{STUB}_L0_to_L4_publication_receipt.json"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    return path


def mark_transaction_writers_dead(root: Path):
    for path in root.rglob("transaction_journal.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["pid"] = 0
        payload["process_identity"] = {
            "pid": 0, "alive": False,
            "creation_token": "dead-test-writer", "probe": "test",
        }
        path.write_text(json.dumps(payload), encoding="utf-8")


def test_empty_cache_only_and_valid_no_l2_plans_are_distinct():
    start, end = datetime(2025, 1, 1), datetime(2026, 1, 1)
    empty = resolve_incremental_fetch_plan(
        cache_summary=None, previous_l2_segments=[], requested_start_dt=start,
        requested_end_dt_exclusive=end, initialization_state=NO_CACHE_NO_FORMAL)
    cached = resolve_incremental_fetch_plan(
        cache_summary={"total_rows": 100}, previous_l2_segments=[], requested_start_dt=start,
        requested_end_dt_exclusive=end, initialization_state=CACHE_ONLY_NO_FORMAL)
    no_l2 = resolve_incremental_fetch_plan(
        cache_summary={"total_rows": 100}, previous_l2_segments=[], requested_start_dt=start,
        requested_end_dt_exclusive=end, initialization_state=VALID_FORMAL_NO_L2,
        fallback_anchor_segments=[{"t1": "2025-10-01 00:00:00"}, {"t1": "2025-11-01 00:00:00"}],
        fallback_anchor_level="L1")
    assert (empty["mode"], empty["reason"]) == ("full", "missing_cache")
    assert cached["mode"] == "recovery_full"
    assert no_l2["mode"] == "incremental"
    assert no_l2["common_window_anchor_level"] == "L1"
    assert no_l2["common_window_l2_segment_count"] == 0
    assert no_l2["fetch_start_dt"] == datetime(2025, 10, 1)


def test_cache_only_plan_reuses_only_validated_market_generation(tmp_path):
    symbol_dir = tmp_path / "symbol"
    symbol_dir.mkdir()
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    rows = [{"time": f"2025-01-01 00:0{i}:00", "open": i, "high": i + 1,
             "low": i, "close": i + 1} for i in range(4)]
    generation = commit_full_baseline(
        combined_path=combined, symbol_dir=symbol_dir, stub=STUB,
        payload={"symbol": "RECOVERY", "base_level": "1M", "rows": rows}, rows=rows)
    (symbol_dir / f"{STUB}_cache_summary.json").write_text(json.dumps({
        "symbol": "RECOVERY", "base_level": "1M", "total_rows": len(rows),
        "latest_closed_kline_time": rows[-1]["time"], "generation": generation["generation"],
    }), encoding="utf-8")
    plan = job._resolve_symbol_fetch_plan(
        symbol="RECOVERY", base_level="1M", args={"mt5_dir": str(tmp_path / "mt5")},
        symbol_dir=symbol_dir, legacy_stub=STUB, combined_klines_path=combined,
        previous_l2_segments=[], start_dt=datetime(2025, 1, 1),
        end_dt_exclusive=datetime(2025, 2, 1), rust_bin="unused")
    assert plan["mode"] == "recovery_full"
    assert plan["recovery_cache_reused"] is True
    assert plan["initialization"]["state"] == CACHE_ONLY_NO_FORMAL
    assert [r["time"] for r in plan["_raw_cached_prefix_rows"]] == [r["time"] for r in rows[:-1]]


def test_partial_formal_history_is_damaged_and_never_cold(tmp_path):
    symbol_dir = tmp_path / "symbol"
    symbol_dir.mkdir()
    (symbol_dir / f"{STUB}_L0_to_L4_manifest.json").write_text("{}", encoding="utf-8")
    state = higher_level.classify_formal_initialization_state(
        symbol_dir=symbol_dir, mt5_dir=tmp_path / "mt5", stub=STUB,
        cache_present=True, previous_l2_segments=[])
    assert state["state"] == DAMAGED_FORMAL_HISTORY
    with pytest.raises(RuntimeError, match="damaged_formal_history_recovery_forbidden") as caught:
        job._resolve_symbol_fetch_plan(
            args={"mt5_dir": str(tmp_path / "mt5"), "_force_full": True}, symbol_dir=symbol_dir,
            legacy_stub=STUB, combined_klines_path=symbol_dir / f"{STUB}_combined_klines.json",
            previous_l2_segments=[], start_dt=datetime(2025, 1, 1),
            end_dt_exclusive=datetime(2026, 1, 1), rust_bin="unused")
    assert caught.value.failure_class == "corrupt_formal_state"


@pytest.mark.parametrize("relative", [
    f"{STUB}_L0.json",
    f"{STUB}_L0_to_L4_full.json",
    f"{STUB}_sync_receipt.json",
    f"sidepath_audit/{STUB}_orphan_audit.json",
])
def test_orphan_formal_trace_never_becomes_cache_only_cold_start(tmp_path, relative):
    symbol_dir = tmp_path / "symbol"
    path = symbol_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    (symbol_dir / f"{STUB}_cache_summary.json").write_text(
        json.dumps({"total_rows": 100}), encoding="utf-8"
    )
    state = higher_level.classify_formal_initialization_state(
        symbol_dir=symbol_dir,
        mt5_dir=tmp_path / "mt5",
        stub=STUB,
        cache_present=True,
        previous_l2_segments=[],
    )
    assert state["state"] == DAMAGED_FORMAL_HISTORY
    assert state["valid"] is False


def test_rust_timeout_journal_preserves_original_exception(tmp_path, monkeypatch):
    symbol_dir = tmp_path / "symbol"
    symbol_dir.mkdir()
    timeout = subprocess.TimeoutExpired("seg_runner", 5)
    monkeypatch.setattr(job, "run_rust_l0", lambda *a, **k: (_ for _ in ()).throw(timeout))
    with pytest.raises(subprocess.TimeoutExpired, match="seg_runner") as caught:
        job._run_symbol_rust_l0(
            base_level="1M", legacy_stub=STUB, symbol_dir=symbol_dir,
            rust_bin="seg_runner", rust_timeout=5, analysis_rows=[{"time": "2025-01-01"}])
    assert getattr(caught.value, "initialization_failure_id", "")
    event = read_initialization_journal(symbol_dir, STUB)[-1]
    assert event["stage"] == "rust_l0"
    assert event["exception_type"] == "TimeoutExpired"
    assert "seg_runner" in event["error"]


def test_offline_rust_timeout_cache_restarts_through_real_recovery_pipeline(
    tmp_path,
    monkeypatch,
):
    """Fault-injected Rust failure still retries from the verified market cache.

    Rust and broker I/O are mocked. Cache generation, recovery planning,
    classification, independent audit and publication transaction are real.
    """
    symbol_dir = tmp_path / "symbol"
    mt5_dir = tmp_path / "mt5"
    symbol_dir.mkdir()
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    start = datetime(2026, 1, 1)
    prices = [100, 103, 101, 105, 102, 107, 104, 109, 106, 111, 108, 113]
    market_rows = [
        {
            "time": (start + timedelta(minutes=index)).isoformat(sep=" "),
            "open": float(price),
            "high": float(price + 1),
            "low": float(price - 1),
            "close": float(prices[min(index + 1, len(prices) - 1)]),
            "volume": index + 1,
        }
        for index, price in enumerate(prices)
    ]
    requested_end = start + timedelta(minutes=len(market_rows) + 1)
    first_plan = job._resolve_symbol_fetch_plan(
        symbol="RECOVERY",
        base_level="1M",
        args={"mt5_dir": str(mt5_dir)},
        symbol_dir=symbol_dir,
        legacy_stub=STUB,
        combined_klines_path=combined,
        previous_l2_segments=[],
        start_dt=start,
        end_dt_exclusive=requested_end,
        rust_bin="unused",
    )
    assert first_plan["mode"] == "full"
    first_closed, first_analysis = job._write_kline_cache_and_filter_analysis_rows(
        symbol="RECOVERY",
        base_level="1M",
        legacy_stub=STUB,
        symbol_dir=symbol_dir,
        combined_klines_path=combined,
        rust_bin="unused",
        incremental_plan=first_plan,
        all_chunk_rows=[market_rows],
    )
    first_summary = json.loads(
        (symbol_dir / f"{STUB}_cache_summary.json").read_text(encoding="utf-8")
    )
    assert first_summary["total_rows"] == len(market_rows)
    assert first_summary["proven_closed_rows"] == len(first_closed)

    timeout = subprocess.TimeoutExpired("seg_runner", 5)
    monkeypatch.setattr(
        job,
        "run_rust_l0",
        lambda *args, **kwargs: (_ for _ in ()).throw(timeout),
    )
    with pytest.raises(subprocess.TimeoutExpired, match="seg_runner"):
        job._run_symbol_rust_l0(
            base_level="1M",
            legacy_stub=STUB,
            symbol_dir=symbol_dir,
            rust_bin="seg_runner",
            rust_timeout=5,
            analysis_rows=first_analysis,
        )
    failed_event = read_initialization_journal(symbol_dir, STUB)[-1]
    failure_id = failed_event["failure_id"]
    assert failed_event["initialization_state"] == CACHE_ONLY_NO_FORMAL
    assert not (symbol_dir / f"{STUB}_L0_to_L4_manifest.json").exists()

    retry_plan = job._resolve_symbol_fetch_plan(
        symbol="RECOVERY",
        base_level="1M",
        args={"mt5_dir": str(mt5_dir)},
        symbol_dir=symbol_dir,
        legacy_stub=STUB,
        combined_klines_path=combined,
        previous_l2_segments=[],
        start_dt=start,
        end_dt_exclusive=requested_end,
        rust_bin="unused",
    )
    assert retry_plan["mode"] == "recovery_full"
    assert retry_plan["recovery_cache_reused"] is True
    assert retry_plan["initialization"]["state"] == CACHE_ONLY_NO_FORMAL
    retry_suffix = [
        row
        for row in market_rows
        if datetime.fromisoformat(row["time"]) >= retry_plan["fetch_start_dt"]
    ]
    retry_closed, retry_analysis = job._write_kline_cache_and_filter_analysis_rows(
        symbol="RECOVERY",
        base_level="1M",
        legacy_stub=STUB,
        symbol_dir=symbol_dir,
        combined_klines_path=combined,
        rust_bin="unused",
        incremental_plan=retry_plan,
        all_chunk_rows=[retry_suffix],
    )
    assert retry_plan["_logical_rows"] == market_rows
    retry_summary = json.loads(
        (symbol_dir / f"{STUB}_cache_summary.json").read_text(encoding="utf-8")
    )
    assert retry_summary["order_revision"] == first_summary["order_revision"]
    assert retry_closed == first_closed

    monkeypatch.setattr(
        job,
        "run_rust_l0",
        lambda *args, **kwargs: {"segments": source_rows()},
    )
    recovered_l0 = job._run_symbol_rust_l0(
        base_level="1M",
        legacy_stub=STUB,
        symbol_dir=symbol_dir,
        rust_bin="seg_runner",
        rust_timeout=5,
        analysis_rows=retry_analysis,
    )
    seed_observer_state(symbol_dir)
    real_authoritative = higher_level._authoritative_same_level_outcome
    classification_calls = {"count": 0}

    def counted_authoritative(*args, **kwargs):
        classification_calls["count"] += 1
        return real_authoritative(*args, **kwargs)

    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        counted_authoritative,
    )
    recovered = higher_level.run_sidepath_high_level(
        recovered_l0,
        symbol="RECOVERY",
        base_level="1M",
        stub=STUB,
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        mode="sidepath",
        klines=retry_closed,
        kline_snapshot=retry_plan["_logical_snapshot"],
        update_mode="recovery_full",
    )
    assert recovered["status"] == "published"
    assert classification_calls["count"] == 1
    journal = read_initialization_journal(symbol_dir, STUB)
    assert any(
        row.get("event") == "recovered"
        and row.get("recovery_of_failure_id") == failure_id
        for row in journal
    )
    original_failure = next(row for row in journal if row.get("failure_id") == failure_id)
    assert original_failure["exception_type"] == "TimeoutExpired"
    assert "seg_runner" in original_failure["error"]

    seal_test_publication_receipt(tmp_path)
    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        lambda *args, **kwargs: pytest.fail(
            "same verified input must hit before classification"
        ),
    )
    stable = higher_level.run_sidepath_high_level(
        recovered_l0,
        symbol="RECOVERY",
        base_level="1M",
        stub=STUB,
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        mode="sidepath",
        klines=retry_closed,
        kline_snapshot=retry_plan["_logical_snapshot"],
        update_mode="incremental",
    )
    assert stable["status"] == "cache_hit"


def test_exhausted_job_budget_is_incomplete_but_not_falsely_resumable(tmp_path):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    options = {
        "total_timeout_seconds": 0,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 5,
        "job_analysis_timeout_seconds": 60,
        "job_started_monotonic": 0,
        "checkpoint_root": tmp_path / "checkpoints",
    }
    with pytest.raises(RuntimeBudgetIncomplete) as caught:
        run(tmp_path, update_mode="full", _search_runtime_options=options)
    assert caught.value.failure_class == "timeout_or_budget"
    assert caught.value.search_status == "incomplete"
    assert caught.value.resumable is False
    assert not (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").exists()


def test_positive_budget_runs_authoritative_inside_bound_checkpoint(tmp_path):
    seed_observer_state(tmp_path / "symbol")
    checkpoint_root = tmp_path / "checkpoints"
    options = {
        "total_timeout_seconds": 30,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 2,
        "job_analysis_timeout_seconds": 60,
        "job_started_monotonic": monotonic(),
        "checkpoint_root": checkpoint_root,
    }
    assert run(tmp_path, update_mode="full", _search_runtime_options=options)["status"] == "published"
    identities = [path.parent for path in checkpoint_root.glob("*/binding.json.gz")]
    assert len(identities) == 1
    assert (identities[0] / "input_snapshot.json.gz").is_file()
    assert (identities[0] / "progress.json.gz").is_file()


def test_new_market_input_finishes_old_snapshot_then_frozen_appends_current(tmp_path):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    assert run(tmp_path, update_mode="full")["status"] == "published"
    receipt = seal_test_publication_receipt(tmp_path)
    receipt_before = receipt.read_bytes()
    checkpoint_root = tmp_path / "checkpoints"
    first_rows = append_source_row(source_rows(), 120, is_sure=False)
    short_options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "job_started_monotonic": monotonic(),
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete) as interrupted:
        run(
            tmp_path,
            rows=first_rows,
            update_mode="incremental",
            _search_runtime_options=short_options,
        )
    assert interrupted.value.resumable is True
    assert receipt.read_bytes() == receipt_before

    current_rows = append_source_row(first_rows, 130, is_sure=False)
    resume_options = {
        **short_options,
        "total_timeout_seconds": 30,
        "job_started_monotonic": monotonic(),
    }
    result = run(
        tmp_path,
        rows=current_rows,
        update_mode="incremental",
        _search_runtime_options=resume_options,
    )
    assert result["status"] == "published"
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert recovery["status"] == "old_snapshot_completed_then_current_append"
    assert recovery["append_only"] is True
    manifest = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["input_revision"] == higher_level.canonical_input_revision(current_rows)
    verified = list(checkpoint_root.glob("*/verified_unpublished.json.gz"))
    assert len(verified) >= 2
    assert all((path.parent / "consumed.json").is_file() for path in verified)


def test_new_closed_kline_replays_same_count_live_tail_after_old_snapshot(tmp_path):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    initial_klines = closed_source_rows(10)
    assert run(
        tmp_path,
        update_mode="full",
        klines=initial_klines,
    )["status"] == "published"
    seal_test_publication_receipt(tmp_path)

    checkpoint_root = tmp_path / "checkpoints"
    old_rows = append_source_row(source_rows(), 120, is_sure=False)
    old_rows[-1]["end_idx"] = 10
    old_klines = closed_source_rows(11)
    short_options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {
            "cold_full": 30,
            "rebaseline": 30,
            "incremental": 30,
        },
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete) as interrupted:
        run(
            tmp_path,
            rows=old_rows,
            klines=old_klines,
            update_mode="incremental",
            _search_runtime_options=short_options,
        )
    assert interrupted.value.resumable is True

    current_rows = extend_live_source_row(old_rows, 115)
    current_rows[-1]["end_idx"] = 11
    current_klines = closed_source_rows(12)
    result = run(
        tmp_path,
        rows=current_rows,
        klines=current_klines,
        update_mode="incremental",
        _search_runtime_options={
            **short_options,
            "total_timeout_seconds": 30,
            "job_started_monotonic": monotonic(),
        },
    )

    assert result["status"] == "published"
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert recovery["transition_kind"] == "same_count_live_tail_replay"
    assert recovery["requires_recompute"] is True
    assert recovery["append_only"] is False
    state = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_sidepath_state.json").read_text(
            encoding="utf-8"
        )
    )
    persisted_tail = state["levels"]["L0"]["segments"][-1]
    assert persisted_tail["p2"] == current_rows[-1]["p2"]
    assert persisted_tail["t2"] == current_rows[-1]["t2"]
    assert persisted_tail["end_idx"] == current_rows[-1]["end_idx"]
    manifest = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["input_revision"] == higher_level.canonical_input_revision(
        current_rows
    )


def test_published_pending_state_resumes_interrupted_daily_append(tmp_path):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    assert run(tmp_path, update_mode="full")["status"] == "published"
    seal_test_publication_receipt(tmp_path)
    first_append = append_source_row(source_rows(), 120, is_sure=False)
    first_pending = run(
        tmp_path,
        rows=first_append,
        update_mode="incremental",
    )
    assert first_pending["status"] == "published"
    state = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_sidepath_state.json").read_text(
            encoding="utf-8"
        )
    )
    assert state["incremental_scope"] == "pending_only"

    checkpoint_root = tmp_path / "checkpoints"
    second_append = append_source_row(first_append, 130, is_sure=False)
    short_options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete):
        run(
            tmp_path,
            rows=second_append,
            update_mode="incremental",
            _search_runtime_options=short_options,
        )

    third_append = append_source_row(second_append, 115, is_sure=False)
    result = run(
        tmp_path,
        rows=third_append,
        update_mode="incremental",
        _search_runtime_options={**short_options, "total_timeout_seconds": 30},
    )
    assert result["status"] == "published"
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert recovery["status"] == "old_snapshot_completed_then_current_append"
    assert recovery["append_only"] is True
    manifest = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["input_revision"] == higher_level.canonical_input_revision(
        third_append
    )


def test_cold_full_pending_snapshot_finishes_before_new_market_append(tmp_path):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    checkpoint_root = tmp_path / "checkpoints"
    short_options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete) as interrupted:
        run(
            tmp_path,
            update_mode="full",
            _search_runtime_options=short_options,
        )
    assert interrupted.value.resumable is True
    assert not (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").exists()

    current_rows = append_source_row(source_rows(), 125, is_sure=False)
    result = run(
        tmp_path,
        rows=current_rows,
        update_mode="full",
        _search_runtime_options={**short_options, "total_timeout_seconds": 30},
    )
    assert result["status"] == "published"
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert recovery["status"] == "old_snapshot_completed_then_current_append"
    assert recovery["append_only"] is True
    assert result["requires_full_audit"] is True
    manifest = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["input_revision"] == higher_level.canonical_input_revision(current_rows)


def test_rebaseline_pending_snapshot_finishes_before_new_market_append(tmp_path, monkeypatch):
    from chan_recursive_engine.pipeline import same_level_delivery
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    assert run(tmp_path, update_mode="full")["status"] == "published"
    seal_test_publication_receipt(tmp_path)
    new_algorithm = "sha256:" + "a5" * 32
    new_rule = "sha256:" + "b6" * 32
    monkeypatch.setattr(higher_level, "sidepath_algorithm_revision", lambda: new_algorithm)
    monkeypatch.setattr(higher_level, "sidepath_rule_revision", lambda: new_rule)
    monkeypatch.setattr(same_level_delivery, "sidepath_algorithm_revision", lambda: new_algorithm)
    checkpoint_root = tmp_path / "checkpoints"
    short_options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete) as interrupted:
        run(tmp_path, update_mode="full", _search_runtime_options=short_options)
    assert interrupted.value.resumable is True

    current_rows = append_source_row(source_rows(), 125, is_sure=False)
    result = run(
        tmp_path,
        rows=current_rows,
        update_mode="full",
        _search_runtime_options={**short_options, "total_timeout_seconds": 30},
    )
    assert result["status"] == "published"
    assert result["requires_full_audit"] is True
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert recovery["append_only"] is True
    state = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_sidepath_state.json").read_text(encoding="utf-8")
    )
    assert state["algorithm_revision"] == new_algorithm
    assert state["processing_policy"] == "frozen_completed_pending_only_single_chain_v2"


def test_second_interruption_resumes_child_checkpoint_through_encoded_parent_path(tmp_path, monkeypatch):
    from chan_recursive_engine.pipeline.search_runtime import (
        RuntimeBudgetIncomplete,
        current_search_runtime,
    )

    seed_observer_state(tmp_path / "symbol")
    checkpoint_root = tmp_path / "checkpoints"
    short_options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete):
        run(tmp_path, update_mode="full", _search_runtime_options=short_options)

    current_rows = append_source_row(source_rows(), 125, is_sure=False)
    real_authoritative = higher_level._authoritative_same_level_outcome
    calls = {"count": 0}

    def interrupt_current_append(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            runtime = current_search_runtime()
            assert runtime is not None
            runtime.event(
                "injected_second_interruption",
                search_status="incomplete",
                termination_reason="execution_budget_exhausted",
            )
            raise runtime.incomplete("injected_second_interruption")
        return real_authoritative(*args, **kwargs)

    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        interrupt_current_append,
    )
    with pytest.raises(RuntimeBudgetIncomplete) as second:
        run(
            tmp_path,
            rows=current_rows,
            update_mode="full",
            _search_runtime_options={**short_options, "total_timeout_seconds": 30},
        )
    assert second.value.resumable is True
    assert calls["count"] == 2
    assert len(list(checkpoint_root.glob("*/verified_unpublished.json.gz"))) == 1

    monkeypatch.setattr(
        higher_level,
        "_authoritative_same_level_outcome",
        real_authoritative,
    )
    result = run(
        tmp_path,
        rows=current_rows,
        update_mode="full",
        _search_runtime_options={**short_options, "total_timeout_seconds": 30},
    )
    assert result["status"] == "published"
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert len(recovery["checkpoint_chain"]) >= 2
    verified = list(checkpoint_root.glob("*/verified_unpublished.json.gz"))
    assert len(verified) >= 2
    assert all((path.parent / "consumed.json").is_file() for path in verified)


def test_completed_child_survives_newer_market_input_before_first_publish(tmp_path, monkeypatch):
    """A completed unpublished append remains an audited parent for newer input."""
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    checkpoint_root = tmp_path / "checkpoints"
    options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete):
        run(tmp_path, update_mode="full", _search_runtime_options=options)

    first_append = append_source_row(source_rows(), 125, is_sure=False)
    real_write = higher_level._write_verified_unpublished_outcome
    writes = {"count": 0}

    def interrupt_after_child_saved(*args, **kwargs):
        real_write(*args, **kwargs)
        writes["count"] += 1
        if writes["count"] == 2:
            raise RuntimeBudgetIncomplete(
                "injected_after_completed_child",
                str(args[0] if args else kwargs.get("directory") or ""),
            )

    monkeypatch.setattr(
        higher_level,
        "_write_verified_unpublished_outcome",
        interrupt_after_child_saved,
    )
    with pytest.raises(RuntimeBudgetIncomplete):
        run(
            tmp_path,
            rows=first_append,
            update_mode="full",
            _search_runtime_options={**options, "total_timeout_seconds": 30},
        )
    assert writes["count"] == 2
    monkeypatch.setattr(
        higher_level,
        "_write_verified_unpublished_outcome",
        real_write,
    )

    second_append = append_source_row(first_append, 135, is_sure=False)
    result = run(
        tmp_path,
        rows=second_append,
        update_mode="full",
        _search_runtime_options={**options, "total_timeout_seconds": 30},
    )
    assert result["status"] == "published"
    assert result["requires_full_audit"] is True
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert recovery["append_only"] is True
    manifest = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["input_revision"] == higher_level.canonical_input_revision(second_append)


def test_same_count_live_tail_parent_chain_resumes_before_first_publish(
    tmp_path, monkeypatch
):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    checkpoint_root = tmp_path / "checkpoints"
    options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {
            "cold_full": 30,
            "rebaseline": 30,
            "incremental": 30,
        },
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    parent_rows = [dict(row) for row in source_rows()[:2]]
    parent_rows[-1]["is_sure"] = False
    parent_klines = closed_source_rows(3)
    with pytest.raises(RuntimeBudgetIncomplete):
        run(
            tmp_path,
            rows=parent_rows,
            klines=parent_klines,
            update_mode="full",
            _search_runtime_options=options,
        )

    child_rows = extend_live_source_row(parent_rows, 102)
    child_klines = closed_source_rows(4)
    real_write = higher_level._write_verified_unpublished_outcome
    writes = {"count": 0}

    def interrupt_after_child_saved(*args, **kwargs):
        real_write(*args, **kwargs)
        writes["count"] += 1
        if writes["count"] == 2:
            raise RuntimeBudgetIncomplete(
                "injected_after_same_count_child",
                str(args[0] if args else kwargs.get("directory") or ""),
            )

    monkeypatch.setattr(
        higher_level,
        "_write_verified_unpublished_outcome",
        interrupt_after_child_saved,
    )
    with pytest.raises(RuntimeBudgetIncomplete):
        run(
            tmp_path,
            rows=child_rows,
            klines=child_klines,
            update_mode="full",
            _search_runtime_options={**options, "total_timeout_seconds": 30},
        )
    assert writes["count"] == 2
    monkeypatch.setattr(
        higher_level,
        "_write_verified_unpublished_outcome",
        real_write,
    )

    grandchild_rows = append_source_row(child_rows, 112, is_sure=False)
    real_write = higher_level._write_verified_unpublished_outcome
    grandchild_writes = {"count": 0}

    def interrupt_after_grandchild_saved(*args, **kwargs):
        real_write(*args, **kwargs)
        grandchild_writes["count"] += 1
        if grandchild_writes["count"] == 2:
            raise RuntimeBudgetIncomplete(
                "injected_after_grandchild",
                str(args[0] if args else kwargs.get("directory") or ""),
            )

    monkeypatch.setattr(
        higher_level,
        "_write_verified_unpublished_outcome",
        interrupt_after_grandchild_saved,
    )
    with pytest.raises(RuntimeBudgetIncomplete):
        run(
            tmp_path,
            rows=grandchild_rows,
            klines=closed_source_rows(5),
            update_mode="full",
            _search_runtime_options={**options, "total_timeout_seconds": 30},
        )
    assert grandchild_writes["count"] == 2
    monkeypatch.setattr(
        higher_level,
        "_write_verified_unpublished_outcome",
        real_write,
    )

    real_transition = higher_level._runtime_same_count_live_tail_transition
    observed_transitions = []

    def observe_transition(validation, previous_snapshot, current_snapshot, **kwargs):
        transition = real_transition(
            validation,
            previous_snapshot,
            current_snapshot,
            **kwargs,
        )
        if transition is not None:
            observed_transitions.append(
                {
                    "previous_l0_count": len(previous_snapshot["l0_segments"]),
                    "current_l0_count": len(current_snapshot["l0_segments"]),
                    "previous_kline_count": len(previous_snapshot["closed_klines"]),
                    "current_kline_count": len(current_snapshot["closed_klines"]),
                    "transition_kind": transition["transition_kind"],
                }
            )
        return transition

    monkeypatch.setattr(
        higher_level,
        "_runtime_same_count_live_tail_transition",
        observe_transition,
    )
    current_rows = append_source_row(grandchild_rows, 106, is_sure=False)
    result = run(
        tmp_path,
        rows=current_rows,
        klines=closed_source_rows(6),
        update_mode="full",
        _search_runtime_options={**options, "total_timeout_seconds": 30},
    )
    assert result["status"] == "published"
    recovery = result["incremental_diagnostics"]["runtime_snapshot_recovery"]
    assert len(recovery["checkpoint_chain"]) >= 4
    assert {
        "previous_l0_count": 2,
        "current_l0_count": 2,
        "previous_kline_count": 3,
        "current_kline_count": 4,
        "transition_kind": "same_count_live_tail_replay",
    } in observed_transitions
    verified = list(checkpoint_root.glob("*/verified_unpublished.json.gz"))
    assert len(verified) >= 4
    assert all((path.parent / "consumed.json").is_file() for path in verified)
    manifest = json.loads(
        (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["input_revision"] == higher_level.canonical_input_revision(
        current_rows
    )


@pytest.mark.parametrize(
    "case",
    (
        "generic_reason",
        "historical_change",
        "raw_idx_change",
        "raw_root_change",
        "end_idx_regression",
        "no_closed_kline_growth",
        "confirmed_tail",
        "ver8",
        "strict_endpoint",
        "scope_off",
    ),
)
def test_same_count_live_tail_transition_rejects_out_of_scope_changes(
    case, monkeypatch
):
    old_rows = [
        {
            "idx": 1,
            "t1": "2026-01-01 00:00:00",
            "t2": "2026-01-01 00:01:00",
            "p1": 100,
            "p2": 110,
            "high": 110,
            "low": 100,
            "direction": "up",
            "is_sure": True,
            "source_root_l0_segment_indices": [1],
        },
        {
            "idx": 2,
            "t1": "2026-01-01 00:01:00",
            "t2": "2026-01-01 00:02:00",
            "p1": 110,
            "p2": 104,
            "high": 110,
            "low": 104,
            "direction": "down",
            "is_sure": False,
            "source_root_l0_segment_indices": [2],
        },
    ]
    current_rows = extend_live_source_row(old_rows, 102)
    old_klines = closed_source_rows(2)
    current_klines = closed_source_rows(3)
    validation = {"valid": False, "reason": "input_not_append_only"}

    if case == "generic_reason":
        validation["reason"] = "state_revision_mismatch"
    elif case == "historical_change":
        current_rows[0]["p2"] = 111
    elif case == "raw_idx_change":
        current_rows[-1]["idx"] = 3
    elif case == "raw_root_change":
        current_rows[-1]["source_root_l0_segment_indices"] = [99]
    elif case == "end_idx_regression":
        old_rows[-1]["end_idx"] = 20
        current_rows[-1]["end_idx"] = 19
    elif case == "no_closed_kline_growth":
        current_klines = list(old_klines)
    elif case == "confirmed_tail":
        old_rows[-1]["is_sure"] = True
        current_rows[-1]["is_sure"] = True
    elif case == "ver8":
        monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    elif case == "strict_endpoint":
        monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "strict")
    elif case == "scope_off":
        monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")

    transition = higher_level._runtime_same_count_live_tail_transition(
        validation,
        runtime_snapshot(old_rows, old_klines),
        runtime_snapshot(current_rows, current_klines),
        base_level="1M",
    )
    assert transition is None


def test_pending_snapshot_rejects_non_append_source_change(tmp_path):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    checkpoint_root = tmp_path / "checkpoints"
    options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete):
        run(tmp_path, update_mode="full", _search_runtime_options=options)

    changed = [dict(row) for row in source_rows()]
    changed[2]["p2"] += 0.5
    changed[2]["low"] = min(changed[2]["p1"], changed[2]["p2"])
    changed[2]["high"] = max(changed[2]["p1"], changed[2]["p2"])
    with pytest.raises(RuntimeError, match="pending_runtime_snapshot_append_source_invalid"):
        run(
            tmp_path,
            rows=changed,
            update_mode="full",
            _search_runtime_options={**options, "total_timeout_seconds": 30},
        )
    assert not (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").exists()


def test_pending_snapshot_rejects_tampered_input_checkpoint(tmp_path):
    from chan_recursive_engine.pipeline.search_runtime import RuntimeBudgetIncomplete

    seed_observer_state(tmp_path / "symbol")
    checkpoint_root = tmp_path / "checkpoints"
    options = {
        "total_timeout_seconds": 0.000001,
        "mode_budgets_seconds": {"cold_full": 30, "rebaseline": 30, "incremental": 30},
        "postprocess_reserve_seconds": 0,
        "job_analysis_timeout_seconds": 60,
        "analysis_elapsed_seconds": 0,
        "checkpoint_root": checkpoint_root,
    }
    with pytest.raises(RuntimeBudgetIncomplete):
        run(tmp_path, update_mode="full", _search_runtime_options=options)
    snapshots = list(checkpoint_root.glob("*/input_snapshot.json.gz"))
    assert len(snapshots) == 1
    with gzip.open(snapshots[0], "wt", encoding="utf-8") as stream:
        json.dump({"tampered": True}, stream)

    with pytest.raises(RuntimeError, match="pending_runtime_snapshot_rejected"):
        run(
            tmp_path,
            update_mode="full",
            _search_runtime_options={**options, "total_timeout_seconds": 30},
        )
    assert not (tmp_path / "symbol" / f"{STUB}_L0_to_L4_manifest.json").exists()


def test_contract_rejection_retry_recovers_without_overwriting_first_failure(tmp_path, monkeypatch):
    seed_observer_state(tmp_path / "symbol")
    (tmp_path / "symbol" / f"{STUB}_cache_summary.json").write_text(
        json.dumps({"total_rows": 99}), encoding="utf-8")
    real_validate = higher_level.validate_l0_to_l4_sidepath_bundle
    monkeypatch.setattr(higher_level, "validate_l0_to_l4_sidepath_bundle", lambda bundle: {
        "passed": False, "errors": ["injected contract rejection"], "warnings": []})
    with pytest.raises(higher_level.SidepathContractFailure, match="injected contract rejection"):
        run(tmp_path, update_mode="recovery_full")
    first = read_initialization_journal(tmp_path / "symbol", STUB)[-1]
    assert first["event"] == "failed"
    failure_id = first["failure_id"]
    monkeypatch.setattr(higher_level, "validate_l0_to_l4_sidepath_bundle", real_validate)
    result = run(tmp_path, update_mode="recovery_full")
    assert result["status"] == "published"
    journal = read_initialization_journal(tmp_path / "symbol", STUB)
    assert any(row["event"] == "recovered" and row["recovery_of_failure_id"] == failure_id for row in journal)
    assert "injected contract rejection" in next(
        row for row in journal if row.get("failure_id") == failure_id
    )["error"]


def test_publication_precommit_interruption_rolls_back_and_recovers(tmp_path, monkeypatch):
    seed_observer_state(tmp_path / "symbol")
    real_publish = higher_level.publish_official_same_level_bundle

    def interrupt_after_staging(*args, **kwargs):
        real_publish(*args, **kwargs)
        raise RuntimeError("injected publication precommit interruption")

    monkeypatch.setattr(higher_level, "publish_official_same_level_bundle", interrupt_after_staging)
    with pytest.raises(RuntimeError, match="precommit interruption"):
        run(tmp_path, update_mode="full")
    # A process loss at this boundary may leave renamed outputs plus a WAL;
    # the next guarded entry must recover that transaction before classifying
    # the apparent partial formal evidence.
    assert not (tmp_path / "symbol" / f"{STUB}_L0_to_L4_publication_receipt.json").exists()
    first_failure = read_initialization_journal(tmp_path / "symbol", STUB)[-1]["failure_id"]
    mark_transaction_writers_dead(tmp_path)

    monkeypatch.setattr(higher_level, "publish_official_same_level_bundle", real_publish)
    assert run(tmp_path, update_mode="full")["status"] == "published"
    assert any(
        row["event"] == "recovered" and row["recovery_of_failure_id"] == first_failure
        for row in read_initialization_journal(tmp_path / "symbol", STUB)
    )


def test_real_valid_formal_without_l2_uses_highest_available_anchor(tmp_path):
    seed_observer_state(tmp_path / "symbol")
    assert run(tmp_path, update_mode="full")["status"] == "published"
    seal_test_publication_receipt(tmp_path)
    symbol_dir = tmp_path / "symbol"
    before_state = json.loads(
        (symbol_dir / f"{STUB}_L0_to_L4_sidepath_state.json").read_text(encoding="utf-8")
    )
    before_completed = [
        dict(unit)
        for unit in ((before_state.get("levels") or {}).get("L0") or {}).get("final_units") or []
        if str(unit.get("unit_type") or "") == "walk"
    ]
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    rows = [
        {"time": f"2026-01-01 00:0{i}:00", "open": i, "high": i + 1, "low": i, "close": i + 1}
        for i in range(4)
    ]
    generation = commit_full_baseline(
        combined_path=combined, symbol_dir=symbol_dir, stub=STUB,
        payload={"symbol": "RECOVERY", "base_level": "1M", "rows": rows}, rows=rows,
    )
    (symbol_dir / f"{STUB}_cache_summary.json").write_text(json.dumps({
        "symbol": "RECOVERY", "base_level": "1M", "total_rows": len(rows),
        "latest_closed_kline_time": rows[-1]["time"], "generation": generation["generation"],
    }), encoding="utf-8")
    plan = job._resolve_symbol_fetch_plan(
        symbol="RECOVERY", base_level="1M", args={"mt5_dir": str(tmp_path / "mt5")},
        symbol_dir=symbol_dir, legacy_stub=STUB, combined_klines_path=combined,
        previous_l2_segments=[], start_dt=datetime(2025, 1, 1),
        end_dt_exclusive=datetime(2027, 1, 1), rust_bin="unused",
    )
    assert plan["initialization"]["state"] == VALID_FORMAL_NO_L2
    assert plan["mode"] == "incremental"
    assert plan["common_window_anchor_level"] == "L0"

    appended = append_source_row(source_rows(), 125, is_sure=False)
    result = run(tmp_path, rows=appended, update_mode="incremental")
    assert result["status"] == "published"
    after_state = json.loads(
        (symbol_dir / f"{STUB}_L0_to_L4_sidepath_state.json").read_text(encoding="utf-8")
    )
    after_completed = [
        dict(unit)
        for unit in ((after_state.get("levels") or {}).get("L0") or {}).get("final_units") or []
        if str(unit.get("unit_type") or "") == "walk"
    ]
    assert after_completed[: len(before_completed)] == before_completed
    assert not (((after_state.get("levels") or {}).get("L2") or {}).get("segments") or [])
    assert after_state["processing_policy"] == "frozen_completed_pending_only_single_chain_v2"


def test_valid_baseline_failure_preserves_last_publication(tmp_path, monkeypatch):
    seed_observer_state(tmp_path / "symbol")
    assert run(tmp_path, update_mode="full")["status"] == "published"
    receipt = seal_test_publication_receipt(tmp_path)
    before = receipt.read_bytes()
    monkeypatch.setattr(
        higher_level, "_authoritative_same_level_outcome",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("injected authoritative failure")))
    changed = [dict(row) for row in source_rows()]
    changed[-1]["p2"] += 1
    with pytest.raises(RuntimeError, match="injected authoritative failure"):
        higher_level.run_sidepath_high_level(
            changed, symbol="RECOVERY", base_level="1M", stub=STUB,
            symbol_dir=tmp_path / "symbol", mt5_dir=tmp_path / "mt5", mode="sidepath",
            update_mode="incremental")
    assert receipt.read_bytes() == before
    assert read_initialization_journal(tmp_path / "symbol", STUB)[-1]["event"] == "failed"
