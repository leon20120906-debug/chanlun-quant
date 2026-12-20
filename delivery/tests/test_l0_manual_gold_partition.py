"""Small real-data regressions for the first manual L0 gold partition."""

from __future__ import annotations

import json
import re
from functools import lru_cache
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import scripts.audit.analyze_l0_manual_gold_current_code as current_code_runner
from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import (
    classify_same_level_authoritative,
    project_confirmed_walks_to_next_level,
)
from chan_recursive_engine.pipeline.formal_walk_confirmation import (
    assess_formal_walk_confirmation,
)
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    classify_l0_same_level_walks,
    _walk_structure_violations,
)
from scripts.audit.analyze_l0_manual_gold_partition import (
    _algorithm_rows,
    _compare_scope,
    _ordered_boundary_matches,
    _source_rows as analyze_source_rows,
)
from scripts.audit.analyze_l0_manual_gold_current_code import (
    CurrentCodeSanityError,
    _analysis_payload_from_authoritative,
    _normalize_repair_events,
    run_current_code,
)


ROOT = Path(__file__).resolve().parents[2]
MANUAL_PATH = ROOT / "rengong" / "xauusd_l0_manual_partition (18).json"
HTML_PATH = ROOT / "output" / "l0_l1_review_current_rules" / "xauusd2400_L0_to_L1_partition_20260829.html"
FULL_HTML_PATH = ROOT / "output" / "l0_l1_review_current_rules" / "xauusd2400_L0_to_L1_partition_20260829_after_connector.html"
RAW_L0_PATH = Path(os.environ.get("MT5_FILES_DIR") or Path(__file__).resolve().parents[2] / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"
TARGET_RANGES = [
    (3972, 3974),
    (3975, 3977),
    (3978, 3980),
    (3981, 3983),
    (3984, 3988),
    (3989, 3993),
    (3994, 3996),
    (3997, 3999),
    (4000, 4016),
]


def _load_review_payload(path: Path = HTML_PATH) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    match = re.search(
        r'<script id="payload" type="application/json">(.*?)</script>',
        text,
        re.DOTALL,
    )
    assert match is not None, f"review payload not found in {path}"
    payload = json.loads(match.group(1))
    assert isinstance(payload, dict)
    return payload


@lru_cache(maxsize=1)
def _load_raw_l0() -> tuple[dict[str, Any], ...]:
    assert RAW_L0_PATH.exists(), f"raw L0 source not found: {RAW_L0_PATH}"
    payload = json.loads(RAW_L0_PATH.read_text(encoding="utf-8-sig"))
    rows = payload.get("segments") if isinstance(payload, Mapping) else None
    assert isinstance(rows, list) and rows
    # Keep the production convention: prefix position N is global/local idx N.
    return tuple(dict(row, idx=position) for position, row in enumerate(rows, start=1))


@lru_cache(maxsize=None)
def _real_prefix_repair(end: int) -> dict[str, Any]:
    raw_prefix = [dict(row) for row in _load_raw_l0()[: int(end)]]
    classified = classify_l0_same_level_walks(raw_prefix, base_level="L0")
    return repair_final_same_level_walks(classified)


def _source_rows(start: int, end: int) -> list[dict[str, Any]]:
    payload = _load_review_payload()
    rows: list[dict[str, Any]] = []
    for raw in payload["l0"]:
        idx = int(raw["global_idx"])
        if start <= idx <= end:
            row = dict(raw)
            row["idx"] = idx
            row["name"] = f"seg{idx}"
            row["dir"] = "UP" if str(row.get("direction") or "").lower() == "up" else "DOWN"
            rows.append(row)
    assert [int(row["idx"]) for row in rows] == list(range(start, end + 1))
    return rows


def _review_units(start: int, end: int) -> list[dict[str, Any]]:
    payload = _load_review_payload()
    units: list[dict[str, Any]] = []
    for raw in payload["units"]:
        raw_start, raw_end = int(raw["global_start"]), int(raw["global_end"])
        if raw_start < start or raw_end > end:
            continue
        unit = dict(raw)
        unit["start_seg_idx"] = raw_start
        unit["end_seg_idx"] = raw_end
        unit["segment_indices"] = [int(value) for value in raw["global_indices"]]
        unit["segment_count"] = raw_end - raw_start + 1
        unit["unit_type"] = "walk"
        units.append(unit)
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"])))
    return units


def _manual_gold_ranges(start: int, end: int) -> list[tuple[int, int]]:
    payload = json.loads(MANUAL_PATH.read_text(encoding="utf-8-sig"))
    return [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in payload["segments"]
        if start <= int(row["start_seg_idx"])
        and int(row["end_seg_idx"]) <= end
        and int(row["segment_count"]) >= 3
        and int(row["segment_count"]) % 2 == 1
    ]


def _ranges(units: list[Mapping[str, Any]]) -> list[tuple[int, int]]:
    return [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in units
        if str(row.get("unit_type") or "") == "walk"
    ]


def _connector_ranges(units: list[Mapping[str, Any]]) -> list[tuple[int, int]]:
    return [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in units
        if str(row.get("source_layer") or "")
        == "fallback_connector_dominant_strict_turn_repartition"
    ]


def _assert_l0_repair_invariants(
    units: list[Mapping[str, Any]],
    rows: list[Mapping[str, Any]],
) -> None:
    source_indices = [int(row["idx"]) for row in rows]
    covered: list[int] = []
    for unit in units:
        if str(unit.get("unit_type") or "") != "walk":
            continue
        indices = [int(value) for value in unit.get("segment_indices") or []]
        assert indices == list(range(indices[0], indices[-1] + 1))
        assert len(indices) >= 3 and len(indices) % 2 == 1
        covered.extend(indices)
    assert covered == source_indices
    # Reuse the public audit's effective center membership.  Re-scanning raw
    # prices here would put a connector back into DD/GG and disagree with the
    # production role parser.
    audited = audit_final_same_level_walks(
        {"base_level": "L0", "segments": rows, "final_units": units}
    )
    hard_issues = {
        "center_segment_count_gte_9",
        "center_dd_gg_overlap",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "illegal_segment_count",
    }
    for row in audited.get("failed_units") or []:
        assert not hard_issues.intersection(row.get("issue_types") or [])


def test_real_prefix_confirmation_keeps_genuine_structural_boundaries() -> None:
    # These are causal prefixes of the raw L0 stream, not slices of a
    # full-history HTML result.  The removed connector-dominant producer must
    # not reappear merely because a longer prefix is available.
    for end in (4021, 4026, 4040, 4043, 4046):
        result = _real_prefix_repair(end)
        units = result["final_units"]
        assert not _connector_ranges(units)
        assert (3972, 3974) in _ranges(units)
        assert (3975, 3977) in _ranges(units)
        assert (3978, 3980) in _ranges(units)
        assert all(
            int(row.get("end_seg_idx", -1)) <= end
            for row in units
        )


def test_complete_snapshot_is_not_a_connector_producer() -> None:
    # The historical HTML remains useful as an annotation fixture, but the
    # current public repair path is the only production evidence used here.
    result = _real_prefix_repair(4040)
    assert isinstance(result.get("final_units"), list)
    assert not _connector_ranges(result["final_units"])


def test_real_3849_3882_gold_control_does_not_regress() -> None:
    payload = _load_review_payload()
    rows = _source_rows(3849, 3882)
    source_units: list[dict[str, Any]] = []
    for raw in payload["units"]:
        start, end = int(raw["global_start"]), int(raw["global_end"])
        if 3849 <= start and end <= 3882:
            unit = dict(raw)
            unit["start_seg_idx"] = start
            unit["end_seg_idx"] = end
            unit["segment_indices"] = [int(value) for value in raw["global_indices"]]
            unit["segment_count"] = end - start + 1
            unit["unit_type"] = "walk"
            source_units.append(unit)

    before = _ranges(source_units)
    assert before == _manual_gold_ranges(3849, 3882)
    repaired = repair_final_same_level_walks(
        {
            "base_level": "L0",
            "segments": rows,
            "final_units": source_units,
        }
    )
    _assert_l0_repair_invariants(repaired["final_units"], rows)
    assert _ranges(repaired["final_units"]) == before


def test_connector_rule_does_not_touch_5369_5429_control_window() -> None:
    rows = _source_rows(5369, 5429)
    before = _review_units(5369, 5429)
    repaired = repair_final_same_level_walks(
        {"base_level": "L0", "segments": rows, "final_units": before}
    )
    _assert_l0_repair_invariants(repaired["final_units"], rows)
    assert not any("connector_dominant" in str(row) for row in repaired["repairs"])
    assert not any(
        str(unit.get("source_layer") or "")
        == "fallback_connector_dominant_strict_turn_repartition"
        for unit in repaired["final_units"]
    )


def test_connector_rule_does_not_touch_5662_5678_control_window_with_context() -> None:
    # Keep the target away from the artificial window edge so this control is
    # not vacuously skipped by the physical-boundary guard.
    rows = _source_rows(5650, 5698)
    before = _review_units(5650, 5698)
    repaired = repair_final_same_level_walks(
        {"base_level": "L0", "segments": rows, "final_units": before}
    )
    _assert_l0_repair_invariants(repaired["final_units"], rows)
    assert not any("connector_dominant" in str(row) for row in repaired["repairs"])
    assert not any(
        str(unit.get("source_layer") or "")
        == "fallback_connector_dominant_strict_turn_repartition"
        for unit in repaired["final_units"]
    )


def test_public_repair_does_not_restore_connector_dominant_scoring() -> None:
    rows = _source_rows(5369, 5429)
    before = _review_units(5369, 5429)
    repaired = repair_final_same_level_walks(
        {"base_level": "L0", "segments": rows, "final_units": before}
    )
    assert repaired["final_units"]
    assert not any("connector_dominant" in str(row) for row in repaired["repairs"])
    assert "connector_dominant" not in str(repaired["rules"])
    assert not _connector_ranges(repaired["final_units"])


def test_manual_gold_analysis_keeps_cross_domain_algorithm_boundary() -> None:
    payload = {
        "units": [
            {"unit_type": "walk", "global_start": 1, "global_end": 5},
            {"unit_type": "walk", "global_start": 6, "global_end": 8},
        ]
    }
    rows = _algorithm_rows(payload, domain_start=3, domain_end=8)
    assert [(row["start"], row["end"]) for row in rows] == [(1, 5), (6, 8)]


def test_manual_gold_boundary_matching_is_one_to_one_and_exact_first() -> None:
    assert _ordered_boundary_matches((10, 11), (10,)) == ((0, 0, 0),)
    # The exact 10 match wins even though an alternative monotonic choice
    # could produce two approximate matches.
    assert _ordered_boundary_matches((10, 11), (9, 10)) == ((0, 1, 0),)


def test_manual_gold_multi_cut_includes_algorithm_end_at_manual_start() -> None:
    comparison = _compare_scope(
        [
            {
                "start": 10,
                "end": 12,
                "length": 3,
                "hard_structure_compatible": True,
            }
        ],
        [
            {"start": 1, "end": 9},
            {"start": 10, "end": 10},
            {"start": 11, "end": 12},
        ],
        scope_name="test",
        scope_start=10,
        scope_end=12,
    )
    assert comparison["multi_cut_count"] == 1
    assert comparison["records"][0]["internal_algorithm_end_count"] == 1
    assert comparison["records"][0]["error_family"] == "pure_oversplit"


def _error_family_record(
    *,
    manual_range: tuple[int, int],
    algorithm_ranges: Sequence[tuple[int, int]],
    algorithm_fields: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    start, end = manual_range
    fields = list(algorithm_fields or [{} for _ in algorithm_ranges])
    assert len(fields) == len(algorithm_ranges)
    algorithm = [
        {
            "start": int(unit_start),
            "end": int(unit_end),
            "length": int(unit_end) - int(unit_start) + 1,
            **dict(extra),
        }
        for (unit_start, unit_end), extra in zip(algorithm_ranges, fields)
    ]
    comparison = _compare_scope(
        [
            {
                "start": int(start),
                "end": int(end),
                "length": int(end) - int(start) + 1,
                "hard_structure_compatible": True,
            }
        ],
        algorithm,
        scope_name="test",
        scope_start=int(start),
        scope_end=int(end),
    )
    return comparison["records"][0]


def test_manual_gold_error_family_does_not_call_crossed_start_pure_oversplit() -> None:
    # The left edge of a manual [3, 7] walk is the end-boundary 2.  A unit
    # [1, 4] crosses that edge, so an exact end plus an internal cut is not a
    # pure over-split.
    record = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 4), (5, 7)),
    )
    assert record["multi_cut"] is True
    assert record["matched_boundary_distance"] == 0
    assert record["error_family"] == "exact_end_start_misaligned"
    assert record["error_family"] != "pure_oversplit"


