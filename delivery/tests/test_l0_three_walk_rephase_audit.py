"""Focused tests for the three-walk rephase diagnostic."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import scripts.audit.analyze_l0_three_walk_rephase as rephase
from scripts.audit.analyze_l0_three_walk_rephase import (
    _rule_predictions,
    _structure_violations,
    audit_three_walk_rephase,
    evaluate_frozen_rule_families,
)


def _fixture(*, unit_length: int = 3) -> dict[str, Any]:
    lengths = [unit_length, unit_length, unit_length]
    start = 4
    units: list[dict[str, Any]] = [
        {
            "unit_type": "walk",
            "start_seg_idx": 1,
            "end_seg_idx": 3,
            "segment_indices": [1, 2, 3],
            "direction": "down",
        }
    ]
    next_idx = start
    for position, length in enumerate(lengths):
        direction = "up" if position % 2 == 0 else "down"
        indices = list(range(next_idx, next_idx + length))
        units.append(
            {
                "unit_type": "walk",
                "start_seg_idx": indices[0],
                "end_seg_idx": indices[-1],
                "segment_indices": indices,
                "direction": direction,
            }
        )
        next_idx = indices[-1] + 1
    units.append(
        {
            "unit_type": "walk",
            "start_seg_idx": next_idx,
            "end_seg_idx": next_idx + 2,
            "segment_indices": list(range(next_idx, next_idx + 3)),
            "direction": "down",
        }
    )
    segments: list[dict[str, Any]] = []
    for idx in range(1, next_idx + 3):
        direction = "up" if idx % 2 == 0 else "down"
        segments.append(
            {
                "idx": idx,
                "p1": 10.0 if direction == "up" else 20.0,
                "p2": 20.0 if direction == "up" else 10.0,
                "high": 100.0,
                "low": 0.0,
                "dir": direction,
                "is_sure": True,
            }
        )
    return {"final_units": units, "segments": segments}


def _extend_fixture_to_17(payload: dict[str, Any]) -> None:
    """Keep tests that use the 10–14/15–17 window source-continuous."""
    for idx in (16, 17):
        direction = "up" if idx % 2 == 0 else "down"
        payload["segments"].append(
            {
                "idx": idx,
                "p1": 10.0 if direction == "up" else 20.0,
                "p2": 20.0 if direction == "up" else 10.0,
                "high": 100.0,
                "low": 0.0,
                "dir": direction,
                "is_sure": True,
            }
        )
    payload["final_units"][4].update(
        {
            "start_seg_idx": 15,
            "end_seg_idx": 17,
            "segment_indices": [15, 16, 17],
        }
    )


def test_enumerates_odd_three_block_alternatives_and_excludes_current() -> None:
    payload = _fixture(unit_length=3)
    _extend_fixture_to_17(payload)
    # Make the third current block five segments: the window total is 11.
    payload["final_units"][3]["end_seg_idx"] = 14
    payload["final_units"][3]["segment_indices"] = list(range(10, 15))
    payload["final_units"][4]["start_seg_idx"] = 15
    payload["final_units"][4]["end_seg_idx"] = 17
    payload["final_units"][4]["segment_indices"] = [15, 16, 17]
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    assert result["window_count"] == 1
    assert result["excluded_current_partition_count"] == 1
    assert {tuple(row["candidate_partition"]["lengths"]) for row in result["candidates"]} == {
        (3, 5, 3),
        (5, 3, 3),
    }
    assert {tuple(row["window_range"]) for row in result["candidates"]} == {(4, 14)}
    assert {tuple(row["outer_ranges"][0]) for row in result["candidates"]} == {(1, 3)}


def test_fixed_outer_window_and_three_bucket_count() -> None:
    payload = _fixture(unit_length=3)
    _extend_fixture_to_17(payload)
    payload["final_units"][3]["end_seg_idx"] = 14
    payload["final_units"][3]["segment_indices"] = list(range(10, 15))
    payload["final_units"][4]["start_seg_idx"] = 15
    payload["final_units"][4]["end_seg_idx"] = 17
    payload["final_units"][4]["segment_indices"] = [15, 16, 17]
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    window = result["windows"][0]
    assert window["outer_ranges"] == [[1, 3], [15, 17]]
    assert all(len(row["candidate_partition"]["ranges"]) == 3 for row in result["candidates"])
    assert all(row["window_range"] == [4, 14] for row in result["candidates"])


def test_structure_rejects_member_count_nine() -> None:
    payload = _fixture(unit_length=5)
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    rejected = [
        row
        for row in result["candidates"]
        if row["first_rejection_gate"] in {"left_structure", "middle_structure", "right_structure"}
    ]
    assert rejected
    assert any("center_segment_count_gte_9" in row[f"{row['first_rejection_gate']}_reason"] for row in rejected)


def test_structure_rejects_overlapping_center_envelopes_with_production_helper() -> None:
    segments = [
        {"idx": 1, "p1": 0.0, "p2": 30.0, "high": 30.0, "low": 0.0},
        {"idx": 2, "p1": 30.0, "p2": 10.0, "high": 20.0, "low": 10.0},
        {"idx": 3, "p1": 10.0, "p2": 25.0, "high": 25.0, "low": 10.0},
        {"idx": 4, "p1": 40.0, "p2": 21.0, "high": 40.0, "low": 21.0},
        {"idx": 5, "p1": 21.0, "p2": 40.0, "high": 40.0, "low": 21.0},
        {"idx": 6, "p1": 45.0, "p2": 25.0, "high": 45.0, "low": 25.0},
        {"idx": 7, "p1": 25.0, "p2": 45.0, "high": 45.0, "low": 25.0},
    ]
    by_idx = {row["idx"]: row for row in segments}
    violations = _structure_violations(
        {"segment_indices": list(range(1, 8))},
        by_idx,
    )
    assert violations is not None
    assert "center_dd_gg_overlap" in violations


def test_direction_alternation_includes_both_external_neighbors() -> None:
    payload = _fixture(unit_length=3)
    _extend_fixture_to_17(payload)
    payload["final_units"][3].update(
        {"start_seg_idx": 10, "end_seg_idx": 14, "segment_indices": list(range(10, 15))}
    )
    payload["final_units"][4].update(
        {"start_seg_idx": 15, "end_seg_idx": 17, "segment_indices": [15, 16, 17]}
    )
    payload["final_units"][4]["direction"] = "up"
    for idx in (15, 16, 17):
        payload["segments"][idx - 1]["dir"] = "up"
        payload["segments"][idx - 1]["p1"] = 10.0
        payload["segments"][idx - 1]["p2"] = 20.0
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    assert result["windows"][0]["unavailable_reason"] == "direction_alternation"


def test_protection_and_pre_existing_frozen_fail_closed() -> None:
    payload = _fixture(unit_length=3)
    payload["final_units"][2]["frozen"] = True
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    assert result["windows"][0]["unavailable_reason"] == "pre_existing_frozen"
    assert result["candidates"] == []

    payload = _fixture(unit_length=3)
    payload["final_units"][2]["connector_protected"] = True
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    assert result["windows"][0]["unavailable_reason"] == "window_protection"


def test_structural_family_boundary_fails_closed() -> None:
    payload = _fixture(unit_length=3)
    payload["final_units"][1]["fallback_structural_family_ids"] = [1]
    payload["final_units"][2]["fallback_structural_family_ids"] = [2]
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    assert result["windows"][0]["unavailable_reason"] == "structural_family_boundary"


def test_manual_labels_are_post_generation_and_hash_is_independent() -> None:
    payload = _fixture(unit_length=3)
    _extend_fixture_to_17(payload)
    payload["final_units"][3]["end_seg_idx"] = 14
    payload["final_units"][3]["segment_indices"] = list(range(10, 15))
    payload["final_units"][4]["start_seg_idx"] = 15
    payload["final_units"][4]["end_seg_idx"] = 17
    payload["final_units"][4]["segment_indices"] = [15, 16, 17]
    without_manual = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    manual = {
        "windows": [
            {
                "ranges": [[4, 6], [7, 11], [12, 14]],
                "label": "accept",
            }
        ]
    }
    with_manual = audit_three_walk_rephase(
        payload["final_units"],
        payload["segments"],
        manual_payload=manual,
    )
    assert with_manual["candidate_summary_hash"] == without_manual["candidate_summary_hash"]
    assert with_manual["manual_label_attached_count"] == 2
    assert sum(bool(row.get("manual_label")) for row in with_manual["candidates"]) == 1
    assert sum("manual_label" in row for row in with_manual["candidates"]) == 2
    assert all("manual_label" not in row for row in without_manual["candidates"])


def test_real_manual_segments_reconstruct_full_three_segment_truth() -> None:
    payload = _fixture(unit_length=3)
    _extend_fixture_to_17(payload)
    payload["final_units"][3]["end_seg_idx"] = 14
    payload["final_units"][3]["segment_indices"] = list(range(10, 15))
    manual = {
        "segments": [
            {"manual_segment_id": 1, "start_seg_idx": 4, "end_seg_idx": 6},
            {"manual_segment_id": 2, "start_seg_idx": 7, "end_seg_idx": 11},
            {"manual_segment_id": 3, "start_seg_idx": 12, "end_seg_idx": 14},
        ]
    }
    result = audit_three_walk_rephase(
        payload["final_units"], payload["segments"], manual_payload=manual
    )
    labels = {
        tuple(row["candidate_partition"]["lengths"]): row["manual_label"]
        for row in result["candidates"]
    }
    assert labels == {(3, 5, 3): True, (5, 3, 3): False}
    assert result["manual_label_attached_count"] == 2


def test_existing_full_exact_regression_flag_is_exposed() -> None:
    payload = _fixture(unit_length=3)
    manual = {
        "windows": [{"ranges": [[4, 6], [7, 9], [10, 12]], "label": "accept"}]
    }
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"], manual_payload=manual)
    assert result["windows"][0]["full_exact_regression"]["manual_match"] is True
    assert result["windows"][0]["full_exact_regression"]["current_partition_excluded"] is True


def test_train_rule_is_frozen_before_holdout() -> None:
    candidates = [
        {
            "candidate_id": "train-1",
            "window_range": [1, 10],
            "accepted": True,
            "features": {"favorable_move_delta": 1.0, "strict_endpoint_extreme_score_total": 2, "pivot_window_count_total": 1},
        },
        {
            "candidate_id": "train-2",
            "window_range": [1, 10],
            "accepted": False,
            "features": {"favorable_move_delta": -1.0, "strict_endpoint_extreme_score_total": 0, "pivot_window_count_total": 0},
        },
        {
            "candidate_id": "holdout-1",
            "window_range": [11, 20],
            "accepted": True,
            "features": {"favorable_move_delta": 1.0, "strict_endpoint_extreme_score_total": 2, "pivot_window_count_total": 1},
        },
    ]
    result = evaluate_frozen_rule_families(
        candidates,
        labels={"train-1": True, "train-2": False, "holdout-1": False},
        train_end=10,
        holdout_start=11,
    )
    assert result["selection"]["selection_split"] == "train_only"
    assert result["selection"]["holdout_used_for_selection"] is False
    assert result["selection"]["rule_frozen_before_holdout"] is True
    assert result["selection"]["selected_rule"] == "A"


def test_window_guard_rejects_gap_and_even_current_block() -> None:
    payload = _fixture(unit_length=3)
    payload["final_units"][1].update(
        {"start_seg_idx": 5, "end_seg_idx": 7, "segment_indices": [5, 6, 7]}
    )
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    assert result["windows"][0]["unavailable_reason"] == "window_units_not_strictly_adjacent"

    payload = _fixture(unit_length=3)
    _extend_fixture_to_17(payload)
    payload["final_units"][1].update(
        {"start_seg_idx": 4, "end_seg_idx": 7, "segment_indices": [4, 5, 6, 7]}
    )
    payload["final_units"][2].update(
        {"start_seg_idx": 8, "end_seg_idx": 10, "segment_indices": [8, 9, 10]}
    )
    payload["final_units"][3].update(
        {"start_seg_idx": 11, "end_seg_idx": 13, "segment_indices": [11, 12, 13]}
    )
    payload["final_units"][4].update(
        {"start_seg_idx": 14, "end_seg_idx": 16, "segment_indices": [14, 15, 16]}
    )
    result = audit_three_walk_rephase(payload["final_units"], payload["segments"])
    assert result["windows"][0]["unavailable_reason"] == "current_partition_not_odd_min"


def test_rule_c_requires_a_and_b_with_nonnegative_evidence_deltas() -> None:
    candidate = {
        "accepted": True,
        "features": {
            "favorable_move_delta": 1.0,
            "strict_endpoint_extreme_score_delta": -1,
            "pivot_window_count_delta": 0,
        },
    }
    predictions = _rule_predictions(candidate)
    assert predictions["A"] is True
    assert predictions["B"] is True
    assert predictions["C"] is False


def test_run_classifies_as_of_prefix_before_loading_manual(tmp_path: Any, monkeypatch: Any) -> None:
    payload = _fixture(unit_length=3)
    _extend_fixture_to_17(payload)
    input_path = tmp_path / "root.json"
    input_path.write_text("{}", encoding="utf-8")
    manual_path = tmp_path / "manual.json"
    manual_path.write_text('{"segments": []}', encoding="utf-8")
    calls: list[tuple[str, Any]] = []

    monkeypatch.setattr(
        rephase,
        "_load_root_l0",
        lambda _: (deepcopy(payload["segments"]), {"input_row_count": 17}),
    )
    monkeypatch.setattr(
        rephase,
        "_analysis_payload_from_authoritative",
        lambda report, *, expected_input_count: (
            calls.append(("analysis", expected_input_count)) or {
                "units": deepcopy(payload["final_units"]),
                "l0": deepcopy(payload["segments"]),
            },
            {"stub": True},
        ),
    )
    import chan_recursive_engine.pipeline.same_level_recursive as same_level

    def fake_classify(rows: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        calls.append(("classify", len(rows), kwargs))
        return {"report": {"stub": True}}

    monkeypatch.setattr(same_level, "classify_same_level_authoritative", fake_classify)
    result = rephase.run(
        input_path=input_path,
        manual_path=manual_path,
        domain_start=1,
        domain_end=17,
        train_end=10,
        holdout_start=11,
    )
    assert calls[0][0] == "classify"
    assert calls[0][1] == 17
    assert calls[0][2]["force_full"] is True
    assert result["runner"]["mode"] == "force_full_recompute"
    assert result["runner"]["previous_state_used"] is False
    assert result["runner"]["manual_loaded_after_production_call"] is True
