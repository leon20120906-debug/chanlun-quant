"""Focused tests for the structural-neighbor freeze audit."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

import chan_recursive_engine.pipeline.l0_movement_classifier as classifier
import chan_recursive_engine.pipeline.formal_walk_confirmation as formal_confirmation
from chan_recursive_engine.pipeline.final_walk_repair import _repair_event_unit_snapshot
from scripts.audit.analyze_l0_structural_neighbor_freeze import (
    _pre_freeze_mapping,
    audit_structural_neighbor_freeze,
)


def _fixture() -> dict[str, Any]:
    directions = [
        "down", "up", "down", "up", "down", "up", "down", "up",
        "down", "up", "down", "up", "down", "up", "down", "up",
    ]
    segments: list[dict[str, Any]] = []
    for idx, direction in enumerate(directions, start=1):
        if direction == "up":
            p1, p2 = 10.0, 20.0
        else:
            p1, p2 = 20.0, 10.0
        segments.append(
            {
                "idx": idx,
                "p1": p1,
                "p2": p2,
                "high": 100.0,
                "low": 0.0,
                "dir": direction,
                "is_sure": True,
            }
        )
    units = [
        {"final_unit_id": 0, "unit_type": "walk", "start_seg_idx": 1, "end_seg_idx": 3, "segment_indices": [1, 2, 3], "direction": "down"},
        {"final_unit_id": 1, "unit_type": "walk", "start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [4, 5, 6], "direction": "up", "frozen": True, "source_layer": "fallback_structural_neighbor_repartition", "source_final_unit_ids": [99]},
        {"final_unit_id": 2, "unit_type": "walk", "start_seg_idx": 7, "end_seg_idx": 11, "segment_indices": [7, 8, 9, 10, 11], "direction": "down", "frozen": True, "source_layer": "fallback_structural_neighbor_repartition", "source_final_unit_ids": [99]},
        {"final_unit_id": 3, "unit_type": "walk", "start_seg_idx": 12, "end_seg_idx": 16, "segment_indices": [12, 13, 14, 15, 16], "direction": "up"},
    ]
    event_source = [deepcopy(units[1]), deepcopy(units[2])]
    event_outer = {"left": deepcopy(units[0]), "right": deepcopy(units[3])}
    event_selected = [deepcopy(units[1]), deepcopy(units[2])]
    repair_event_id = "fixture-structural-neighbor-1"
    for unit in event_selected:
        unit["created_by_repair_event_id"] = repair_event_id
    selected_blocks_pre_freeze = [
        {
            "repair_event_id": repair_event_id,
            "start_seg_idx": int(unit["start_seg_idx"]),
            "end_seg_idx": int(unit["end_seg_idx"]),
            "segment_indices": list(unit["segment_indices"]),
            "direction": unit["direction"],
            "unit_type": "walk",
        }
        for unit in event_selected
    ]
    return {
        "segments": segments,
        "final_units": units,
        "final_assembly_repairs": [
            {
                "repair_type": "structural_neighbor_repartition",
                "source_final_unit_id": 99,
                "repair_event_id": repair_event_id,
                "source_ranges": [[4, 12]],
                "replacement_ranges": [[4, 6], [7, 11]],
                "selected_ranges": [[4, 6], [7, 11]],
                "rescue_radius": 1,
                "source_units_snapshot": event_source,
                "outer_units_snapshot": event_outer,
                "selected_units_snapshot": event_selected,
                "selected_blocks_pre_freeze": selected_blocks_pre_freeze,
                "partition_profile": "final_fallback_structural",
                "partition_score": [2, 3, 4],
                "solver_kind": "partition_decision",
                "score_unavailable": False,
                "frozen_created_here": True,
                "event_index": 1,
            }
        ],
    }


def _unfreeze_event_selected_snapshots(payload: dict[str, Any]) -> None:
    # The post-repair frozen bit is deliberately retained.  The audit may
    # ignore it only when the event identity proves that this event created it.
    return


def _event_audit(result: Mapping[str, Any]) -> Mapping[str, Any]:
    rows = result["structural_neighbor_events"]
    assert len(rows) == 1
    return rows[0]


def _candidate(result: Mapping[str, Any], *, delta: int = 2) -> Mapping[str, Any]:
    rows = [row for row in result["candidates"] if int(row["delta"]) == delta]
    assert len(rows) == 1
    return rows[0]


def test_retained_replacement_proves_freeze_created_here() -> None:
    result = audit_structural_neighbor_freeze(_fixture())
    event = _event_audit(result)
    assert event["frozen_created_here"] is True
    assert event["frozen_created_here_evidence"] == "replacement_units_explicitly_frozen_and_owned"
    assert event["final_replacement_ranges_present"] is True
    assert event["subsequent_repair_coverage"] == []


def test_active_later_repair_is_reported_as_coverage_not_new_freeze() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"].append(
        {
            "repair_type": "endpoint_repartition",
            "source_range": [4, 11],
            "replacement_ranges": [[4, 8], [9, 11]],
            "event_index": 2,
        }
    )
    payload["final_units"] = [
        payload["final_units"][0],
        {"final_unit_id": 1, "unit_type": "walk", "start_seg_idx": 4, "end_seg_idx": 8, "segment_indices": [4, 5, 6, 7, 8], "direction": "up"},
        {"final_unit_id": 2, "unit_type": "walk", "start_seg_idx": 9, "end_seg_idx": 11, "segment_indices": [9, 10, 11], "direction": "down"},
        payload["final_units"][3],
    ]
    event = _event_audit(audit_structural_neighbor_freeze(payload))
    assert event["frozen_created_here"] is True
    assert event["subsequent_repair_coverage"]
    assert event["final_replacement_ranges_present"] is False


def test_positive_gain_does_not_override_center_overlap_rejection(monkeypatch: Any) -> None:
    payload = _fixture()
    for unit in payload["final_units"][1:3]:
        unit["frozen"] = False
    _unfreeze_event_selected_snapshots(payload)
    original_structure = classifier._walk_structure_violations
    original_move = classifier._candidate_favorable_move

    def fake_structure(*args: Any, **kwargs: Any) -> list[str]:
        return ["center_dd_gg_overlap"]

    def fake_move(candidate: Mapping[str, Any], _: Mapping[int, Mapping[str, Any]]) -> float:
        return 10.0 if (int(candidate["start_seg_idx"]) == 4 and int(candidate["end_seg_idx"]) == 8) else 1.0

    monkeypatch.setattr(classifier, "_walk_structure_violations", fake_structure)
    monkeypatch.setattr(classifier, "_candidate_favorable_move", fake_move)
    try:
        candidate = _candidate(audit_structural_neighbor_freeze(payload))
    finally:
        monkeypatch.setattr(classifier, "_walk_structure_violations", original_structure)
        monkeypatch.setattr(classifier, "_candidate_favorable_move", original_move)
    assert candidate["favorable_move"]["gain"] > 0
    assert candidate["first_rejection_gate"] == "left_structure"
    assert candidate["left_structure_violations"] == ["center_dd_gg_overlap"]


def test_unconfirmed_source_rejects_candidate_at_formal_confirmation() -> None:
    payload = _fixture()
    for unit in payload["final_units"][1:3]:
        unit["frozen"] = False
    _unfreeze_event_selected_snapshots(payload)
    payload["segments"][3]["is_sure"] = False
    candidate = _candidate(audit_structural_neighbor_freeze(payload))
    assert candidate["first_rejection_gate"] == "current_pair_confirmed"
    assert candidate["current_pair_confirmation"]["left"]["status"] == "reject"


def test_manual_association_happens_after_and_does_not_change_candidates() -> None:
    payload = _fixture()
    without_manual = audit_structural_neighbor_freeze(payload)
    with_manual = audit_structural_neighbor_freeze(
        deepcopy(payload),
        manual_payload={"segments": [{"start_seg_idx": 4, "end_seg_idx": 8, "segment_count": 5}]},
    )
    assert [
        (row["event_index"], row["delta"], row["new_boundary"], row["first_rejection_gate"])
        for row in without_manual["candidates"]
    ] == [
        (row["event_index"], row["delta"], row["new_boundary"], row["first_rejection_gate"])
        for row in with_manual["candidates"]
    ]
    assert with_manual["manual_associations"]


def test_frozen_created_here_is_not_inferred_from_final_snapshot() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"][0].pop("frozen_created_here")
    event = _event_audit(audit_structural_neighbor_freeze(payload))
    assert event["frozen_created_here"] is None
    assert event["frozen_created_here_status"] == "not_proven"
    assert event["frozen_created_here_evidence"] == "explicit_event_boolean_missing"


def test_pre_freeze_projection_requires_explicit_true_freeze_creation() -> None:
    for value in (None, False):
        payload = _fixture()
        if value is None:
            payload["final_assembly_repairs"][0].pop("frozen_created_here")
        else:
            payload["final_assembly_repairs"][0]["frozen_created_here"] = value
        result = audit_structural_neighbor_freeze(payload)
        event = _event_audit(result)
        assert event["pre_freeze_snapshot_status"] == "unavailable"
        assert all(
            row["unavailable_reason"] == "selected_pair_pre_freeze_mapping_unavailable"
            for row in result["candidates"]
        )
        assert all("explicit:frozen" not in row.get("ignored_for_pre_freeze", {}).get("left", []) for row in result["candidates"])


def test_empty_high_priority_event_container_does_not_shadow_repairs() -> None:
    payload = _fixture()
    payload["repair_events"] = []
    event = _event_audit(audit_structural_neighbor_freeze(payload))
    assert event["event"]["event_container"] == "final_assembly_repairs"


def test_fallback_repair_repairs_are_normalized_and_missing_events_are_unavailable() -> None:
    payload = _fixture()
    event = payload.pop("final_assembly_repairs")[0]
    payload["fallback_repair"] = {"repairs": [event]}
    result = audit_structural_neighbor_freeze(payload)
    assert result["status"] == "available"
    assert result["structural_neighbor_event_count"] == 1
    assert _event_audit(result)["event"]["event_container"] == "repairs"

    missing = deepcopy(payload)
    missing.pop("fallback_repair")
    unavailable = audit_structural_neighbor_freeze(missing)
    assert unavailable["status"] == "unavailable"
    assert "repair_events_missing" in unavailable["unavailable_reason"]


def test_candidates_use_event_time_snapshots_not_final_units() -> None:
    payload = _fixture()
    _unfreeze_event_selected_snapshots(payload)
    payload["final_units"][1]["start_seg_idx"] = 4
    payload["final_units"][1]["end_seg_idx"] = 8
    payload["final_units"][1]["segment_indices"] = [4, 5, 6, 7, 8]
    payload["final_units"][2]["start_seg_idx"] = 9
    payload["final_units"][2]["end_seg_idx"] = 11
    payload["final_units"][2]["segment_indices"] = [9, 10, 11]
    result = audit_structural_neighbor_freeze(payload)
    candidate = _candidate(result)
    assert candidate["left_unit"]["range"] == [4, 6]
    assert candidate["right_unit"]["range"] == [7, 11]


def test_candidate_reports_current_pair_and_outer_protection() -> None:
    payload = _fixture()
    _unfreeze_event_selected_snapshots(payload)
    payload["final_assembly_repairs"][0]["outer_units_snapshot"]["left"]["frozen"] = True
    candidate = _candidate(audit_structural_neighbor_freeze(payload))
    assert candidate["current_pair_confirmation"]["left"]["status"] == "pass"
    assert "explicit:frozen" in candidate["pair_protection"]["outer_left"]
    assert candidate["first_rejection_gate"] == "pair_protection"


def test_current_pair_confirmation_has_separate_gate_from_candidate_confirmation(monkeypatch: Any) -> None:
    payload = _fixture()
    _unfreeze_event_selected_snapshots(payload)

    def assessor(unit: Mapping[str, Any], rows: list[Mapping[str, Any]], **_: Any) -> dict[str, Any]:
        indices = [int(row["idx"]) for row in rows]
        current_ranges = (
            {1, 2, 3},
            {4, 5, 6},
            {7, 8, 9, 10, 11},
            {12, 13, 14, 15, 16},
        )
        return {"confirmed": set(indices) in current_ranges}

    monkeypatch.setattr(formal_confirmation, "assess_formal_walk_confirmation", assessor)
    candidate = _candidate(audit_structural_neighbor_freeze(payload))

    assert candidate["current_pair_confirmation"]["left"]["status"] == "pass"
    assert candidate["current_pair_confirmation"]["right"]["status"] == "pass"
    assert candidate["gate_statuses"]["current_pair_confirmed"] == "pass"
    assert candidate["left_confirmation"]["status"] == "reject"
    assert candidate["first_rejection_gate"] == "left_confirmation"
    assert candidate["evaluated_gates"].count("left_confirmation") == 1


def test_owned_post_freeze_is_ignored_only_for_pre_freeze_pair_protection() -> None:
    candidate = _candidate(audit_structural_neighbor_freeze(_fixture()))
    assert "explicit:frozen" in candidate["raw_protection_reasons"]["left"]
    assert candidate["effective_pre_freeze_protection_reasons"]["left"] == []
    assert candidate["ignored_for_pre_freeze"]["left"] == ["explicit:frozen"]
    assert candidate["gate_statuses"]["pair_protection"] == "pass"


def test_non_freeze_protection_survives_pre_freeze_projection() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"][0]["selected_units_snapshot"][0]["connector_protected"] = True
    candidate = _candidate(audit_structural_neighbor_freeze(payload))
    assert "explicit:connector_protected" in candidate["raw_protection_reasons"]["left"]
    assert "explicit:connector_protected" in candidate["effective_pre_freeze_protection_reasons"]["left"]
    assert candidate["ignored_for_pre_freeze"]["left"] == ["explicit:frozen"]
    assert candidate["gate_statuses"]["pair_protection"] == "reject"


def test_external_outer_freeze_is_not_ignored() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"][0]["outer_units_snapshot"]["left"]["frozen"] = True
    candidate = _candidate(audit_structural_neighbor_freeze(payload))
    assert "explicit:frozen" in candidate["raw_protection_reasons"]["outer_left"]
    assert "explicit:frozen" in candidate["effective_pre_freeze_protection_reasons"]["outer_left"]
    assert candidate["ignored_for_pre_freeze"]["outer_left"] == []
    assert candidate["gate_statuses"]["pair_protection"] == "reject"


def test_mismatched_pre_freeze_event_mapping_is_unavailable() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"][0]["selected_blocks_pre_freeze"][0]["repair_event_id"] = "other-event"
    result = audit_structural_neighbor_freeze(payload)
    event = _event_audit(result)
    assert event["pre_freeze_snapshot_status"] == "unavailable"
    assert "event_id_mismatch" in event["pre_freeze_snapshot_reason"]
    assert result["candidates"]
    assert all(row["unavailable_reason"] == "selected_pair_pre_freeze_mapping_unavailable" for row in result["candidates"])


def test_pre_freeze_mapping_rejects_swapped_distinct_indices_on_same_ranges() -> None:
    payload = _fixture()
    event = payload["final_assembly_repairs"][0]
    event["replacement_ranges"] = [[4, 6], [4, 6]]
    event["selected_ranges"] = [[4, 6], [4, 6]]
    pre = event["selected_blocks_pre_freeze"]
    post = event["selected_units_snapshot"]
    pre[0].update({"start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [4, 5, 6]})
    pre[1].update({"start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [7, 8, 9]})
    post[0].update({"start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [7, 8, 9]})
    post[1].update({"start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [4, 5, 6]})
    status, reason, _ = _pre_freeze_mapping(
        event,
        selected_ranges=event["selected_ranges"],
        selected_blocks_pre_freeze=pre,
        selected_units_snapshot=post,
    )
    assert status == "unavailable"
    assert reason == "selected_block_mapping_order_mismatch"


def test_repair_event_snapshot_retains_all_singleton_turn_flags() -> None:
    unit = {
        "unit_type": "walk",
        "start_seg_idx": 5,
        "end_seg_idx": 5,
        "segment_indices": [5],
        "single_segment_turn": True,
        "ggdd_single_segment_turn": True,
        "endpoint_single_segment_turn": True,
    }
    snapshot = _repair_event_unit_snapshot(unit)
    assert snapshot is not None
    assert snapshot["single_segment_turn"] is True
    assert snapshot["ggdd_single_segment_turn"] is True
    assert snapshot["endpoint_single_segment_turn"] is True


def test_repair_coverage_distinguishes_intersects_full_and_replaces() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"].append(
        {
            "repair_type": "endpoint_repartition",
            "source_range": [4, 11],
            "replacement_ranges": [[4, 6], [7, 11]],
        }
    )
    coverage = _event_audit(audit_structural_neighbor_freeze(payload))["subsequent_repair_coverage"]
    assert coverage == [
        {
            "event_index": 1,
            "event_order": 1,
            "repair_type": "endpoint_repartition",
            "source_ranges": [[4, 11]],
            "replacement_ranges": [[4, 6], [7, 11]],
            "intersects": True,
            "source_covers": True,
            "replacement_covers": True,
            "fully_covers": True,
            "replaces": True,
        }
    ]


def test_repair_coverage_requires_full_source_and_replacement_presence() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"].append(
        {
            "repair_type": "endpoint_repartition",
            "source_range": [4, 8],
            "replacement_ranges": [[4, 8]],
        }
    )
    coverage = _event_audit(audit_structural_neighbor_freeze(payload))["subsequent_repair_coverage"]
    assert coverage == [
        {
            "event_index": 1,
            "event_order": 1,
            "repair_type": "endpoint_repartition",
            "source_ranges": [[4, 8]],
            "replacement_ranges": [[4, 8]],
            "intersects": True,
            "source_covers": False,
            "replacement_covers": False,
            "fully_covers": False,
            "replaces": False,
        }
    ]


def test_repair_coverage_does_not_mark_source_only_event_as_replacement() -> None:
    payload = _fixture()
    payload["final_assembly_repairs"].append(
        {
            "repair_type": "endpoint_repartition",
            "source_range": [4, 11],
        }
    )
    coverage = _event_audit(audit_structural_neighbor_freeze(payload))["subsequent_repair_coverage"]
    assert coverage[0]["source_covers"] is True
    assert coverage[0]["replacement_covers"] is False
    assert coverage[0]["replaces"] is False


def test_internal_selected_pair_uses_selected_neighbors_as_outer_context() -> None:
    payload = _fixture()
    for idx in (17, 18):
        direction = "up" if idx % 2 else "down"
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
    selected = [
        {"unit_type": "walk", "start_seg_idx": 4, "end_seg_idx": 6, "segment_indices": [4, 5, 6], "segment_count": 3, "direction": "up", "frozen": False},
        {"unit_type": "walk", "start_seg_idx": 7, "end_seg_idx": 9, "segment_indices": [7, 8, 9], "segment_count": 3, "direction": "down", "frozen": False},
        {"unit_type": "walk", "start_seg_idx": 10, "end_seg_idx": 12, "segment_indices": [10, 11, 12], "segment_count": 3, "direction": "up", "frozen": False},
        {"unit_type": "walk", "start_seg_idx": 13, "end_seg_idx": 15, "segment_indices": [13, 14, 15], "segment_count": 3, "direction": "down", "frozen": False},
    ]
    event = payload["final_assembly_repairs"][0]
    event["source_ranges"] = [[4, 15]]
    event["replacement_ranges"] = [[4, 6], [7, 9], [10, 12], [13, 15]]
    event["selected_ranges"] = deepcopy(event["replacement_ranges"])
    event["source_units_snapshot"] = deepcopy(selected)
    repair_event_id = str(event["repair_event_id"])
    event["selected_blocks_pre_freeze"] = [
        {
            **deepcopy(unit),
            "repair_event_id": repair_event_id,
        }
        for unit in selected
    ]
    event["selected_units_snapshot"] = [
        {
            **deepcopy(unit),
            "frozen": True,
            "created_by_repair_event_id": repair_event_id,
        }
        for unit in selected
    ]
    event["outer_units_snapshot"] = {
        "left": {"unit_type": "walk", "start_seg_idx": 1, "end_seg_idx": 3, "segment_indices": [1, 2, 3], "segment_count": 3, "direction": "down"},
        "right": {"unit_type": "walk", "start_seg_idx": 16, "end_seg_idx": 18, "segment_indices": [16, 17, 18], "segment_count": 3, "direction": "up"},
    }

    result = audit_structural_neighbor_freeze(payload)
    candidate = next(
        row
        for row in result["candidates"]
        if row["selected_inner_boundary"] == 9 and row["delta"] == 2
    )
    assert candidate["gate_statuses"]["outer_continuity"] == "pass"
    assert candidate["outer_units"]["left"]["range"] == [4, 6]
    assert candidate["outer_units"]["right"]["range"] == [13, 15]
