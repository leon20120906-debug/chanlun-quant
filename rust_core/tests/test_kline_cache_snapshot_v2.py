from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


STUB = "XAUUSD_KL_TYPE_K_1M"


def _rows(start: int, stop: int, *, offset: float = 0.0) -> list[dict[str, object]]:
    return [
        {
            "time": f"2026-01-01 00:{minute:02d}:00",
            "open": float(minute),
            "high": float(minute),
            "low": float(minute),
            "close": float(minute) + offset,
        }
        for minute in range(start, stop)
    ]


def test_snapshot_v2_full_append_proof_matches_independent_full(tmp_path: Path) -> None:
    from mt5_sync_support.kline_cache_store import (
        append_delta,
        commit_full_baseline,
        load_logical_snapshot,
    )

    symbol_dir = tmp_path / "symbol"
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    base = _rows(0, 8)
    commit_full_baseline(
        combined_path=combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        payload={"symbol": "XAUUSD", "base_level": "1M", "rows": base},
        rows=base,
    )
    initial = load_logical_snapshot(
        combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        symbol="XAUUSD",
        base_level="1M",
        strict=True,
    )
    assert initial is not None
    assert initial.strict_validated is True
    epoch = initial.proof.generation_epoch

    # 7 is overlap (historical revision), 8/9 are a newly fetched suffix.
    fetched = _rows(7, 10, offset=0.25)
    merged = [*base[:7], *fetched]
    metadata = append_delta(
        symbol_dir=symbol_dir,
        stub=STUB,
        rows=fetched,
        base_row_count=len(merged) - len(fetched),
        symbol="XAUUSD",
        base_level="1M",
        logical_rows=merged,
    )
    assert metadata["generation_epoch"] == epoch
    assert metadata["generation_index"] == initial.proof.generation_index + 1

    appended = load_logical_snapshot(
        combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        symbol="XAUUSD",
        base_level="1M",
        strict=False,
    )
    assert appended is not None
    assert appended.rows == merged
    assert appended.proof.row_count == len(merged)
    assert appended.closed_rows == merged[:-1]
    ok, reason, _changed = appended.merge_fetched_rows([{"time": "not-a-time"}])
    assert ok is False
    assert reason == "invalid_fetch_time"

    independent_dir = tmp_path / "independent"
    independent = independent_dir / f"{STUB}_combined_klines.json"
    commit_full_baseline(
        combined_path=independent,
        symbol_dir=independent_dir,
        stub=STUB,
        payload={"symbol": "XAUUSD", "base_level": "1M", "rows": merged},
        rows=merged,
    )
    full = load_logical_snapshot(
        independent,
        symbol_dir=independent_dir,
        stub=STUB,
        symbol="XAUUSD",
        base_level="1M",
        strict=True,
    )
    assert full is not None
    assert appended.proof.order_revision == full.proof.order_revision
    assert appended.proof.closed_merkle_revision == full.proof.closed_merkle_revision


def test_snapshot_v2_corruption_identity_and_generation_mismatch_fail_closed(tmp_path: Path) -> None:
    from mt5_sync_support.kline_cache_store import (
        commit_full_baseline,
        generation_path,
        load_logical_snapshot,
    )

    symbol_dir = tmp_path / "symbol"
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    rows = _rows(0, 5)
    commit_full_baseline(
        combined_path=combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        payload={"symbol": "XAUUSD", "base_level": "1M", "rows": rows},
        rows=rows,
    )
    generation = json.loads(generation_path(symbol_dir, STUB).read_text(encoding="utf-8"))
    generation["symbol"] = "EURUSD"
    generation_path(symbol_dir, STUB).write_text(json.dumps(generation), encoding="utf-8")
    assert (
        load_logical_snapshot(
            combined,
            symbol_dir=symbol_dir,
            stub=STUB,
            symbol="XAUUSD",
            base_level="1M",
            strict=False,
        )
        is None
    )

    generation["symbol"] = "XAUUSD"
    generation["row_count"] = int(generation["row_count"]) + 1
    generation_path(symbol_dir, STUB).write_text(json.dumps(generation), encoding="utf-8")
    assert (
        load_logical_snapshot(
            combined,
            symbol_dir=symbol_dir,
            stub=STUB,
            symbol="XAUUSD",
            base_level="1M",
            strict=False,
        )
        is None
    )


def test_snapshot_v2_tail_append_reuses_stable_chunk_digests(tmp_path: Path, monkeypatch) -> None:
    import mt5_sync_support.kline_cache_store as store
    from mt5_sync_support.kline_cache_store import append_delta, commit_full_baseline, load_logical_snapshot

    symbol_dir = tmp_path / "symbol"
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    rows = [
        {
            "time": (datetime(2026, 1, 1) + timedelta(minutes=index)).strftime("%Y-%m-%d %H:%M:%S"),
            "open": float(index),
            "high": float(index),
            "low": float(index),
            "close": float(index),
        }
        for index in range(2500)
    ]
    commit_full_baseline(
        combined_path=combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        payload={"symbol": "XAUUSD", "base_level": "1M", "rows": rows},
        rows=rows,
    )
    snapshot = load_logical_snapshot(
        combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        symbol="XAUUSD",
        base_level="1M",
        strict=False,
    )
    assert snapshot is not None
    snapshot.merge_fetched_rows([rows[-1] | {"close": 999.0}])
    calls = 0
    original = store._chunk_digest

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "_chunk_digest", counted)
    append_delta(
        symbol_dir=symbol_dir,
        stub=STUB,
        rows=[rows[-1] | {"close": 999.0}],
        base_row_count=len(snapshot.rows),
        symbol="XAUUSD",
        base_level="1M",
        logical_rows=snapshot.rows,
        time_keys=snapshot.time_keys,
        epoch_index=snapshot.epoch_index,
        first_changed_ordinal=snapshot.first_changed_ordinal,
    )
    # A 2500-row source has three chunks; only the changed tail chunk is
    # recomputed for the full and closed proof (two digest calls).
    assert calls <= 2


def test_snapshot_v2_value_corruption_with_stat_change_fails_closed(tmp_path: Path) -> None:
    from mt5_sync_support.kline_cache_store import commit_full_baseline, load_logical_snapshot

    symbol_dir = tmp_path / "symbol"
    combined = symbol_dir / f"{STUB}_combined_klines.json"
    rows = _rows(0, 6)
    commit_full_baseline(
        combined_path=combined,
        symbol_dir=symbol_dir,
        stub=STUB,
        payload={"symbol": "XAUUSD", "base_level": "1M", "rows": rows},
        rows=rows,
    )
    payload = json.loads(combined.read_text(encoding="utf-8"))
    payload["rows"][2]["close"] = 999.0
    combined.write_text(json.dumps(payload), encoding="utf-8")
    assert (
        load_logical_snapshot(
            combined,
            symbol_dir=symbol_dir,
            stub=STUB,
            symbol="XAUUSD",
            base_level="1M",
            strict=False,
        )
        is None
    )