def test_manual_gold_error_family_requires_exact_start_end_for_pure_oversplit() -> None:
    record = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 2), (3, 3), (4, 7)),
    )
    assert record["exact_start_boundary"] is True
    assert record["exact_end_boundary"] is True
    assert record["multi_cut"] is True
    assert record["error_family"] == "pure_oversplit"


def test_manual_gold_error_family_has_nonwalk_gap_family_for_exact_boundaries() -> None:
    record = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 2), (4, 7)),
    )
    # The gap at seg3 is not a walk.  Exact external boundaries with no walk
    # range/internal cut must remain a separately named diagnostic family.
    assert record["exact_start_boundary"] is True
    assert record["exact_end_boundary"] is True
    assert record["multi_cut"] is False
    assert record["error_family"] == "exact_boundaries_nonwalk_gap"


def test_manual_gold_error_family_uses_two_segment_boundary_shift() -> None:
    record = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 2), (3, 5)),
    )
    assert record["matched_boundary_distance"] == 2
    assert record["error_family"] == "boundary_shift"


def test_manual_gold_error_family_marks_far_missing_end_boundary() -> None:
    record = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 2), (3, 4)),
    )
    assert record["matched_boundary_distance"] is None
    assert record["error_family"] == "far_missing"


def test_manual_gold_error_family_exposes_left_and_right_provenance() -> None:
    record = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 2), (3, 7)),
        algorithm_fields=(
            {
                "source_layer": "left_rule",
                "fallback_repair_rule": "left_repair",
                "partition_profile": "left_profile",
            },
            {
                "source_layer": "right_rule",
                "source_final_unit_ids": [22],
                "root_range": [3, 7],
            },
        ),
    )
    left = record["boundary_provenance"]["left"]["units"][0]
    right = record["boundary_provenance"]["right"]["units"][0]
    assert left["source_layer"] == "left_rule"
    assert left["fallback_repair_rule"] == "left_repair"
    assert left["partition_profile"] == "left_profile"
    assert right["source_layer"] == "right_rule"
    assert right["source_final_unit_ids"] == [22]
    assert right["root_range"] == [3, 7]
    assert "repair_rule" not in left
    assert record["matched_right_boundary_provenance"]["boundary_end"] == 7


