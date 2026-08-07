from __future__ import annotations

import json
from pathlib import Path

from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks
import pytest
import chan_recursive_engine.pipeline.final_walk_repair as final_walk_repair_module
import chan_recursive_engine.pipeline.same_level_recursive as same_level_recursive_module

from chan_recursive_engine.pipeline.same_level_recursive import (
    _normalize_boundary_units_after_fallback,
    classify_l0_to_l4,
    classify_same_level_recursive,
)
from chan_recursive_engine.pipeline.final_walk_repair import (
    _rebuild_units,
    repair_final_same_level_walks,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = REPO_ROOT / "artifacts" / "l0_trend_visualization"


def _load_default_l0() -> list[dict]:
    payload = json.loads(
        (ARTIFACTS / "l0_four_center_dedup_containment_midpoint_trends_500.json").read_text(encoding="utf-8")
    )
    return [dict(row) for row in payload["segments"]]


def test_same_level_rules_recurse_l0_to_l4_without_mutating_l0_boundaries() -> None:
    source = _load_default_l0()
    payload = classify_same_level_recursive(source, symbol="XAUUSD", max_level=4)

    assert payload["schema_version"] == "same_level_recursive_l0_to_l4_v2"
    assert [row["level"] for row in payload["levels"]] == ["L0", "L1", "L2", "L3"]
    assert [row["input_segment_count"] for row in payload["levels"]] == [500, 99, 18, 4]
    assert [row["output_segment_count"] for row in payload["levels"]] == [99, 18, 4, 0]
    assert payload["highest_materialized_level"] == "L3"

    direct_l0 = classify_l0_same_level_walks(source, symbol="XAUUSD", base_level="L0")
    signature = lambda row: (
        int(row["start_seg_idx"]),
        int(row["end_seg_idx"]),
        str(row["direction"]),
        int(row["segment_count"]),
    )
    assert [signature(row) for row in payload["levels"][0]["payload"]["pre_fallback_final_units"]] == [
        signature(row) for row in direct_l0["final_units"]
    ]

    for row in payload["levels"]:
        validation = row["validation"]
        assert validation["no_internal_residual"] is True
        assert validation["boundary_pending_only_at_edges"] is True
        assert validation["no_internal_pending_gap"] is True
        assert validation["confirmed_plus_pending_exactly_covers_input"] is True
        assert validation["missing_input_segment_indices"] == []
        assert validation["duplicate_input_segment_indices"] == []
        assert validation["unknown_input_segment_indices"] == []
        assert validation["no_even_confirmed_unit"] is True
        assert validation["no_same_direction_adjacent_walk"] is True
        assert validation["l1_projection_sequence_valid"] is True
        assert validation["projected_count_matches_final_walks"] is True
        assert validation["projected_direction_matches_source_walk"] is True
        assert validation["only_edge_nonprojectable_walks"] is True
        assert all(
            str(atom["direction"]) == str(atom["source_walk_direction"])
            for atom in row["next_segments"]
        )

    l1_atoms = payload["levels"][0]["next_segments"]
    assert [row["idx"] for row in l1_atoms] == list(range(1, len(l1_atoms) + 1))
    root_indices = [
        index
        for atom in l1_atoms
        for index in atom["source_root_l0_segment_indices"]
    ]
    assert root_indices == list(range(1, 494))
    singleton_atoms = [row for row in l1_atoms if row.get("source_is_ggdd_single_segment_turn")]
    assert len(singleton_atoms) == 2
    assert all(int(row["segment_count"]) == 1 for row in singleton_atoms)

    # Four L3 atoms are insufficient to confirm a legal L4 simple walk here;
    # the engine must stop, not fabricate a final L4 segment.
    l3_payload = payload["levels"][-1]["payload"]
    assert l3_payload["validation"]["final_boundary_pending_count"] == 1
    assert l3_payload["l1_confirmation"]["confirmed_l1_count"] == 0


def test_stable_l0_to_l4_facade_and_level_cap() -> None:
    source = _load_default_l0()[:40]
    report = classify_l0_to_l4(source, symbol="XAUUSD")
    assert report["requested_max_level"] == 4
    with pytest.raises(ValueError, match="does not materialize L5"):
        classify_same_level_recursive(source, max_level=5)


def test_fallback_boundary_normalization_preserves_coverage_and_keeps_middle_singleton() -> None:
    segments = [{"idx": idx} for idx in range(1, 8)]
    units = [
        {
            "final_unit_id": 1,
            "unit_type": "walk",
            "start_seg_idx": 1,
            "end_seg_idx": 3,
            "segment_indices": [1, 2, 3],
            "source_root_l0_segment_indices": [1, 2, 3],
        },
        {
            "final_unit_id": 2,
            "unit_type": "walk",
            "start_seg_idx": 4,
            "end_seg_idx": 5,
            "segment_indices": [4, 5],
            "source_root_l0_segment_indices": [4, 5],
            "single_segment_turn": True,
        },
        {
            "final_unit_id": 3,
            "unit_type": "walk",
            "start_seg_idx": 6,
            "end_seg_idx": 7,
            "segment_indices": [6, 7],
            "source_root_l0_segment_indices": [6, 7],
            "single_segment_turn": True,
        },
    ]
    normalized = _normalize_boundary_units_after_fallback(
        units,
        audit={
            "unit_audits": [
                {
                    "final_unit_id": 1,
                    "status": "fail",
                    "start_seg_idx": 1,
                    "end_seg_idx": 3,
                }
            ]
        },
        input_segments=segments,
    )
    assert normalized[0]["unit_type"] == "boundary_pending"
    assert normalized[0]["segment_indices"] == [1, 2, 3]
    assert normalized[0]["source_root_l0_segment_indices"] == [1, 2, 3]
    assert normalized[1]["unit_type"] == "walk"
    assert normalized[2]["unit_type"] == "boundary_pending"
    assert normalized[2]["segment_indices"] == [6, 7]


def test_pre_fallback_structural_family_triplet_coarsens_without_crossing_singleton() -> None:
    values = [10.0, 9.0, 8.0, 7.0, 8.0, 9.0, 10.0, 9.0, 8.0, 7.0, 8.0, 7.0, 6.0, 5.0, 4.0]
    segments = [
        {
            "idx": idx,
            "p1": values[pos],
            "p2": values[pos + 1],
            "high": max(values[pos], values[pos + 1]),
            "low": min(values[pos], values[pos + 1]),
            "dir": "UP" if values[pos + 1] >= values[pos] else "DOWN",
        }
        for pos, idx in enumerate(range(836, 850))
    ]
    family_units = [
        {
            "final_unit_id": unit_id,
            "unit_type": "walk",
            "start_seg_idx": start,
            "end_seg_idx": end,
            "segment_indices": list(range(start, end + 1)),
            "segment_count": 3,
            "direction": direction,
            "source_layer": "fallback_structural_a_b_split",
            "source_final_unit_ids": [700],
            "fallback_structural_family_ids": [700],
            "fallback_structural_outer_range": [836, 848],
        }
        for unit_id, start, end, direction in (
            (0, 836, 838, "down"),
            (1, 839, 841, "up"),
            (2, 842, 844, "down"),
        )
    ]
    singleton = {
        "final_unit_id": 3,
        "unit_type": "walk",
        "start_seg_idx": 845,
        "end_seg_idx": 845,
        "segment_indices": [845],
        "segment_count": 1,
        "direction": "up",
        "source_layer": "fallback_endpoint_singleton_repartition",
        "endpoint_single_segment_turn": True,
        "fallback_structural_family_ids": [700],
        "fallback_structural_outer_range": [836, 848],
    }
    suffix = {
        "final_unit_id": 4,
        "unit_type": "walk",
        "start_seg_idx": 846,
        "end_seg_idx": 848,
        "segment_indices": [846, 847, 848],
        "segment_count": 3,
        "direction": "down",
        "source_layer": "fallback_endpoint_repartition",
        "fallback_structural_family_ids": [700],
        "fallback_structural_outer_range": [836, 848],
    }
    pending_tail = {
        "final_unit_id": 5,
        "unit_type": "boundary_pending",
        "start_seg_idx": 849,
        "end_seg_idx": 849,
        "segment_indices": [849],
        "segment_count": 1,
        "direction": "down",
    }

    result = repair_final_same_level_walks(
        {
            "base_level": "L0",
            "segments": segments,
            "final_units": [*family_units, singleton, suffix, pending_tail],
        }
    )
    units = result["final_units"]

    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in units] == [
        (836, 844),
        (845, 845),
        (846, 848),
        (849, 849),
    ]
    assert units[0]["direction"] == "down"
    assert units[0]["source_layer"] == "fallback_family_triplet_coarsen"
    assert units[0]["fallback_structural_family_ids"] == [700]
    assert units[0]["fallback_structural_outer_range"] == [836, 848]
    assert units[1]["segment_indices"] == [845]
    assert units[1]["source_layer"] == "fallback_endpoint_singleton_repartition"
    assert units[1]["fallback_structural_family_ids"] == [700]
    assert units[1]["fallback_structural_outer_range"] == [836, 848]
    assert units[2]["segment_indices"] == [846, 847, 848]
    assert any(row["repair_type"] == "family_triplet_coarsen" for row in result["repairs"])


