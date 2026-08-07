from __future__ import annotations

from copy import deepcopy

import chan_recursive_engine.pipeline.same_level_recursive as same_level_recursive_module
from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import (
    _normalize_boundary_units_after_fallback,
    _validate_recursive_level,
    project_confirmed_walks_to_next_level,
)


def _fixture() -> dict:
    raw_segments = [
        (1, 39649, 39295, 39966, 39151, "DOWN"),
        (2, 39295, 40299, 40299, 39242, "UP"),
        (3, 40299, 39620, 40299, 39620, "DOWN"),
        (4, 39620, 40026, 40103, 39620, "UP"),
        (5, 40026, 38127, 40026, 38127, "DOWN"),
        (6, 38127, 38796, 39055, 38127, "UP"),
        (7, 38796, 38421, 38927, 38212, "DOWN"),
        (8, 38421, 39031, 39031, 38079, "UP"),
    ]
    segments = [
        {"idx": idx, "p1": p1, "p2": p2, "high": high, "low": low, "dir": direction}
        for idx, p1, p2, high, low, direction in raw_segments
    ]
    return {
        "base_level": "L2",
        "segments": segments,
        "final_units": [
            {
                "final_unit_id": 0,
                "unit_type": "walk",
                "start_seg_idx": 1,
                "end_seg_idx": 5,
                "segment_indices": [1, 2, 3, 4, 5],
                "segment_count": 5,
                "direction": "down",
                "source_layer": "stage1_original",
            },
            {
                "final_unit_id": 1,
                "unit_type": "walk",
                "start_seg_idx": 6,
                "end_seg_idx": 8,
                "segment_indices": [6, 7, 8],
                "segment_count": 3,
                "direction": "up",
                "source_layer": "terminal_extreme_rebalance",
            },
        ],
    }


def test_endpoint_failure_does_not_quarantine_confirmed_tail() -> None:
    payload = _fixture()
    before = deepcopy(payload)

    result = repair_final_same_level_walks(payload)

    units = result["final_units"]
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in units if row["unit_type"] == "walk"] == [
        (1, 5),
        (6, 8),
    ]
    assert not [row for row in units if row["unit_type"] == "boundary_pending"]
    assert any(row["repair_type"] == "endpoint_unresolved" for row in result["repairs"])
    assert not any(row["repair_type"] == "tail_prefix_repartition" for row in result["repairs"])
    assert [idx for row in units for idx in row["segment_indices"]] == list(range(1, 9))
    assert payload == before


def test_recursive_level_keeps_historical_prefix_and_projects_it(monkeypatch) -> None:
    payload = _fixture()

    def fake_classifier(*_args, **_kwargs):
        return deepcopy(payload)

    monkeypatch.setattr(same_level_recursive_module, "classify_l0_same_level_walks", fake_classifier)

    result = same_level_recursive_module._classify_recursive_level(
        payload["segments"],
        symbol="JAPAN225",
        level_name="L2",
    )

    final_units = result["payload"]["final_units"]
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in final_units] == [(1, 5), (6, 8)]
    assert all(row["unit_type"] == "walk" for row in final_units)
    assert not any(row["unit_type"] == "boundary_pending" for row in final_units)
    assert [(row["source_level_local_indices"]) for row in result["next_segments"]] == [[1, 2, 3, 4, 5], [6, 7, 8]]
    assert result["validation"]["projected_count_matches_final_walks"] is True
    assert any(row["repair_type"] == "endpoint_unresolved" for row in result["payload"]["fallback_repair"]["repairs"])
    assert not any(row["repair_type"] == "tail_prefix_repartition" for row in result["payload"]["fallback_repair"]["repairs"])


def test_middle_audit_failure_is_projection_blocked_not_pending() -> None:
    payload = _fixture()
    payload["final_units"] = [
        {
            "final_unit_id": 0,
            "unit_type": "walk",
            "start_seg_idx": 1,
            "end_seg_idx": 2,
            "segment_indices": [1, 2],
            "segment_count": 2,
            "direction": "up",
        },
        {
            "final_unit_id": 1,
            "unit_type": "walk",
            "start_seg_idx": 3,
            "end_seg_idx": 5,
            "segment_indices": [3, 4, 5],
            "segment_count": 3,
            "direction": "down",
        },
        {
            "final_unit_id": 2,
            "unit_type": "walk",
            "start_seg_idx": 6,
            "end_seg_idx": 8,
            "segment_indices": [6, 7, 8],
            "segment_count": 3,
            "direction": "up",
        },
    ]
    audit = {
        "unit_audits": [
            {
                "final_unit_id": 1,
                "status": "fail",
                "start_seg_idx": 3,
                "end_seg_idx": 5,
                "issue_types": ["unresolved_upgrade_a_center_gte_9"],
            }
        ]
    }

    normalized = _normalize_boundary_units_after_fallback(
        payload["final_units"],
        audit=audit,
        input_segments=payload["segments"],
    )
    assert normalized[1]["unit_type"] == "walk"
    assert normalized[1]["recursive_projection_blocked"] is True
    assert normalized[1]["recursive_projection_block_issue_types"] == ["unresolved_upgrade_a_center_gte_9"]
    assert not any(row["unit_type"] == "boundary_pending" for row in normalized)

    next_segments = project_confirmed_walks_to_next_level(
        level_payload={"final_units": normalized},
        input_segments=payload["segments"],
        input_level="L2",
        output_level="L3",
    )
    assert next_segments == []
    validation = _validate_recursive_level(
        level_payload={"final_units": normalized},
        input_segments=payload["segments"],
        next_segments=next_segments,
    )
    assert validation["projected_count_matches_final_walks"] is True
    assert validation["only_edge_nonprojectable_walks"] is False
    assert validation["recursive_projection_hard_gap_count"] == 1
    assert validation["recursive_projection_hard_gap_ids"] == [1]