def test_manual_gold_boundary_shift_and_crossing_provenance_are_local() -> None:
    shifted = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 2), (3, 9)),
        algorithm_fields=(
            {"source_layer": "left"},
            {"source_layer": "right_plus_2", "repair_rule": "snap_plus_2"},
        ),
    )
    assert shifted["error_family"] == "boundary_shift"
    assert shifted["nearest_right_boundary_provenance"]["boundary_end"] == 9
    assert shifted["matched_right_boundary_provenance"]["boundary_end"] == 9
    assert shifted["matched_right_boundary_provenance"]["units"][0]["repair_rule"] == "snap_plus_2"

    crossed = _error_family_record(
        manual_range=(3, 7),
        algorithm_ranges=((1, 4), (5, 7)),
        algorithm_fields=(
            {"source_layer": "crossing", "root_range": [1, 4]},
            {"source_layer": "right"},
        ),
    )
    assert crossed["algorithm_unit_crosses_manual_start"] is True
    assert crossed["crossing_start_unit_provenance"][0]["source_layer"] == "crossing"
    assert crossed["crossing_start_unit_provenance"][0]["root_range"] == [1, 4]


def test_manual_gold_error_family_uses_local_nearest_when_ordered_match_is_taken() -> None:
    comparison = _compare_scope(
        [
            {
                "start": 3,
                "end": 7,
                "length": 5,
                "hard_structure_compatible": True,
            },
            {
                "start": 8,
                "end": 10,
                "length": 3,
                "hard_structure_compatible": True,
            },
        ],
        [
            {"start": 1, "end": 8, "length": 8, "source_layer": "taken"},
        ],
        scope_name="test",
        scope_start=3,
        scope_end=10,
    )
    second = comparison["records"][1]
    assert second["matched_boundary_distance"] is None
    assert second["nearest_nonexclusive_algorithm_end"] == 8
    assert second["nearest_nonexclusive_algorithm_end_distance"] == 2
    assert second["error_family"] == "start_boundary_missing"
    assert second["error_family"] != "far_missing"