def _family_triplet_payload(
    *,
    family_ids: list[int] | None = None,
    outer_range: list[int] | None = None,
    corrupt_domain: bool = False,
    tail_outer: bool = False,
    closed_tail: bool = False,
) -> dict:
    values = [10.0, 9.0, 8.0, 7.0, 8.0, 9.0, 10.0, 9.0, 8.0, 7.0, 8.0, 7.0, 6.0, 5.0]
    segments = [
        {
            "idx": idx,
            "p1": values[pos],
            "p2": values[pos + 1],
            "high": max(values[pos], values[pos + 1]),
            "low": min(values[pos], values[pos + 1]),
            "dir": "UP" if values[pos + 1] >= values[pos] else "DOWN",
        }
        for pos, idx in enumerate(range(836, 849))
    ]
    ids = [700] if family_ids is None else list(family_ids)
    family_outer = [836, 849] if tail_outer else ([836, 848] if outer_range is None else list(outer_range))
    rows = []
    for unit_id, start, end, direction in (
        (0, 836, 838, "down"),
        (1, 839, 841, "up"),
        (2, 842, 844, "down"),
    ):
        indices = list(range(start, end + 1))
        if corrupt_domain and unit_id == 1:
            indices = [839, 840, 840]
        rows.append(
            {
                "final_unit_id": unit_id,
                "unit_type": "walk",
                "start_seg_idx": start,
                "end_seg_idx": end,
                "segment_indices": indices,
                "segment_count": 3,
                "direction": direction,
                "source_layer": "fallback_structural_a_b_split",
                "fallback_structural_family_ids": ids,
                "fallback_structural_outer_range": family_outer,
            }
        )
    rows.extend(
        [
            {
                "final_unit_id": 3,
                "unit_type": "walk",
                "start_seg_idx": 845,
                "end_seg_idx": 845,
                "segment_indices": [845],
                "segment_count": 1,
                "direction": "up",
                "source_layer": "fallback_endpoint_singleton_repartition",
                "endpoint_single_segment_turn": True,
                "fallback_structural_family_ids": ids,
                "fallback_structural_outer_range": family_outer,
            },
            {
                "final_unit_id": 4,
                "unit_type": "walk",
                "start_seg_idx": 846,
                "end_seg_idx": 848,
                "segment_indices": [846, 847, 848],
                "segment_count": 3,
                "direction": "down",
                "source_layer": "fallback_endpoint_repartition",
                "fallback_structural_family_ids": ids,
                "fallback_structural_outer_range": family_outer,
            },
        ]
    )
    if tail_outer or closed_tail:
        # ``closed_tail`` keeps the family outer end at 848 but adds a later
        # edge segment, satisfying the coarsener's input-tail guard.
        segments.append(
            {
                "idx": 849,
                "p1": 5.0,
                "p2": 4.0,
                "high": 5.0,
                "low": 4.0,
                "dir": "DOWN",
            }
        )
        rows.append(
            {
                "final_unit_id": 5,
                "unit_type": "boundary_pending",
                "start_seg_idx": 849,
                "end_seg_idx": 849,
                "segment_indices": [849],
                "segment_count": 1,
                "direction": "down",
            }
        )
    return {"base_level": "L0", "segments": segments, "final_units": rows}


