from __future__ import annotations

import json
from pathlib import Path

from chan_recursive_engine.pipeline.same_level_recursive import (
    classify_same_level_authoritative,
    classify_same_level_recursive,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"


def _rows(count: int) -> list[dict]:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [dict(row) for row in payload["segments"][:count]]


def test_authoritative_append_recomputes_only_dependency_closed_tail() -> None:
    initial = _rows(40)
    first = classify_same_level_authoritative(initial, symbol="XAUUSD", base_level="5M", algorithm_revision="rev-1")
    assert first["update_mode"] == "full_recompute"
    assert first["requires_full_audit"] is True

    appended = classify_same_level_authoritative(
        _rows(42),
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
        previous_state=first["next_state"],
    )

    assert appended["update_mode"] == "incremental"
    assert appended["requires_full_audit"] is False
    assert appended["diagnostics"]["recomputed_root_segment_count"] < 42
    assert appended["diagnostics"]["root_recompute_range"][0] > 1

    expected = classify_same_level_recursive(_rows(42), symbol="XAUUSD", max_level=4)
    unit_keys = ("start_seg_idx", "end_seg_idx", "unit_type", "direction", "label", "source_layer", "segment_count")
    segment_keys = (
        "source_root_l0_segment_indices", "direction", "source_layer",
        "source_final_unit_label", "segment_count", "source_level_local_indices",
    )
    for actual_level, expected_level in zip(appended["report"]["levels"], expected["levels"]):
        assert [
            [unit.get(key) for key in unit_keys]
            for unit in actual_level["payload"]["final_units"]
        ] == [
            [unit.get(key) for key in unit_keys]
            for unit in expected_level["payload"]["final_units"]
        ]
        assert [
            [segment.get(key) for key in segment_keys]
            for segment in actual_level["next_segments"]
        ] == [
            [segment.get(key) for key in segment_keys]
            for segment in expected_level["next_segments"]
        ]


def test_authoritative_append_rejects_mutation_of_persisted_prefix() -> None:
    initial = _rows(40)
    first = classify_same_level_authoritative(initial, symbol="XAUUSD", base_level="5M", algorithm_revision="rev-1")
    mutated = _rows(42)
    mutated[0]["p1"] = float(mutated[0]["p1"]) + 0.25

    outcome = classify_same_level_authoritative(
        mutated,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
        previous_state=first["next_state"],
    )

    assert outcome["update_mode"] == "fallback_full"
    assert outcome["requires_full_audit"] is True
    assert outcome["diagnostics"]["reason"] == "input_not_append_only"