def _counterfactual_record(
    *,
    event: Mapping[str, Any] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    algorithm_ranges: Sequence[tuple[int, int]] = ((1, 2), (3, 9)),
) -> dict[str, Any]:
    comparison = _compare_scope(
        [
            {
                "start": 3,
                "end": 7,
                "length": 5,
                "candidate_continuous": True,
                "candidate_odd": True,
                "candidate_length": 5,
                "legal_simple_candidate": True,
                "legal_simple_candidate_available": True,
                "hard_structure_compatible": True,
            }
        ],
        [
            {
                "start": int(start),
                "end": int(end),
                "length": int(end) - int(start) + 1,
                "source_layer": "test",
            }
            for start, end in algorithm_ranges
        ],
        scope_name="test",
        scope_start=3,
        scope_end=7,
        repair_events=list(events or ([event] if event is not None else [])),
    )
    return comparison["records"][0]


def test_manual_gold_counterfactual_unique_event_is_associated() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "endpoint_repartition",
            "rule": "test_rule",
            "source_range": [3, 9],
            "replacement_ranges": [[3, 9]],
        }
    )
    trace = record["counterfactual_trace"]
    assert trace["event_match_count"] == 1
    assert trace["ambiguous"] is False
    assert trace["matched_events"][0]["event_type"] == "endpoint_repartition"