def test_family_triplet_rejects_composite_family_ids() -> None:
    result = repair_final_same_level_walks(_family_triplet_payload(family_ids=[159, 160, 161]))
    assert not any(row["repair_type"] == "family_triplet_coarsen" for row in result["repairs"])
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in result["final_units"]] == [
        (836, 838), (839, 841), (842, 844), (845, 845), (846, 848)
    ]


@pytest.mark.parametrize("source_level", ["L0", "L1", "L2", "L3", "L4"])
def test_family_triplet_coarsen_is_enabled_only_for_l0_through_l3(source_level: str) -> None:
    payload = _family_triplet_payload(closed_tail=True)
    payload["base_level"] = source_level
    result = repair_final_same_level_walks(payload)
    family_repairs = [
        row for row in result["repairs"] if row["repair_type"] == "family_triplet_coarsen"
    ]
    if source_level in {"L0", "L1", "L2", "L3"}:
        assert len(family_repairs) == 1
        assert family_repairs[0]["source_ranges"] == [[836, 838], [839, 841], [842, 844]]
        assert family_repairs[0]["replacement_range"] == [836, 844]
    else:
        assert family_repairs == []


def test_non_l0_family_triplet_uses_visual_endpoint_score(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _family_triplet_payload(closed_tail=True)
    payload["base_level"] = "L1"
    for row in payload["segments"]:
        low, high = min(float(row["p1"]), float(row["p2"])), max(float(row["p1"]), float(row["p2"]))
        row["low"] = low - 2.0
        row["high"] = high + 2.0
    calls: list[dict] = []
    original = final_walk_repair_module._apply_visual_endpoint_score

    def spy(candidate: dict, segment_by_idx: dict) -> None:
        original(candidate, segment_by_idx)
        calls.append(dict(candidate))

    monkeypatch.setattr(final_walk_repair_module, "_apply_visual_endpoint_score", spy)
    result = repair_final_same_level_walks(payload)
    assert any(row["repair_type"] == "family_triplet_coarsen" for row in result["repairs"])
    assert calls
    assert calls[0]["endpoint_extreme_basis"] == "visual_p1_p2_endpoints"
    assert calls[0]["strict_endpoint_extreme_score"] == 2


def test_recursive_max_level_four_invokes_repairs_only_for_l0_through_l3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _load_default_l0()
    calls: list[str] = []
    original = same_level_recursive_module.repair_final_same_level_walks

    def spy(payload: dict) -> dict:
        calls.append(str(payload.get("base_level")))
        return original(payload)

    monkeypatch.setattr(same_level_recursive_module, "repair_final_same_level_walks", spy)
    report = same_level_recursive_module.classify_same_level_recursive(source, symbol="XAUUSD", max_level=4)
    assert [row["level"] for row in report["levels"]] == ["L0", "L1", "L2", "L3"]
    assert calls == ["L0", "L1", "L2", "L3"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"outer_range": None},
        {"corrupt_domain": True},
        {"tail_outer": True},
    ],
)
def test_family_triplet_rejects_incomplete_outer_or_domain(kwargs: dict) -> None:
    payload = _family_triplet_payload(**kwargs)
    if kwargs == {"outer_range": None}:
        payload["final_units"][1].pop("fallback_structural_outer_range")
    result = repair_final_same_level_walks(payload)
    assert not any(row["repair_type"] == "family_triplet_coarsen" for row in result["repairs"])


