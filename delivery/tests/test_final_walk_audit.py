from __future__ import annotations

import copy
import json
from pathlib import Path

from chan_recursive_engine.pipeline.final_walk_audit import (
    audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)
from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks


REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = REPO_ROOT / "artifacts" / "l0_trend_visualization"


def test_real_500_audit_is_read_only_and_classifies_known_issue_types() -> None:
    payload = json.loads((ARTIFACTS / "l0_same_level_walks_500.json").read_text(encoding="utf-8"))
    frozen = copy.deepcopy(payload["final_units"])

    report = audit_final_same_level_walks(payload)

    assert payload["final_units"] == frozen
    assert report["audited_walk_count"] == len(payload["final_units"])
    assert report["pending_count"] == 0
    assert report["pass_count"] + report["fail_count"] == report["audited_walk_count"]
    assert set(report["issue_counts"]).issubset(
        {
            "unresolved_upgrade_a_center_gte_9",
            "unresolved_upgrade_b_ggdd_overlap",
            "endpoint_not_at_required_extremes",
            "illegal_segment_count",
            "first_last_segment_direction_mismatch",
            "net_direction_mismatch",
        }
    )


def test_endpoint_audit_only_applies_strict_extremes_from_five_segments() -> None:
    payload = json.loads((ARTIFACTS / "l0_same_level_walks_500.json").read_text(encoding="utf-8"))
    report = audit_final_same_level_walks(payload)
    for row in report["unit_audits"]:
        endpoint = row.get("endpoint_audit")
        if not endpoint:
            continue
        if int(row["segment_count"]) < 5:
            assert endpoint["status"] == "short_walk_not_required"


def test_fallback_repair_reduces_failures_without_mutating_or_losing_segments() -> None:
    payload = json.loads((ARTIFACTS / "l0_same_level_walks_500.json").read_text(encoding="utf-8"))
    frozen = copy.deepcopy(payload["final_units"])
    result = repair_final_same_level_walks(payload)

    assert payload["final_units"] == frozen
    assert result["after_audit"]["fail_count"] < result["before_audit"]["fail_count"]
    units = result["final_units"]
    covered = [int(value) for row in units for value in row["segment_indices"]]
    assert covered == list(range(1, len(payload["segments"]) + 1))
    assert all(
        (int(row["segment_count"]) >= 3 and int(row["segment_count"]) % 2 == 1)
        or (int(row["segment_count"]) == 1 and bool(row.get("ggdd_single_segment_turn")))
        for row in units
    )
    assert all(
        str(left["direction"]) != str(right["direction"])
        for left, right in zip(units, units[1:])
    )
    assert result["after_audit"]["issue_counts"].get("unresolved_upgrade_a_center_gte_9", 0) == 0
    assert result["after_audit"]["issue_counts"].get("unresolved_upgrade_b_ggdd_overlap", 0) == 0


def test_last_segment_full_range_is_an_allowed_endpoint_exception() -> None:
    payload = json.loads((ARTIFACTS / "l0_same_level_walks_500.json").read_text(encoding="utf-8"))
    report = audit_final_same_level_walks(payload)
    row = next(unit for unit in report["unit_audits"] if int(unit["start_seg_idx"]) == 89)
    assert row["endpoint_audit"]["status"] == "allowed_last_segment_full_range_exception"
    assert "endpoint_not_at_required_extremes" not in row["issue_types"]


def test_higher_level_endpoint_audit_uses_visual_vertices_not_nested_wicks() -> None:
    segments = [
        {"idx": 1, "p1": 1.0, "p2": 2.0, "low": 0.8, "high": 2.0, "dir": "UP"},
        {"idx": 2, "p1": 2.0, "p2": 1.4, "low": 1.2, "high": 2.1, "dir": "DOWN"},
        {"idx": 3, "p1": 1.4, "p2": 1.8, "low": 0.7, "high": 1.9, "dir": "UP"},
        {"idx": 4, "p1": 1.8, "p2": 1.5, "low": 1.3, "high": 2.2, "dir": "DOWN"},
        {"idx": 5, "p1": 1.5, "p2": 2.4, "low": 1.1, "high": 2.5, "dir": "UP"},
    ]
    unit = {
        "final_unit_id": 0,
        "unit_type": "walk",
        "start_seg_idx": 1,
        "end_seg_idx": 5,
        "segment_indices": [1, 2, 3, 4, 5],
        "segment_count": 5,
        "direction": "up",
    }
    report = audit_final_same_level_walks({"base_level": "L1", "segments": segments, "final_units": [unit]})
    endpoint = report["unit_audits"][0]["endpoint_audit"]
    assert endpoint["extreme_basis"] == "visual_p1_p2_endpoints"
    assert endpoint["status"] == "strict_both_endpoints"


def test_one_segment_single_endpoint_displacement_is_minor_not_severe() -> None:
    row = {
        "status": "fail",
        "start_seg_idx": 10,
        "end_seg_idx": 14,
        "issue_types": ["endpoint_not_at_required_extremes"],
        "endpoint_audit": {
            "start_is_strict_extreme": True,
            "end_is_strict_extreme": False,
            "end_shift_segments": -1,
        },
    }
    assert classify_final_walk_issue_severity(row, input_segment_count=100) == "minor_endpoint_deviation"


def test_short_walk_with_opposite_net_geometry_is_an_error() -> None:
    segments = [
        {"idx": 1, "p1": 10.0, "p2": 9.0, "high": 10.0, "low": 9.0, "dir": "DOWN"},
        {"idx": 2, "p1": 9.0, "p2": 12.0, "high": 12.0, "low": 9.0, "dir": "UP"},
        {"idx": 3, "p1": 12.0, "p2": 11.0, "high": 12.0, "low": 11.0, "dir": "DOWN"},
    ]
    unit = {
        "final_unit_id": 0,
        "unit_type": "walk",
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "segment_indices": [1, 2, 3],
        "segment_count": 3,
        "direction": "down",
    }
    report = audit_final_same_level_walks({"base_level": "L0", "segments": segments, "final_units": [unit]})
    assert "net_direction_mismatch" in report["failed_units"][0]["issue_types"]
    assert classify_final_walk_issue_severity(report["failed_units"][0], input_segment_count=3) == "severe"