def test_manual_gold_counterfactual_multiple_events_are_ambiguous() -> None:
    record = _counterfactual_record(
        events=(
            {"event_type": "first", "source_range": [3, 9]},
            {"event_type": "second", "source_range": [3, 8]},
        )
    )
    trace = record["counterfactual_trace"]
    assert trace["event_match_count"] == 2
    assert trace["ambiguous"] is True
    assert trace["counterfactual_reason"] == "insufficient_event_evidence"


def test_manual_gold_counterfactual_candidate_outside_original_window() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "window_reject",
            "candidate_range": [3, 7],
            "window_range": [1, 2],
            "replacement_ranges": [[3, 9]],
        }
    )
    assert record["counterfactual_trace"]["counterfactual_reason"] == (
        "candidate_outside_original_window"
    )


def test_manual_gold_counterfactual_hard_filter_rejection_is_explicit() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "candidate_rejected",
            "candidate_range": [3, 7],
            "candidate_rejected_by_hard_filter": True,
        }
    )
    assert record["counterfactual_trace"]["counterfactual_reason"] == (
        "candidate_rejected_by_hard_filter"
    )


def test_manual_gold_counterfactual_score_loss_requires_score_evidence() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "candidate_rejected",
            "candidate_range": [3, 7],
            "candidate_valid": True,
            "candidate_selected": False,
        }
    )
    trace = record["counterfactual_trace"]
    assert trace["status"] == "insufficient"
    assert trace["counterfactual_reason"] == "insufficient_event_evidence"
    assert trace["score_evidence"]["status"] == "unavailable"
    assert trace["counterfactual_reason"] != "candidate_valid_but_score_lost"


def test_manual_gold_counterfactual_score_loss_uses_explicit_scores_only() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "candidate_rejected",
            "candidate_range": [3, 7],
            "candidate_valid": True,
            "candidate_selected": False,
            "candidate_score": [1, 2],
            "selected_candidate_score": [1, 3],
            "lost_on_score": True,
        }
    )
    trace = record["counterfactual_trace"]
    assert trace["counterfactual_reason"] == "candidate_valid_but_score_lost"
    assert trace["score_evidence"]["status"] == "available"


def test_manual_gold_counterfactual_selected_then_overwritten() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "repartition",
            "replacement_ranges": [[3, 7]],
            "candidate_selected_range": [3, 7],
        }
    )
    assert record["counterfactual_trace"]["counterfactual_reason"] == (
        "candidate_selected_then_overwritten"
    )


def test_manual_gold_counterfactual_source_stage_frozen_is_explicit() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "frozen_boundary",
            "source_range": [3, 9],
            "source_stage_frozen": True,
        }
    )
    assert record["counterfactual_trace"]["counterfactual_reason"] == (
        "source_stage_frozen_before_solver"
    )


def test_manual_gold_counterfactual_replacement_containing_end_is_not_overwrite_proof() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "repartition",
            "replacement_ranges": [[3, 9]],
        }
    )
    trace = record["counterfactual_trace"]
    assert trace["counterfactual_reason"] == "insufficient_event_evidence"
    assert trace["counterfactual_reason"] != "candidate_selected_then_overwritten"


def test_manual_gold_counterfactual_intersecting_candidate_range_is_not_hard_filter_proof() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "candidate_rejected",
            "candidate_range": [3, 5],
            "candidate_rejected_by_hard_filter": True,
        }
    )
    trace = record["counterfactual_trace"]
    assert trace["counterfactual_reason"] == "insufficient_event_evidence"
    assert trace["counterfactual_reason"] != "candidate_rejected_by_hard_filter"