def test_structural_family_provenance_is_not_composed_on_rebuild() -> None:
    segments = _family_triplet_payload()["segments"]
    segment_by_idx = {int(row["idx"]): row for row in segments}
    parent = {
        "final_unit_id": 163,
        "start_seg_idx": 836,
        "end_seg_idx": 848,
        "segment_indices": list(range(836, 849)),
        "source_final_unit_ids": [163],
    }
    created = _rebuild_units(
        [
            {
                "start_seg_idx": 836,
                "end_seg_idx": 838,
                "segment_indices": [836, 837, 838],
                "segment_count": 3,
                "direction": "down",
            }
        ],
        source_units=[parent],
        segment_by_idx=segment_by_idx,
        source_layer="fallback_structural_a_b_split",
    )
    assert created[0]["fallback_structural_family_ids"] == [163]
    assert created[0]["fallback_structural_outer_range"] == [836, 848]
    propagated = _rebuild_units(
        [
            {
                "start_seg_idx": 836,
                "end_seg_idx": 838,
                "segment_indices": [836, 837, 838],
                "segment_count": 3,
                "direction": "down",
            }
        ],
        source_units=created,
        segment_by_idx=segment_by_idx,
        source_layer="fallback_endpoint_repartition",
    )
    assert propagated[0]["fallback_structural_family_ids"] == [163]
    assert propagated[0]["fallback_structural_outer_range"] == [836, 848]
    source_units = [
        {
            "final_unit_id": 163,
            "start_seg_idx": 836,
            "end_seg_idx": 844,
            "segment_indices": list(range(836, 845)),
            "source_final_unit_ids": [163],
        },
        {
            "final_unit_id": 164,
            "start_seg_idx": 846,
            "end_seg_idx": 848,
            "segment_indices": [846, 847, 848],
            "source_final_unit_ids": [164],
            "fallback_structural_family_ids": [164],
            "fallback_structural_outer_range": [846, 848],
        },
    ]
    rebuilt = _rebuild_units(
        [
            {
                "start_seg_idx": 836,
                "end_seg_idx": 844,
                "segment_indices": list(range(836, 845)),
                "segment_count": 9,
                "direction": "down",
            }
        ],
        source_units=source_units,
        segment_by_idx=segment_by_idx,
        source_layer="fallback_structural_neighbor_repartition",
    )
    assert "fallback_structural_family_ids" not in rebuilt[0]
    assert "fallback_structural_outer_range" not in rebuilt[0]
