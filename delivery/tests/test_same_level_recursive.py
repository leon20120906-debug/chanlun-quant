from __future__ import annotations

import copy
import hashlib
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
from chan_recursive_engine.pipeline.final_walk_audit import (
    audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = REPO_ROOT / "artifacts" / "l0_trend_visualization"


def _load_default_l0() -> list[dict]:
    payload = json.loads(
        (ARTIFACTS / "l0_four_center_dedup_containment_midpoint_trends_500.json").read_text(encoding="utf-8")
    )
    return [dict(row) for row in payload["segments"]]


def _load_l1_regression_fixture() -> tuple[dict, list[dict], list[dict]]:
    fixture_path = Path(__file__).with_name("fixtures") / "same_level_l1_minor_endpoint_regression.json"
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    level_payload = payload
    canonical = json.dumps(
        level_payload["segments"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    assert level_payload["provenance_status"] == "unverified_legacy_capture"
    assert level_payload["source_digest"] == "sha256:" + hashlib.sha256(canonical).hexdigest()
    assert level_payload["slice_range"] == {"start_idx": 1, "end_idx": len(level_payload["segments"])}
    level = {"level": "L1", "payload": level_payload}
    return (
        level,
        [dict(row) for row in level_payload["segments"]],
        [dict(row) for row in level_payload["pre_fallback_final_units"]],
    )


def test_l1_minor_endpoint_regression_stays_one_walk_and_projects_one_l2_atom() -> None:
    level, segments, pre_fallback_units = _load_l1_regression_fixture()
    before = audit_final_same_level_walks(
        {
            "base_level": "L1",
            "segments": segments,
            "final_units": pre_fallback_units,
        }
    )
    source_row = next(
        row
        for row in before["failed_units"]
        if int(row["start_seg_idx"]) == 1212 and int(row["end_seg_idx"]) == 1222
    )
    assert classify_final_walk_issue_severity(source_row, input_segment_count=len(segments)) == (
        "minor_endpoint_deviation"
    )

    level_result = same_level_recursive_module._classify_recursive_level(
        segments,
        symbol="INDEX_REGRESSION",
        level_name="L1",
    )
    final_units = level_result["payload"]["final_units"]
    target_walks = [
        row
        for row in final_units
        if int(row.get("start_seg_idx", -1)) == 1212
        and int(row.get("end_seg_idx", -1)) == 1222
    ]
    assert len(target_walks) == 1
    assert target_walks[0]["unit_type"] == "walk"
    assert int(target_walks[0]["segment_count"]) == 11
    assert not any(
        int(row.get("start_seg_idx", -1)) == 1212
        and int(row.get("end_seg_idx", -1)) in {1214, 1217}
        for row in final_units
    )

    final_audit = audit_final_same_level_walks(
        {
            "base_level": "L1",
            "segments": segments,
            "final_units": final_units,
        }
    )
    final_target_audit = next(
        row
        for row in final_audit["unit_audits"]
        if int(row.get("start_seg_idx", -1)) == 1212
        and int(row.get("end_seg_idx", -1)) == 1222
    )
    assert classify_final_walk_issue_severity(
        final_target_audit,
        input_segment_count=len(segments),
    ) == "minor_endpoint_deviation"

    projected = level_result["next_segments"]
    target_l2 = [
        row
        for row in projected
        if list(row.get("source_level_local_indices") or []) == list(range(1212, 1223))
    ]
    assert len(target_l2) == 1
    assert float(target_l2[0]["p1"]) == 27254.7
    assert float(target_l2[0]["p2"]) == 29947.7
    pending = next(
        row
        for row in final_units
        if int(row.get("start_seg_idx", -1)) == 1223
        and int(row.get("end_seg_idx", -1)) == 1226
    )
    assert pending["unit_type"] == "boundary_pending"
    assert not any(
        1223 in [int(value) for value in row.get("source_level_local_indices") or []]
        for row in projected
    )

    covered = [
        int(value)
        for row in final_units
        for value in row.get("segment_indices") or []
    ]
    assert covered == list(range(1, len(segments) + 1))
    walks = [row for row in final_units if row.get("unit_type") == "walk"]
    assert all(
        str(left.get("direction")) != str(right.get("direction"))
        for left, right in zip(walks, walks[1:])
    )
    assert level_result["validation"]["confirmed_plus_pending_exactly_covers_input"] is True
    assert level_result["validation"]["projected_count_matches_final_walks"] is True


def test_severe_endpoint_still_enters_repartition(monkeypatch: pytest.MonkeyPatch) -> None:
    _, segments, pre_fallback_units = _load_l1_regression_fixture()
    original_classifier = final_walk_repair_module.classify_final_walk_issue_severity

    def force_target_severe(row: dict, input_segment_count: int | None = None) -> str:
        if int(row.get("start_seg_idx", -1)) == 1212 and int(row.get("end_seg_idx", -1)) == 1222:
            return "severe"
        return original_classifier(row, input_segment_count=input_segment_count)

    monkeypatch.setattr(final_walk_repair_module, "classify_final_walk_issue_severity", force_target_severe)
    payload = {
        "base_level": "L1",
        "segments": [dict(row) for row in segments],
        "final_units": copy.deepcopy(pre_fallback_units),
    }
    repaired = repair_final_same_level_walks(payload)
    endpoint_repairs = [
        row
        for row in repaired["repairs"]
        if row.get("repair_type") == "endpoint_repartition"
        and [1212, 1214] in (row.get("replacement_ranges") or [])
    ]
    assert endpoint_repairs
    target_ranges = endpoint_repairs[0]["replacement_ranges"]
    assert target_ranges[:3] == [[1212, 1214], [1215, 1217], [1218, 1222]]


def test_same_level_rules_recurse_l0_to_l4_without_mutating_l0_boundaries() -> None:
    source = _load_default_l0()
    payload = classify_same_level_recursive(source, symbol="XAUUSD", max_level=4)

    assert payload["schema_version"] == "same_level_recursive_l0_to_l4_v2"
    assert [row["level"] for row in payload["levels"]] == ["L0", "L1", "L2", "L3"]
    # The physical prefix/suffix pending chain is now isolated before generic
    # repair.  Each direct predecessor remains a white-line atom (is_sure=False)
    # and the following level carries only the confirmed interior.
    assert [row["input_segment_count"] for row in payload["levels"]] == [500, 98, 17, 1]
    assert [row["output_segment_count"] for row in payload["levels"]] == [97, 16, 0, 0]
    # ``next_segments`` remains the diagnostic classification contract,
    # including the direct suffix pending predecessor; only
    # ``formal_next_segments`` feed the next recursive/publication level.
    assert [len(row["next_segments"]) for row in payload["levels"]] == [98, 17, 1, 0]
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
    assert root_indices == list(range(4, 494))
    singleton_atoms = [row for row in l1_atoms if row.get("source_is_ggdd_single_segment_turn")]
    assert len(singleton_atoms) == 2
    assert all(int(row["segment_count"]) == 1 for row in singleton_atoms)

    for level in payload["levels"][:3]:
        pending = [
            row for row in level["payload"]["final_units"]
            if row.get("unit_type") == "boundary_pending"
        ]
        assert pending
        assert all(
            int(row["start_seg_idx"]) == 1
            or int(row["end_seg_idx"]) == int(level["input_segment_count"])
            for row in pending
        )
        predecessor = next(
            (
                atom for atom in level["next_segments"]
                if atom.get("source_walk_right_boundary_pending")
            ),
            None,
        )
        assert predecessor is not None
        assert predecessor["is_sure"] is False
        assert predecessor["confirmation_status"] == "pending"
        assert predecessor["confirmation_state"] == "pending"
        assert predecessor["source_all_atoms_sure"] is True
        assert predecessor["source_followed_by_boundary_pending"] is True

    # Four L3 atoms are insufficient to confirm a legal L4 simple walk here;
    # the engine must stop, not fabricate a final L4 segment.
    l3_payload = payload["levels"][-1]["payload"]
    assert l3_payload["validation"]["final_boundary_pending_count"] == 1
    assert l3_payload["l1_confirmation"]["confirmed_l1_count"] == 0


def test_higher_levels_park_l0_named_rules_until_l0_l1_lands() -> None:
    source = _load_default_l0()
    payload = classify_same_level_recursive(source, symbol="XAUUSD", max_level=4)
    parked = {
        "split_walk_missing_directional_extrema",
        "absorb_short_higher_level_walk",
        "split_complex_center_walk",
        "merge_simple_alternating_triple",
    }
    for row in payload["levels"]:
        if str(row.get("level") or "") == "L0":
            continue
        types = {
            str(item.get("repair_type") or "")
            for item in (row["payload"].get("final_assembly_repairs") or [])
        }
        assert types.isdisjoint(parked)


def test_stable_l0_to_l4_facade_and_level_cap() -> None:
    source = _load_default_l0()[:40]
    report = classify_l0_to_l4(source, symbol="XAUUSD")
    assert report["requested_max_level"] == 4
    with pytest.raises(ValueError, match="does not materialize L5"):
        classify_same_level_recursive(source, max_level=5)


def test_fallback_boundary_normalization_blocks_non_suffix_failure_without_internal_pending() -> None:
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
    # A prefix failure that is not the physical suffix must remain a walk for
    # local coverage/provenance; only its recursive promotion is blocked.
    assert normalized[0]["unit_type"] == "walk"
    assert normalized[0]["recursive_projection_blocked"] is True
    assert normalized[0]["recursive_projection_block_reason"] == "non_suffix_audit_failure"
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
    event_id = "fixture-family-triplet-836-844"
    event_source = [copy.deepcopy(row) for row in family_units]
    event_replacements = [copy.deepcopy(row) for row in family_units]
    for row in event_replacements:
        row["repair_event_id"] = event_id

    result = repair_final_same_level_walks(
        {
            "base_level": "L0",
            "segments": segments,
            "final_units": [*family_units, singleton, suffix, pending_tail],
            "final_assembly_repairs": [
                {
                    "repair_type": "structural_neighbor_repartition",
                    "event_source_type": "structural_a_b_split",
                    "repair_event_id": event_id,
                    "event_range": [836, 844],
                    "source_ranges": [[836, 838], [839, 841], [842, 844]],
                    "replacement_ranges": [[836, 838], [839, 841], [842, 844]],
                    "selected_ranges": [[836, 838], [839, 841], [842, 844]],
                    "source_units_snapshot": event_source,
                    "selected_blocks_pre_freeze": event_replacements,
                    "frozen_created_here": True,
                    "legacy_violations": ["center_dd_gg_overlap"],
                }
            ],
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
    event_id = "fixture-family-triplet-836-844"
    event_source = [copy.deepcopy(row) for row in rows[:3]]
    event_replacements = [copy.deepcopy(row) for row in rows[:3]]
    for row in event_replacements:
        row["repair_event_id"] = event_id
    return {
        "base_level": "L0",
        "segments": segments,
        "final_units": rows,
        "final_assembly_repairs": [
            {
                "repair_type": "structural_neighbor_repartition",
                "event_source_type": "structural_a_b_split",
                "repair_event_id": event_id,
                "event_range": [836, 844],
                "source_ranges": [[836, 838], [839, 841], [842, 844]],
                "replacement_ranges": [[836, 838], [839, 841], [842, 844]],
                "selected_ranges": [[836, 838], [839, 841], [842, 844]],
                "source_units_snapshot": event_source,
                "selected_blocks_pre_freeze": event_replacements,
                "frozen_created_here": True,
                "legacy_violations": ["center_dd_gg_overlap"],
            }
        ],
    }


def test_family_triplet_rejects_composite_family_ids() -> None:
    result = repair_final_same_level_walks(_family_triplet_payload(family_ids=[159, 160, 161]))
    assert not any(row["repair_type"] == "family_triplet_coarsen" for row in result["repairs"])
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in result["final_units"]] == [
        (836, 838), (839, 841), (842, 844), (845, 845), (846, 848)
    ]


def test_family_triplet_requires_complete_real_repair_event() -> None:
    payload = _family_triplet_payload(closed_tail=True)
    payload["final_assembly_repairs"] = []
    result = repair_final_same_level_walks(payload)

    assert not any(
        row["repair_type"] == "family_triplet_coarsen"
        for row in result["repairs"]
    )


@pytest.mark.parametrize("source_level", ["L0", "L1", "L2", "L3", "L4"])
def test_family_triplet_coarsen_is_enabled_only_for_l0(source_level: str) -> None:
    payload = _family_triplet_payload(closed_tail=True)
    payload["base_level"] = source_level
    result = repair_final_same_level_walks(payload)
    family_repairs = [
        row for row in result["repairs"] if row["repair_type"] == "family_triplet_coarsen"
    ]
    if source_level == "L0":
        assert len(family_repairs) == 1
        assert family_repairs[0]["source_ranges"] == [[836, 838], [839, 841], [842, 844]]
        assert family_repairs[0]["replacement_range"] == [836, 844]
    else:
        assert family_repairs == []


def test_non_l0_family_triplet_does_not_coarsen_or_score_visual_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    # Family-triplet coarsening is an L0 rescue.  A higher-level payload must
    # retain its materialized family boundaries even when the visual endpoint
    # values are made artificially attractive; endpoint scoring is not an
    # authorization to recompose that family.
    assert not any(row["repair_type"] == "family_triplet_coarsen" for row in result["repairs"])
    assert calls == []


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