def test_manual_gold_counterfactual_scores_without_direction_are_insufficient() -> None:
    record = _counterfactual_record(
        event={
            "event_type": "candidate_rejected",
            "candidate_range": [3, 7],
            "candidate_valid": True,
            "candidate_selected": False,
            "candidate_score": [1, 2],
            "selected_candidate_score": [1, 3],
        }
    )
    trace = record["counterfactual_trace"]
    assert trace["counterfactual_reason"] == "insufficient_event_evidence"
    assert trace["counterfactual_reason"] != "candidate_valid_but_score_lost"
    assert trace["score_evidence"]["status"] == "unavailable"


def test_manual_gold_counterfactual_trace_does_not_change_scope_metrics() -> None:
    common = dict(
        manual_rows=[
            {
                "start": 3,
                "end": 7,
                "length": 5,
                "hard_structure_compatible": True,
            }
        ],
        algorithm_rows=[
            {"start": 1, "end": 2, "length": 2},
            {"start": 3, "end": 9, "length": 7},
        ],
        scope_name="test",
        scope_start=3,
        scope_end=7,
        repair_events=[{"source_range": [3, 9], "replacement_ranges": [[3, 7]]}],
    )
    enabled = _compare_scope(**common)
    disabled = _compare_scope(**common, include_counterfactual_trace=False)
    metric_keys = (
        "algorithm_walk_count",
        "exact_boundary_count",
        "plus_minus_1_boundary_count",
        "plus_minus_2_boundary_count",
        "other_boundary_count",
        "algorithm_extra_boundary_count",
        "algorithm_boundary_count",
    )
    assert {key: enabled[key] for key in metric_keys} == {
        key: disabled[key] for key in metric_keys
    }
    assert enabled["records"][0]["counterfactual_trace"]["status"] == "available"
    assert disabled["records"][0]["counterfactual_trace"]["status"] == "disabled"


def test_authoritative_payload_normalizes_repair_event_fields_without_fabricating() -> None:
    report = {
        "schema_version": "test",
        "levels": [
            {
                "level": "L0",
                "payload": {
                    "segments": [{"idx": 1}, {"idx": 2}, {"idx": 3}],
                    "final_units": [
                        {
                            "unit_type": "walk",
                            "start_seg_idx": 1,
                            "end_seg_idx": 3,
                            "segment_indices": [1, 2, 3],
                        }
                    ],
                    "final_assembly_repairs": [
                        {
                            "repair_type": "endpoint_repartition",
                            "rule": "test_rule",
                            "source_range": [1, 3],
                            "replacement_ranges": [[1, 3]],
                            "partition_profile": "test_profile",
                            "candidate_score": [2, 1],
                            "pass_order": 4,
                        }
                    ],
                    "stage1": {
                        "third_bsp_refinement_events": [
                            {
                                "event_type": "third_bsp",
                                "rule": "bsp_rule",
                                "source_stage1_start_seg_idx": 1,
                            }
                        ]
                    },
                },
            }
        ],
    }
    payload, _ = _analysis_payload_from_authoritative(
        report,
        expected_input_count=3,
    )
    assert len(payload["final_assembly_repairs"]) == 1
    repair = payload["final_assembly_repairs"][0]
    assert repair["event_type"] == "endpoint_repartition"
    assert repair["rule"] == "test_rule"
    assert repair["candidate_score"] == [2, 1]
    assert repair["pass_order"] == 4
    assert "window_range" not in repair
    assert len(payload["repair_events"]) == 2


def test_algorithm_rows_keep_the_walk_ending_at_scope_predecessor() -> None:
    payload = {
        "units": [
            {"unit_type": "walk", "global_start": 1, "global_end": 2},
            {"unit_type": "walk", "global_start": 3, "global_end": 5},
        ]
    }
    rows = _algorithm_rows(payload, domain_start=3, domain_end=5)
    assert [(row["start"], row["end"]) for row in rows] == [(1, 2), (3, 5)]
    assert "source_layer" not in rows[0]


