from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _segment(
    idx: int,
    level: str,
    root_start: int,
    root_end: int,
    p1: float,
    p2: float,
) -> dict:
    return {
        "idx": idx,
        "name": f"{level}#{idx}",
        "direction": "UP" if p2 >= p1 else "DOWN",
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "t1": "2026-01-01 09:00:00",
        "t2": "2026-01-01 10:00:00",
        "source_root_l0_segment_indices": list(range(root_start, root_end + 1)),
    }


def test_actual_case_html_contains_all_levels_and_only_confirmed_formal_bsp() -> None:
    from generate_bsp_actual_case_html import build_actual_case_payload, render_html

    levels = {
        "L0": {
            "segments": [
                _segment(0, "L0", 10, 10, 100.0, 110.0),
                _segment(1, "L0", 11, 11, 110.0, 102.0),
            ]
        },
        "L1": {"segments": [_segment(0, "L1", 10, 11, 100.0, 102.0)]},
        "L2": {"segments": [_segment(0, "L2", 10, 11, 100.0, 102.0)]},
        "L3": {"segments": [_segment(0, "L3", 10, 11, 100.0, 102.0)]},
        "L4": {"segments": [_segment(0, "L4", 10, 11, 100.0, 102.0)]},
    }
    bundle = {
        "symbol": "XAUUSD",
        "base_level": "1M",
        "levels": levels,
    }
    confirmed = {
        "event_id": "confirmed",
        "bsp_code": "3B",
        "side": "buy",
        "target_level": "L1",
        "event_time": "2026-01-01 10:00:00",
        "event_price": 102.0,
        "analysis_state": "NESTING_CONFIRMED",
        "critical_leg": {
            "segment_idx": 0,
            "root_l0_segment_indices": [10, 11],
        },
        "locator_confirmation": {
            "status": "CONFIRMED",
            "previous_leg_segment_idx": 0,
            "terminal_leg_segment_idx": 1,
            "confirmed_at": "2026-01-01 10:00:00",
        },
    }
    candidate = {
        **confirmed,
        "event_id": "candidate",
        "bsp_code": "3S",
        "side": "sell",
        "analysis_state": "STRUCTURAL_CANDIDATE",
        "locator_confirmation": {"status": "PENDING"},
    }

    payload = build_actual_case_payload(
        bundle,
        {"symbol": "XAUUSD", "base_level": "1M", "events": [confirmed, candidate]},
    )
    document = render_html(payload)

    assert payload["level_counts"] == {
        "L0": 2,
        "L1": 1,
        "L2": 1,
        "L3": 1,
        "L4": 1,
    }
    assert [event["bsp_code"] for event in payload["events"]] == ["3B"]
    assert "XAUUSD 1M" in document
    assert "L0" in document and "L4" in document
    assert "3B" in document
    assert "candidate" not in document
