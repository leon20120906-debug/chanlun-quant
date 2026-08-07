from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "generate_recent_500_l0_l1_review_html.py"
SPEC = importlib.util.spec_from_file_location("generate_recent_500_l0_l1_review_html", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _segment(idx: int, root: int, direction: str = "UP") -> dict:
    p1, p2 = (100.0, 101.0) if direction == "UP" else (101.0, 100.0)
    return {
        "idx": idx,
        "name": f"L0.{idx}",
        "direction": direction,
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "t1": f"2026-01-01 00:{idx:02d}:00",
        "t2": f"2026-01-01 00:{idx + 1:02d}:00",
        "source_root_l0_segment_indices": [root],
    }


def _bundle() -> dict:
    levels = {
        level: {"segments": [_segment(1, 100), _segment(2, 101)]}
        for level in ("L0", "L1", "L2", "L3", "L4")
    }
    return {
        "schema_version": "bundle-test-v1",
        "generated_at": "2026-01-01T00:02:00Z",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "manifest": {"revision": "manifest-test"},
        "levels": levels,
        "centers_by_level": {level: [] for level in ("L0", "L1", "L2", "L3")},
    }


def _event(code: str, target_level: str) -> dict:
    return {
        "event_id": f"event-{code}",
        "event_revision": "revision-test",
        "bsp_code": code,
        "bsp_type": int(code[0]),
        "bsp_family": "first_class" if code[0] == "1" else "third_class",
        "side": "buy" if code.endswith("B") else "sell",
        "target_level": target_level,
        "analysis_state": "STRUCTURAL_CANDIDATE",
        "event_time": "2026-01-01 00:01:00",
        "event_price": 100.0,
        "critical_leg": {"segment_idx": 1, "root_l0_segment_indices": [100]},
        "locator_confirmation": {"status": "PENDING", "evidence_complete_at_root_l0_idx": 100},
    }


def test_source_order_normalization_is_zero_based_and_does_not_trust_missing_idx() -> None:
    rows = MODULE._normalize_raw_l0(
        {"segments": [{"name": "seg-a", "t1": "t0"}, {"name": "seg-b", "t1": "t1"}]}
    )

    assert [row["idx"] for row in rows] == [0, 1]
    assert [row["source_original_idx"] for row in rows] == [0, 1]
    assert [row["source_original_name"] for row in rows] == ["seg-a", "seg-b"]


def test_payload_filters_all_non_l1_events_and_keeps_recent_500_default() -> None:
    payload = MODULE.build_l1_review_payload(
        _bundle(),
        {"events": [_event("1B", "L1"), _event("3S", "L2")]},
        input_l0_count=500,
        source_global_root_range=[4984, 5483],
    )

    assert payload["input_l0_count"] == 500
    assert payload["root_min"] == 100
    assert [event["bsp_code"] for event in payload["events"]] == ["1B"]
    assert payload["only_target_level"] == "L1"


def test_html_contains_visible_line_chart_and_l1_labels_only() -> None:
    html = MODULE.build_l1_review_html(
        MODULE.build_l1_review_payload(
            _bundle(),
            {"events": [_event("1B", "L1"), _event("3S", "L2")]},
            input_l0_count=500,
            source_global_root_range=[4984, 5483],
        )
    )

    assert "windowCount=500" in html
    assert '<svg id="chart"' in html
    assert '"bsp_code":"1B"' in html
    assert '"bsp_code":"3S"' not in html
    assert "L1 BSP" in html


def test_manual_review_can_classify_timing_future_function_and_missed_points() -> None:
    html = MODULE.build_l1_review_html(
        MODULE.build_l1_review_payload(
            _bundle(),
            {"events": [_event("1B", "L1")]},
            input_l0_count=500,
            source_global_root_range=[4984, 5483],
        )
    )

    assert "<option value='wrong_time'>" in html
    assert "<option value='future_function'>" in html
    assert 'id="missed-points"' in html
    assert "missed_points_raw" in html
    assert "recent500_l1_manual_review_v2" in html
    assert '<input type="checkbox" data-level="L2"> L2' in html
    assert "const visible={L0:true,L1:true,L2:false,L3:false,L4:false}" in html
    assert "research_verdicts" not in html