def test_source_rows_prefers_dir_then_direction_then_price_derivation() -> None:
    payload = {
        "l0": [
            {"global_idx": 1, "p1": 1.0, "p2": 2.0, "dir": "down", "direction": "up"},
            {"global_idx": 2, "p1": 2.0, "p2": 1.0, "dir": "invalid", "direction": "up"},
            {"global_idx": 3, "p1": 1.0, "p2": 2.0},
        ]
    }
    rows = analyze_source_rows(payload, domain_start=1, domain_end=3)
    assert [row["dir"] for row in rows] == ["DOWN", "UP", "UP"]


def test_authoritative_payload_rejects_non_contiguous_unit_indices() -> None:
    report = {
        "levels": [
            {
                "level": "L0",
                "payload": {
                    "segments": [{"idx": 1}, {"idx": 2}, {"idx": 3}],
                    "final_units": [
                        {
                            "unit_type": "walk",
                            "start_seg_idx": 1,
                            "end_seg_idx": 3,
                            "segment_indices": [1, 3],
                        }
                    ],
                },
            }
        ]
    }
    try:
        _analysis_payload_from_authoritative(report, expected_input_count=3)
    except CurrentCodeSanityError as exc:
        assert "continuous/equal to [start,end]" in str(exc)
    else:
        raise AssertionError("invalid final-unit indices were accepted")