def test_prefix_singleton_is_blocked_without_prefix_pending_loop() -> None:
    payload = _fixture()
    units = [
        {
            "final_unit_id": 0,
            "unit_type": "walk",
            "start_seg_idx": 1,
            "end_seg_idx": 1,
            "segment_indices": [1],
            "segment_count": 1,
            "direction": "down",
            "single_segment_turn": True,
        },
        {
            "final_unit_id": 1,
            "unit_type": "walk",
            "start_seg_idx": 2,
            "end_seg_idx": 3,
            "segment_indices": [2, 3],
            "segment_count": 2,
            "direction": "down",
        },
    ]

    normalized = _normalize_boundary_units_after_fallback(
        units,
        audit=None,
        input_segments=payload["segments"][:3],
    )

    assert normalized[0]["unit_type"] == "walk"
    assert normalized[0]["recursive_projection_blocked"] is True
    assert not any(row.get("unit_type") == "boundary_pending" for row in normalized)
    assert normalized[1]["unit_type"] == "walk"
    assert normalized[1].get("recursive_projection_blocked") is not True
    assert normalized[1]["start_seg_idx"] == 2
    assert normalized[1]["end_seg_idx"] == 3


def test_prefix_residual_is_excluded_but_suffix_remains_pending() -> None:
    payload = _fixture()
    units = [
        {
            "final_unit_id": 0,
            "unit_type": "boundary_pending",
            "start_seg_idx": 1,
            "end_seg_idx": 2,
            "segment_indices": [1, 2],
            "segment_count": 2,
            "direction": "up",
            "boundary_pending_side": "prefix",
            "boundary_pending_reason": "raw_prefix_residual",
            "source_layer": "classifier_prefix_residual",
        },
        {
            "final_unit_id": 1,
            "unit_type": "walk",
            "start_seg_idx": 3,
            "end_seg_idx": 5,
            "segment_indices": [3, 4, 5],
            "segment_count": 3,
            "direction": "down",
        },
        {
            "final_unit_id": 2,
            "unit_type": "boundary_pending",
            "start_seg_idx": 6,
            "end_seg_idx": 8,
            "segment_indices": [6, 7, 8],
            "segment_count": 3,
            "direction": "up",
            "boundary_pending_side": "suffix",
            "boundary_pending_reason": "live_suffix",
            "source_layer": "classifier_suffix_pending",
        },
    ]

    normalized = _normalize_boundary_units_after_fallback(
        units,
        audit=None,
        input_segments=payload["segments"],
    )
    assert normalized[0]["unit_type"] == "historical_prefix_residual"
    assert normalized[0]["historical_prefix_excluded"] is True
    assert "boundary_pending_side" not in normalized[0]
    assert normalized[1]["unit_type"] == "walk"
    assert normalized[2]["unit_type"] == "boundary_pending"

    projected = project_confirmed_walks_to_next_level(
        level_payload={"final_units": normalized},
        input_segments=payload["segments"],
        input_level="L2",
        output_level="L3",
    )
    validation = _validate_recursive_level(
        level_payload={"final_units": normalized},
        input_segments=payload["segments"],
        next_segments=projected,
    )
    assert validation["no_internal_residual"] is True
    assert validation["boundary_pending_count"] == 1
    assert validation["historical_prefix_excluded_count"] == 1
    assert validation["historical_prefix_excluded_ranges"] == [[1, 2]]

    audit = audit_final_same_level_walks(
        {
            "base_level": "L2",
            "segments": payload["segments"],
            "final_units": normalized,
        }
    )
    assert audit["pending_count"] == 1
    assert audit["excluded_count"] == 1
    assert audit["audited_walk_count"] == 1
    assert audit["unit_audits"][0]["status"] == "excluded"
    assert audit["unit_audits"][0]["issue_types"] == ["historical_prefix_outside_classification_domain"]
