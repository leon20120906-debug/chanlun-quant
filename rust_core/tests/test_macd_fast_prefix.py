from __future__ import annotations

import gc
import json
import math
import sys
import time
import tracemalloc
from datetime import datetime, timedelta
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _trusted(rows, *, generation="test-generation", closed=True):
    from chan_bsp.macd_input import _make_verified_closed_prefix_view

    return _make_verified_closed_prefix_view(
        rows,
        generation_revision=generation,
        closed_prefix_proven=closed,
    )


def _xau_rows(count: int = 50_000) -> list[dict[str, object]]:
    path = (
        ROOT.parent
        / "artifacts"
        / "mt5_sync"
        / "XAUUSD_KL_TYPE_K_1M"
        / "XAUUSD_KL_TYPE_K_1M_combined_klines.json"
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("rows")
    assert isinstance(rows, list) and len(rows) >= count
    return [dict(row) for row in rows[:count]]


def test_real_xau_50k_fast_macd_is_exact_and_reports_timing_memory() -> None:
    from chan_bsp.macd_input import resolve_prefix_macd_rows
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    rows = _xau_rows()
    trusted = _trusted(rows, generation="xau-fast-test")

    gc.collect()
    tracemalloc.start()
    started = time.perf_counter()
    fast = resolve_prefix_macd_rows(trusted)
    fast_elapsed = time.perf_counter() - started
    _, fast_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    started = time.perf_counter()
    legacy = compute_macd_rows(rows)
    legacy_elapsed = time.perf_counter() - started

    # Dict equality includes all timestamps, closes, and indicator floats;
    # this is stricter than a rounded/epsilon comparison.
    assert fast == legacy
    assert len(fast) == 50_000
    assert fast.time_index == trusted.time_index
    revision_cache = getattr(fast._prefix_revisions, "_cache", {})
    assert set(revision_cache) <= {len(fast)}
    assert fast_peak > 0
    print(
        "MACD_FAST_EVIDENCE "
        + json.dumps(
            {
                "symbol": "XAUUSD",
                "rows": len(rows),
                "fast_elapsed_seconds": round(fast_elapsed, 6),
                "legacy_elapsed_seconds": round(legacy_elapsed, 6),
                "fast_peak_bytes": int(fast_peak),
                "fast_output_rows": len(fast),
                "lazy_prefix_revision_cache_entries": len(
                    getattr(fast._prefix_revisions, "_cache", {})
                ),
            },
            sort_keys=True,
        )
    )


def test_trusted_epoch_time_index_skips_historical_timestamp_parse(monkeypatch) -> None:
    import chan_bsp.macd_input as macd_input

    rows = [
        {"time": f"2026-01-01 00:0{index}:00", "close": float(index + 1)}
        for index in range(4)
    ]
    parsed = [datetime(2026, 1, 1, 0, index) for index in range(4)]
    view = macd_input._make_verified_closed_prefix_view(
        rows,
        generation_revision="epoch-index-test",
        time_index=parsed,
        raw_time_tokens=[row["time"] for row in rows],
        order_revision="sha256:precomputed-order-proof",
    )
    monkeypatch.setattr(macd_input, "_kline_time", lambda _row: (_ for _ in ()).throw(AssertionError("historical parse")))
    result = macd_input.resolve_prefix_macd_rows(view)
    assert len(result) == len(rows)
    assert result.time_index == tuple(parsed)


def test_fast_macd_exact_float_boundary_rows() -> None:
    from chan_bsp.macd_input import resolve_prefix_macd_rows
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    rows: list[dict[str, object]] = []
    opened = datetime(2026, 1, 1, 0, 0)
    closes = [1e-300, 1.0, 1e300, -1e-300, 0.0, math.pi]
    for index, close in enumerate(closes):
        rows.append(
            {
                "time": (opened + timedelta(minutes=index)).strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
                "open": close,
                "high": close,
                "low": close,
                "close": close,
            }
        )
    fast = resolve_prefix_macd_rows(_trusted(rows, generation="boundary"))
    legacy = compute_macd_rows(rows)
    assert fast == legacy
    assert all(fast[index][key] == legacy[index][key] for index in range(len(rows)) for key in ("dif", "dea", "macd"))


def test_untrusted_unclosed_reordered_and_proof_mismatch_fall_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.macd_input as macd_input

    rows = [
        {
            "time": f"2026-01-01 00:0{index}:00",
            "close": float(index + 1),
        }
        for index in range(4)
    ]
    calls = 0
    real_fast = macd_input.compute_sorted_prefix_macd_rows

    def counted_fast(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return real_fast(*args, **kwargs)

    monkeypatch.setattr(macd_input, "compute_sorted_prefix_macd_rows", counted_fast)

    # Direct construction has no private generation/closed-prefix capability.
    assert macd_input.resolve_prefix_macd_rows(macd_input.KlinePrefixView(rows))
    assert calls == 0

    # A source that still contains an unproven open tail must not be trusted.
    unclosed = _trusted(rows, generation="open-tail", closed=False)
    assert macd_input.resolve_prefix_macd_rows(unclosed)
    assert calls == 0

    # Mutating a trusted source invalidates its order proof and falls back.
    mismatched = _trusted(
        [
            {"time": f"2026-01-01 00:0{index}:00", "close": float(index + 1)}
            for index in range(4)
        ],
        generation="proof-mismatch",
    )
    mismatched._rows[1]["time"] = "2026-01-01 00:09:00"  # type: ignore[index]
    with pytest.raises(ValueError):
        macd_input.resolve_prefix_macd_rows(mismatched)
    assert calls == 0

    # Out-of-order ordinary input follows the old strict validator, not fast.
    reordered = [dict(row) for row in rows]
    reordered[0], reordered[1] = reordered[1], reordered[0]
    with pytest.raises(ValueError, match="strictly increasing|timestamp"):
        macd_input.resolve_prefix_macd_rows(reordered)
    assert calls == 0


def test_internal_sidepath_signal_adapter_binds_trusted_generation_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.bundle as bundle_module
    from mt5_sync_support import higher_level
    from chan_bsp.macd_input import KlinePrefixView

    captured: dict[str, object] = {}

    def fake_build(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return {"schema_version": "chan_bsp_events_v1", "status": "ok", "events": []}

    monkeypatch.setattr(
        higher_level,
        "validate_l0_to_l4_sidepath_bundle",
        lambda bundle: {"passed": True, "errors": [], "bundle_revision": "b"},
    )
    monkeypatch.setattr(bundle_module, "build_official_bsp_event_bundle", fake_build)
    rows = [
        {"time": f"2026-01-01 00:0{index}:00", "close": float(index + 1)}
        for index in range(4)
    ]
    result = higher_level.build_sidepath_signal_payloads(
        {"mt5_generation": {"revision": "generation-test"}},
        symbol="XAUUSD",
        base_level="1M",
        klines=rows,
        _closed_prefix_proven=True,
    )
    assert result["signal_status"] == "ok"
    view = captured["klines"]
    assert isinstance(view, KlinePrefixView)
    assert view.is_trusted is True
    assert view.generation_revision == "generation-test"
    assert view.closed_prefix_proof["row_count"] == len(rows)
    assert view.closed_prefix_proof["closed_prefix"] is True


def test_trusted_macd_prefix_cache_appends_exactly_without_mutating_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.macd_input as macd_input
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    macd_input.clear_macd_prefix_cache()
    rows = [
        {
            "time": (datetime(2026, 1, 1) + timedelta(minutes=index)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "close": float(1900.0 + (index % 17) * 0.25 + index * 0.01),
        }
        for index in range(1_200)
    ]
    key = macd_input.make_macd_cache_key(
        "XAUUSD", "1M", algorithm_revision="macd-cache-test-v1"
    )
    calls = 0
    cold_compute = macd_input.compute_sorted_prefix_macd_rows

    def counted_compute(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return cold_compute(*args, **kwargs)

    monkeypatch.setattr(macd_input, "compute_sorted_prefix_macd_rows", counted_compute)
    baseline_view = _trusted(rows[:200], generation="cache-generation")
    baseline = macd_input.resolve_prefix_macd_rows(baseline_view, cache_key=key)
    baseline_len = len(baseline)
    baseline_revision = baseline.macd_revision
    baseline_first_row = dict(baseline[0])
    assert calls == 1

    grown = macd_input.resolve_prefix_macd_rows(
        _trusted(rows, generation="cache-generation"), cache_key=key
    )
    legacy = compute_macd_rows(rows)
    assert calls == 1
    assert grown == legacy
    assert grown.macd_revision == macd_input._macd_prefix_revisions(legacy)[-1]
    assert all(type(row).__name__ == "mappingproxy" for row in grown)
    assert len({id(row) for row in grown}) == len(grown)
    assert baseline_len == 200
    assert len(baseline) == baseline_len
    assert baseline.macd_revision == baseline_revision
    assert baseline[0] == baseline_first_row


def test_macd_prefix_cache_invalidates_on_source_key_or_forced_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.macd_input as macd_input
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    macd_input.clear_macd_prefix_cache()
    base_time = datetime(2026, 2, 1)
    rows = [
        {
            "time": (base_time + timedelta(minutes=index)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "close": float(2000 + index * 0.2),
        }
        for index in range(12)
    ]
    key = macd_input.make_macd_cache_key(
        "XAUUSD", "1M", algorithm_revision="macd-cache-test-v1"
    )
    other_key = macd_input.make_macd_cache_key(
        "XAGUSD", "1M", algorithm_revision="macd-cache-test-v1"
    )
    calls = 0
    cold_compute = macd_input.compute_sorted_prefix_macd_rows

    def counted_compute(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return cold_compute(*args, **kwargs)

    monkeypatch.setattr(macd_input, "compute_sorted_prefix_macd_rows", counted_compute)
    assert macd_input.resolve_prefix_macd_rows(_trusted(rows), cache_key=key)
    assert calls == 1

    rewritten = [dict(row) for row in rows]
    rewritten[5]["close"] = 2099.0
    rewritten_result = macd_input.resolve_prefix_macd_rows(
        _trusted(rewritten), cache_key=key
    )
    assert calls == 2
    assert rewritten_result == compute_macd_rows(rewritten)

    shifted = [dict(row) for row in rows]
    shifted[3]["time"] = (base_time + timedelta(minutes=30)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    shifted = shifted[:3] + shifted[3:]
    with pytest.raises(ValueError, match="strictly increasing|timestamp"):
        macd_input.resolve_prefix_macd_rows(_trusted(shifted), cache_key=key)
    assert calls == 2

    shortened = macd_input.resolve_prefix_macd_rows(
        _trusted(rows[:8]), cache_key=key
    )
    assert calls == 3
    assert shortened == compute_macd_rows(rows[:8])

    assert macd_input.resolve_prefix_macd_rows(
        _trusted(rows), cache_key=other_key
    )
    assert calls == 4

    unclosed_rows = rows + [
        {
            "time": (base_time + timedelta(minutes=len(rows))).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "close": 2025.0,
        }
    ]
    unclosed = _trusted(unclosed_rows, closed=False)
    unclosed_result = macd_input.resolve_prefix_macd_rows(unclosed, cache_key=key)
    assert calls == 4
    assert unclosed_result == compute_macd_rows(unclosed_rows)

    forced = macd_input.resolve_prefix_macd_rows(
        _trusted(rows), cache_key=key, force_full=True
    )
    assert calls == 5
    assert forced == compute_macd_rows(rows)
    # The forced cold result is safely reseeded for the next incremental call.
    assert macd_input.resolve_prefix_macd_rows(_trusted(rows), cache_key=key) == forced
    assert calls == 5
    macd_input.clear_macd_prefix_cache()


def test_macd_prefix_cache_respects_custom_periods_on_cold_append_and_force_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.macd_input as macd_input
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    macd_input.clear_macd_prefix_cache()
    rows = [
        {
            "time": (datetime(2026, 3, 1) + timedelta(minutes=index)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "close": float(100 + index * 0.7),
        }
        for index in range(30)
    ]
    key = macd_input.make_macd_cache_key(
        "XAUUSD",
        "1M",
        fast=2,
        slow=5,
        signal=2,
        algorithm_revision="periods-v1",
    )
    calls = 0
    cold_compute = macd_input.compute_sorted_prefix_macd_rows

    def counted_compute(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return cold_compute(*args, **kwargs)

    monkeypatch.setattr(macd_input, "compute_sorted_prefix_macd_rows", counted_compute)
    baseline = macd_input.resolve_prefix_macd_rows(
        _trusted(rows[:10], generation="periods"), cache_key=key
    )
    grown = macd_input.resolve_prefix_macd_rows(
        _trusted(rows, generation="periods"), cache_key=key
    )
    legacy = compute_macd_rows(rows, fast=2, slow=5, signal=2)
    assert calls == 1
    assert baseline == legacy[:10]
    assert grown == legacy
    assert grown.macd_revision == macd_input._macd_prefix_revisions(legacy)[-1]

    forced = macd_input.resolve_prefix_macd_rows(
        _trusted(rows, generation="periods"), cache_key=key, force_full=True
    )
    assert calls == 2
    assert forced == legacy
    macd_input.clear_macd_prefix_cache()


def test_custom_periods_are_preserved_on_untrusted_source_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.macd_input as macd_input
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    rows = [
        {
            "time": (datetime(2026, 6, 1) + timedelta(minutes=index)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "close": float(300 + index * 0.4),
        }
        for index in range(8)
    ]
    key = macd_input.make_macd_cache_key(
        "XAUUSD", "1M", fast=2, slow=5, signal=2, algorithm_revision="fallback-v1"
    )
    view = _trusted(rows, generation="fallback-proof")
    real_fast = macd_input.compute_sorted_prefix_macd_rows
    calls = 0

    def counted_fast(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return real_fast(*args, **kwargs)

    monkeypatch.setattr(macd_input, "compute_sorted_prefix_macd_rows", counted_fast)
    rows[3]["close"] = 999.0
    rows[3]["time"] = "2026-06-01 00:03:30"
    assert view._proof_matches_source() is False
    resolved = macd_input.resolve_prefix_macd_rows(view, cache_key=key)
    expected = compute_macd_rows(rows, fast=2, slow=5, signal=2)
    assert calls == 0
    assert resolved == expected


def test_trusted_view_close_snapshot_invalidates_and_public_rows_are_read_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.macd_input as macd_input
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    rows = [
        {
            "time": f"2026-04-01 00:0{index}:00",
            "close": float(index + 1),
        }
        for index in range(4)
    ]
    view = _trusted(rows, generation="close-proof")
    with pytest.raises(TypeError):
        view[0]["close"] = 999.0  # type: ignore[index]
    with pytest.raises(TypeError):
        next(iter(view))["close"] = 999.0  # type: ignore[index]

    calls = 0
    real_fast = macd_input.compute_sorted_prefix_macd_rows

    def counted_fast(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return real_fast(*args, **kwargs)

    monkeypatch.setattr(macd_input, "compute_sorted_prefix_macd_rows", counted_fast)
    rows[2]["close"] = 1234.0
    assert view._proof_matches_source() is False
    resolved = macd_input.resolve_prefix_macd_rows(view)
    assert calls == 0
    assert resolved == compute_macd_rows(rows)


def test_macd_prefix_cache_lru_respects_entry_and_row_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chan_bsp.macd_input as macd_input

    macd_input.clear_macd_prefix_cache()
    monkeypatch.setattr(macd_input, "_MACD_PREFIX_CACHE_MAX_ENTRIES", 2)
    monkeypatch.setattr(macd_input, "_MACD_PREFIX_CACHE_MAX_ROWS", 4)
    rows = [
        {
            "time": (datetime(2026, 5, 1) + timedelta(minutes=index)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "close": float(50 + index),
        }
        for index in range(2)
    ]
    for index in range(3):
        key = macd_input.make_macd_cache_key(
            f"SYM{index}", "1M", algorithm_revision="lru"
        )
        macd_input.resolve_prefix_macd_rows(
            _trusted(rows, generation=f"lru-{index}"), cache_key=key
        )
        assert len(macd_input._MACD_PREFIX_CACHE) <= 2
        assert macd_input._MACD_PREFIX_CACHE_ROWS <= 4
    assert len(macd_input._MACD_PREFIX_CACHE) == 2
    assert macd_input._MACD_PREFIX_CACHE_ROWS == 4
    macd_input.clear_macd_prefix_cache()