def test_current_code_runner_classifies_only_as_of_prefix_and_honors_disabled_baseline(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    input_path = tmp_path / "raw_l0.json"
    manual_path = tmp_path / "manual.json"
    input_path.write_text(
        json.dumps(
            {
                "segments": [
                    {"p1": 1.0, "p2": 2.0},
                    {"p1": 2.0, "p2": 1.0},
                    {"p1": 1.0, "p2": 3.0},
                    {"p1": 3.0, "p2": 2.0},
                    {"p1": 2.0, "p2": 4.0},
                ]
            }
        ),
        encoding="utf-8",
    )
    manual_path.write_text(json.dumps({"segments": []}), encoding="utf-8")
    seen: dict[str, Any] = {}

    def fake_authoritative(rows: Sequence[Mapping[str, Any]], **kwargs: Any) -> dict[str, Any]:
        seen["count"] = len(rows)
        return {
            "report": {
                "schema_version": "fake",
                "levels": [
                    {
                        "level": "L0",
                        "payload": {
                            "segments": [dict(row) for row in rows],
                            "final_units": [
                                {
                                    "unit_type": "walk",
                                    "start_seg_idx": 1,
                                    "end_seg_idx": 3,
                                    "segment_indices": [1, 2, 3],
                                    "global_indices": [1, 2, 3],
                                }
                            ],
                        },
                    }
                ],
            }
        }

    monkeypatch.setattr(
        current_code_runner,
        "_load_json",
        current_code_runner._load_json,
    )
    import chan_recursive_engine.pipeline.same_level_recursive as recursive_module

    monkeypatch.setattr(
        recursive_module,
        "classify_same_level_authoritative",
        fake_authoritative,
    )
    report = run_current_code(
        input_path=input_path,
        manual_path=manual_path,
        domain_start=1,
        domain_end=3,
        train_end=3,
        holdout_start=4,
        expected_domain_walk_count=-1,
    )
    assert seen["count"] == 3
    assert report["runner"]["source_input_row_count"] == 5
    assert report["runner"]["classified_input_row_count"] == 3
    assert report["runner"]["as_of_root_idx"] == 3
    assert report["runner"]["sanity_checks"]["baseline_domain_walk_count"] is None
    assert report["runner"]["sanity_checks"]["baseline_mode"] == "disabled_explicitly"
    assert report["runner"]["low_confidence_mode"].startswith("analyzer_default")


def test_public_repair_rejects_unproven_split_event() -> None:
    rows = _source_rows(5369, 5429)
    before = _review_units(5369, 5429)
    target = [row for row in before if (row["start_seg_idx"], row["end_seg_idx"]) == (5372, 5384)]
    assert len(target) == 1
    start, end = target[0]["start_seg_idx"], target[0]["end_seg_idx"]
    # A range-only diagnostic is not a producer event.  Without the complete
    # snapshots and frozen-created proof it must not claim ownership or alter
    # the current final units.
    fake_event = {
        "repair_event_id": "unproven-event",
        "event_source_type": "structural_a_b_split",
        "event_range": [start, end],
        "source_ranges": [[start, end]],
        "replacement_ranges": [[start, end]],
    }
    repaired = repair_final_same_level_walks(
        {
            "base_level": "L0",
            "segments": rows,
            "final_units": before,
            "final_assembly_repairs": [fake_event],
        }
    )
    assert not any(row.get("event_patch_applied") for row in repaired["repairs"])
    assert not any(row.get("created_by_repair_event_id") == "unproven-event" for row in repaired["final_units"])


def test_formal_confirmation_ignores_unit_lifecycle_flag_like_projector() -> None:
    rows = [
        {"idx": 1, "p1": 10.0, "p2": 11.0, "high": 11.0, "low": 10.0, "is_sure": True},
        {"idx": 2, "p1": 11.0, "p2": 10.5, "high": 11.0, "low": 10.5, "is_sure": True},
        {"idx": 3, "p1": 10.5, "p2": 12.0, "high": 12.0, "low": 10.5, "is_sure": True},
    ]
    walk = {
        "final_unit_id": 1,
        "unit_type": "walk",
        "direction": "up",
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "segment_indices": [1, 2, 3],
        "is_sure": False,
    }
    confirmed = assess_formal_walk_confirmation(walk, rows)
    projected = project_confirmed_walks_to_next_level(
        level_payload={"base_level": "L1", "final_units": [walk]},
        input_segments=rows,
        input_level="L1",
        output_level="L2",
    )
    assert confirmed["confirmed"] is True
    assert len(projected) == 1
    assert projected[0]["is_sure"] is True


def test_formal_confirmation_rejects_missing_source_index_while_projector_keeps_pending_row() -> None:
    rows = [
        {"idx": 1, "p1": 10.0, "p2": 11.0, "high": 11.0, "low": 10.0, "is_sure": True},
        {"idx": 3, "p1": 11.0, "p2": 12.0, "high": 12.0, "low": 11.0, "is_sure": True},
    ]
    walk = {
        "final_unit_id": 2,
        "unit_type": "walk",
        "direction": "up",
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "segment_indices": [1, 2, 3],
    }
    confirmed = assess_formal_walk_confirmation(walk, rows)
    projected = project_confirmed_walks_to_next_level(
        level_payload={"base_level": "L1", "final_units": [walk]},
        input_segments=rows,
        input_level="L1",
        output_level="L2",
    )
    assert confirmed["confirmed"] is False
    assert confirmed["source_atom_missing_indices"] == [2]
    assert len(projected) == 1
    assert projected[0]["is_sure"] is False
    assert projected[0]["confirmation_status"] == "pending"


def _authoritative_l0_signature(outcome: Mapping[str, Any]) -> tuple[Any, ...]:
    level = next(level for level in outcome["report"]["levels"] if level["level"] == "L0")
    payload = level["payload"]
    units = tuple(
        (
            int(row.get("start_seg_idx", -1)),
            int(row.get("end_seg_idx", -1)),
            str(row.get("unit_type") or ""),
            str(row.get("direction") or ""),
            str(row.get("source_layer") or ""),
            int(row.get("segment_count") or 0),
            tuple(int(value) for value in row.get("segment_indices") or []),
            row.get("is_sure"),
            str(row.get("confirmation_state") or ""),
        )
        for row in payload.get("final_units") or []
    )
    next_segments = tuple(
        (
            tuple(int(value) for value in row.get("source_root_l0_segment_indices") or []),
            str(row.get("direction") or ""),
            str(row.get("source_layer") or ""),
            int(row.get("segment_count") or 0),
            row.get("is_sure"),
            str(row.get("confirmation_state") or ""),
        )
        for row in level.get("next_segments") or []
    )
    formal_next_segments = tuple(
        (
            tuple(int(value) for value in row.get("source_root_l0_segment_indices") or []),
            str(row.get("direction") or ""),
            row.get("is_sure"),
            str(row.get("confirmation_state") or ""),
        )
        for row in level.get("formal_next_segments") or []
    )
    return units, next_segments, formal_next_segments


def test_authoritative_incremental_prefix_matches_same_length_full_signature() -> None:
    raw = _load_raw_l0()
    revision = "manual-gold-confirmation-test"
    initial = classify_same_level_authoritative(
        list(raw[:4026]),
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision=revision,
    )
    incremental = classify_same_level_authoritative(
        list(raw[:4040]),
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision=revision,
        previous_state=initial["next_state"],
    )
    full = classify_same_level_authoritative(
        list(raw[:4040]),
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision=revision,
        force_full=True,
    )
    assert _authoritative_l0_signature(incremental) == _authoritative_l0_signature(full)
