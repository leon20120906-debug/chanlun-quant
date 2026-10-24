from __future__ import annotations

import sys
import hashlib
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _klines() -> list[dict[str, object]]:
    return [
        {
            "time": f"2026.01.01 09:0{minute}:00",
            "open": 100.0 + minute,
            "high": 101.0 + minute,
            "low": 99.0 + minute,
            "close": 100.5 + minute,
        }
        for minute in range(5)
    ]


def _segment(idx: int, level: str) -> dict[str, object]:
    return {
        "idx": idx,
        "name": f"{level}.{idx}",
        "direction": "up",
        "dir": "UP",
        "p1": 100.0,
        "p2": 104.0,
        "low": 99.0,
        "high": 105.0,
        "t1": "2026.01.01 09:00:00",
        "t2": "2026.01.01 09:04:00",
        "is_sure": True,
        "source_root_l0_segment_indices": [0],
    }


def test_precomputed_macd_prefix_is_exact_and_rejects_future_or_misaligned_rows() -> None:
    from chan_bsp.macd_input import resolve_prefix_macd_rows
    from chan_recursive_engine.signals.indicators.macd import compute_macd_rows

    klines = _klines()
    full = compute_macd_rows(klines)
    expected = compute_macd_rows(klines[:3])

    assert resolve_prefix_macd_rows(klines[:3], full[:3]) == expected

    with pytest.raises(ValueError, match="row count"):
        resolve_prefix_macd_rows(klines[:3], full)

    misaligned = [dict(row) for row in full[:3]]
    misaligned[-1]["time"] = "2026.01.01 09:03:00"
    with pytest.raises(ValueError, match="timestamp"):
        resolve_prefix_macd_rows(klines[:3], misaligned)


def test_validated_macd_prefix_advances_in_place_without_admitting_future_rows() -> None:
    from chan_bsp.macd_input import (
        advance_prefix_macd_rows,
        resolve_prefix_macd_rows,
        slice_prefix_macd_rows,
    )

    klines = _klines()
    full = resolve_prefix_macd_rows(klines)
    prefix = slice_prefix_macd_rows(full, klines[:2])
    identity = id(prefix)
    expected = slice_prefix_macd_rows(full, klines[:4])

    advanced = advance_prefix_macd_rows(
        full_rows=full,
        prefix_rows=prefix,
        prefix_klines=klines[:4],
    )

    assert id(advanced) == identity
    assert advanced == expected
    assert advanced.macd_revision == expected.macd_revision
    legacy_payload = [
        {
            "time": str(row.get("time") or row.get("time_key") or ""),
            "macd": float(row.get("macd") or 0.0),
            "dif": float(row.get("dif") or 0.0),
            "dea": float(row.get("dea") or 0.0),
        }
        for row in advanced
    ]
    legacy_revision = "sha256:" + hashlib.sha256(
        json.dumps(
            legacy_payload,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    assert advanced.macd_revision == legacy_revision
    assert advanced.source_count == 4
    assert advanced.source_last_time == expected.source_last_time

    with pytest.raises(ValueError, match="cannot shrink"):
        advance_prefix_macd_rows(
            full_rows=full,
            prefix_rows=advanced,
            prefix_klines=klines[:3],
        )
    with pytest.raises(ValueError, match="exceeds validated frozen source"):
        advance_prefix_macd_rows(
            full_rows=full,
            prefix_rows=advanced,
            prefix_klines=[*klines, dict(klines[-1])],
        )


def test_official_bundle_computes_macd_once_for_all_levels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from chan_bsp import bundle as bsp_bundle
    from chan_recursive_engine.signals.indicators import macd as macd_module

    calls = 0
    real_compute = macd_module.compute_macd_rows

    def counted_compute(rows, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        return real_compute(rows, **kwargs)

    monkeypatch.setattr(macd_module, "compute_macd_rows", counted_compute)
    monkeypatch.setattr(bsp_bundle, "detect_first_class_events", lambda **_: [])
    monkeypatch.setattr(bsp_bundle, "detect_second_class_events", lambda **_: [])
    monkeypatch.setattr(bsp_bundle, "detect_third_class_events", lambda **_: [])

    levels = {
        level: {"segments": [{**_segment(0, level), "source_level": "L0"}]}
        for level in ("L0", "L1", "L2", "L3")
    }
    bundle = {
        "levels": levels,
        "centers_by_level": {"L1": [], "L2": [], "L3": []},
    }
    result = bsp_bundle.build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=_klines(),
        contract_validation={
            "passed": True,
            "errors": [],
            "bundle_revision": bsp_bundle._canonical_revision(bundle),
        },
    )
    precomputed = real_compute(_klines())
    shared_result = bsp_bundle.build_official_bsp_event_bundle(
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        klines=_klines(),
        macd_rows=precomputed,
        contract_validation={
            "passed": True,
            "errors": [],
            "bundle_revision": bsp_bundle._canonical_revision(bundle),
        },
    )

    assert result["status"] == "ok"
    assert shared_result == result
    assert calls == 1


