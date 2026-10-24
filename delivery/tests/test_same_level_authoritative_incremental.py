from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import chan_recursive_engine.pipeline.same_level_recursive as same_level_recursive_module
from chan_recursive_engine.pipeline.same_level_recursive import (
    _classify_recursive_level,
    _classify_global_full_repair_entry,
    _classify_l0_global_tail_entry,
    _entry_has_nonlocal_l0_role_rephase,
    _validate_recursive_level,
    classify_same_level_authoritative,
    classify_same_level_recursive,
    validate_same_level_state,
)
from chan_recursive_engine.pipeline.same_level_delivery import (
    build_authoritative_l0_to_l4_outcome,
)
from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks
from mt5_sync_support.stitching import normalize_sidepath_root_l0_segments
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import (
    validate_l0_to_l4_sidepath_bundle,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "l0_four_center_dedup_containment_midpoint_trends_500.json"
TAIL_FIXTURE = REPO_ROOT / "artifacts" / "l0_trend_visualization" / "eurusd_l0_latest_500_segments.json"


def _rows(count: int) -> list[dict]:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [dict(row) for row in payload["segments"][:count]]


def _tail_rows(count: int) -> list[dict]:
    payload = json.loads(TAIL_FIXTURE.read_text(encoding="utf-8"))
    return [dict(row) for row in payload["segments"][:count]]


def _role_repair_entry(root_indices: list[int], repair: dict) -> dict:
    return {
        "payload": {
            "segments": [
                {
                    "idx": local_idx,
                    "source_root_l0_segment_indices": [root_idx],
                }
                for local_idx, root_idx in enumerate(root_indices, start=1)
            ],
            "fallback_repair": {"repairs": [repair]},
        }
    }


def test_role_repair_fingerprint_keeps_same_history_but_detects_new_cross_seam() -> None:
    old_repair = {
        "repair_type": "event_role_repartition",
        "event_source_type": "split_zdzg_overlap_upgrade",
        "event_range": [9, 11],
        "source_ranges": [[9, 9]],
        "replacement_ranges": [[10, 11]],
    }
    tail_repair = {
        **old_repair,
        "event_range": [1, 3],
        "source_ranges": [[1, 1]],
        "replacement_ranges": [[2, 3]],
    }
    old_entry = _role_repair_entry(list(range(1, 13)), old_repair)
    same_history_tail = _role_repair_entry(list(range(9, 21)), tail_repair)

    assert _entry_has_nonlocal_l0_role_rephase(
        old_entry,
        same_history_tail,
        seam_root_start=10,
    ) is False

    new_cross_seam_tail = _role_repair_entry(
        list(range(8, 20)),
        {**tail_repair, "event_range": [1, 4]},
    )
    assert _entry_has_nonlocal_l0_role_rephase(
        old_entry,
        new_cross_seam_tail,
        seam_root_start=10,
    ) is True


def _projection_entry_fixture(*, hard_structure: bool = False) -> tuple[list[dict], dict]:
    values = (
        [-20.0, 10.0, 0.0, 10.0, 0.0, 10.0, 0.0, 10.0, 0.0, 10.0, 0.0, 20.0]
        if hard_structure
        else [0.0, 2.0, 1.0, 3.0]
    )
    segments = [
        {
            "idx": idx,
            "p1": values[idx - 1],
            "p2": values[idx],
            "high": max(values[idx - 1], values[idx]),
            "low": min(values[idx - 1], values[idx]),
            "dir": "UP" if values[idx] >= values[idx - 1] else "DOWN",
        }
        for idx in range(1, len(values))
    ]
    unit = {
        "final_unit_id": 0,
        "unit_type": "walk",
        "start_seg_idx": 1,
        "end_seg_idx": len(segments),
        "segment_indices": list(range(1, len(segments) + 1)),
        "segment_count": len(segments),
        "direction": "up",
        "is_sure": not hard_structure,
    }
    if not hard_structure:
        unit.update(
            {
                "recursive_projection_blocked": True,
                "recursive_projection_block_reason": "ggdd_overlap_split_has_no_two_block_solution",
            }
        )
    return segments, {
        "base_level": "L0",
        "segments": [dict(row) for row in segments],
        "final_units": [unit],
    }


def _assert_projection_entry_snapshot(entry: dict, *, hard_structure: bool) -> None:
    payload = entry["payload"]
    units = payload["final_units"]
    assert len(units) == 1
    if hard_structure:
        assert units[0]["recursive_projection_blocked"] is True
        assert "center_segment_count_gte_9" in units[0]["recursive_projection_block_issue_types"]
        assert entry["next_segments"] == []
        assert entry["formal_next_segments"] == []
        assert entry["validation"]["skipped_nonprojectable_walk_count"] == 1
        return

    assert units[0]["recursive_projection_blocked"] is False
    assert units[0]["is_sure"] is True
    assert len(entry["next_segments"]) == 1
    assert entry["formal_next_segments"] == entry["next_segments"]
    expected_validation = _validate_recursive_level(
        level_payload=payload,
        input_segments=payload["segments"],
        next_segments=entry["formal_next_segments"],
    )
    assert entry["validation"] == expected_validation
    assert entry["validation"]["recursive_projection_hard_gap_count"] == 0
    assert entry["validation"]["projected_count_matches_final_walks"] is True
    assert entry["validation"]["confirmed_plus_pending_exactly_covers_input"] is True


@pytest.mark.parametrize("hard_structure", [False, True])
def test_three_production_entries_share_projection_snapshot_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    hard_structure: bool,
) -> None:
    """Cold, tail, and compact-full entries must share projector unit state."""
    segments, template = _projection_entry_fixture(hard_structure=hard_structure)

    def fake_classifier(current_segments, *, symbol, base_level):
        return {
            "base_level": base_level,
            "segments": [dict(row) for row in current_segments],
            "final_units": [dict(row) for row in template["final_units"]],
        }

    def fake_repair(level_payload):
        return {
            "schema_version": "test_fallback",
            "rules": {},
            "before_audit": {},
            "after_audit": {},
            "repairs": [],
            "audit": {"unit_audits": []},
            "final_units": [dict(row) for row in level_payload["final_units"]],
        }

    monkeypatch.setattr(
        same_level_recursive_module,
        "classify_l0_same_level_walks",
        fake_classifier,
    )
    monkeypatch.setattr(
        same_level_recursive_module,
        "repair_final_same_level_walks",
        fake_repair,
    )

    cold_input = [dict(row) for row in segments]
    cold_original = copy.deepcopy(cold_input)
    cold = _classify_recursive_level(
        cold_input,
        symbol="XAUUSD",
        level_name="L0",
    )
    assert cold_input == cold_original
    _assert_projection_entry_snapshot(cold, hard_structure=hard_structure)

    tail_payload = copy.deepcopy(template)
    tail_original = copy.deepcopy(tail_payload)
    tail = _classify_l0_global_tail_entry(
        [dict(row) for row in segments],
        symbol="XAUUSD",
        level_name="L0",
        guard_root_start=1,
        global_payload=tail_payload,
    )
    assert tail_payload == tail_original
    _assert_projection_entry_snapshot(tail, hard_structure=hard_structure)

    full_payload = copy.deepcopy(template)
    full_original = copy.deepcopy(full_payload)
    full = _classify_global_full_repair_entry(
        [dict(row) for row in segments],
        symbol="XAUUSD",
        level_name="L0",
        global_payload=full_payload,
    )
    assert full_payload == full_original
    _assert_projection_entry_snapshot(full, hard_structure=hard_structure)


def test_root_normalization_state_and_append_keep_one_based_identity() -> None:
    zero_based = [
        {**row, "idx": position}
        for position, row in enumerate(_rows(40))
    ]
    normalized = normalize_sidepath_root_l0_segments(zero_based)
    assert [row["idx"] for row in normalized[:3]] == [1, 2, 3]

    first = classify_same_level_authoritative(
        normalized,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
    )
    state = first["next_state"]
    assert state["root_index_base"] == 1
    assert min(
        root
        for level in state["levels"].values()
        for entry in level.get("segments", [])
        for root in entry.get("source_root_l0_segment_indices", [])
    ) >= 1

    appended = normalize_sidepath_root_l0_segments(
        zero_based + [{**_rows(41)[-1], "idx": 40}]
    )
    outcome = classify_same_level_authoritative(
        appended,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
        previous_state=state,
    )
    assert outcome["update_mode"] == "incremental"
    assert validate_same_level_state(
        outcome["next_state"],
        appended,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
    )["valid"]


def test_authoritative_append_with_historical_pending_uses_full_dependency_closure() -> None:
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
    # L1 is still an unresolved boundary-pending aggregate whose provenance
    # covers every persisted L0 atom.  A tail-only replay would be unsafe, so
    # the dependency closure is intentionally the complete root input.
    pending = first["next_state"]["levels"]["L1"]["boundary_pending"]
    assert pending and pending[0]["root_range"] == [1, 40]
    assert appended["diagnostics"]["dependency_closure"]["level_root_starts"]["L1"] == 1
    assert appended["diagnostics"]["recomputed_root_segment_count"] == 42
    assert appended["diagnostics"]["root_recompute_range"] == [1, 42]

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


def test_head_pending_incremental_bundle_matches_force_full() -> None:
    """A head pending frontier must not shift local/root identities on append."""
    initial = _rows(22)
    appended_rows = _rows(24)
    for position, row in enumerate(initial, start=1):
        row["idx"] = position
        row["is_sure"] = 3 <= position <= 20
    for position, row in enumerate(appended_rows, start=1):
        row["idx"] = position
        row["is_sure"] = 3 <= position <= 20

    first = build_authoritative_l0_to_l4_outcome(
        initial,
        symbol="EURUSD",
        base_level="1M",
    )
    incremental = build_authoritative_l0_to_l4_outcome(
        appended_rows,
        symbol="EURUSD",
        base_level="1M",
        previous_state=first["next_state"],
    )
    force_full = build_authoritative_l0_to_l4_outcome(
        appended_rows,
        symbol="EURUSD",
        base_level="1M",
        force_full=True,
    )

    assert incremental["update_mode"] == "incremental"
    for outcome in (incremental, force_full):
        validation = validate_l0_to_l4_sidepath_bundle(outcome["bundle"])
        assert validation["passed"] is True, validation["errors"]

    stable_bundle_keys = (
        "schema_version",
        "generated_at",
        "symbol",
        "base_level",
        "status",
        "levels",
        "watch_segments_by_level",
        "centers_by_level",
        "watch_centers_by_level",
        "mt5_segments_by_level",
        "mt5_centers_by_level",
        "mt5_combined_display",
        "mt5_generation",
        "provenance",
        "anomalies",
    )
    assert {
        key: incremental["bundle"][key]
        for key in stable_bundle_keys
    } == {
        key: force_full["bundle"][key]
        for key in stable_bundle_keys
    }


def test_authoritative_append_tail_stitches_when_frontier_is_local() -> None:
    initial = _tail_rows(100)
    first = classify_same_level_authoritative(
        initial,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
    )
    appended_rows = _tail_rows(102)
    appended = classify_same_level_authoritative(
        appended_rows,
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
        previous_state=first["next_state"],
    )

    assert appended["update_mode"] == "incremental"
    assert appended["requires_full_audit"] is False
    assert appended["diagnostics"]["root_recompute_range"] == [82, 102]
    assert appended["diagnostics"]["recomputed_root_segment_count"] == 21
    l0 = next(level for level in appended["diagnostics"]["levels"] if level["level"] == "L0")
    assert l0["mode"] == "tail_stitch"

    # The immutable prefix must remain byte-for-byte equivalent to a cold
    # recomputation; only the dependency-closed frontier is stitched.
    expected = classify_same_level_recursive(appended_rows, symbol="XAUUSD", max_level=4)
    keys = (
        "source_root_l0_segment_indices",
        "direction",
        "source_layer",
        "source_final_unit_label",
        "segment_count",
        "source_level_local_indices",
    )
    actual_segments = appended["report"]["levels"][0]["next_segments"]
    expected_segments = expected["levels"][0]["next_segments"]
    actual_prefix = [
        [segment.get(key) for key in keys]
        for segment in actual_segments
        if max(segment.get("source_root_l0_segment_indices") or [0]) < 82
    ]
    expected_prefix = [
        [segment.get(key) for key in keys]
        for segment in expected_segments
        if max(segment.get("source_root_l0_segment_indices") or [0]) < 82
    ]
    assert actual_prefix == expected_prefix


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
    assert outcome["next_state"]["dependency"] == {}


def test_l0_role_rephase_uses_level_full_repair_without_pipeline_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-local L0 role repair must not be stitched onto the old prefix."""
    original_tail = same_level_recursive_module._classify_l0_global_tail_entry

    def tail_with_role_rephase(*args, **kwargs):
        tail = original_tail(*args, **kwargs)
        if kwargs.get("level_name") == "L0":
            payload = dict(tail["payload"])
            fallback = dict(payload.get("fallback_repair") or {})
            # Model a newly emitted role repair whose complete event range
            # reaches the persisted guard prefix.  The production detector
            # compares this normalized evidence with the old entry; a bare
            # repair type is intentionally insufficient to prove non-locality.
            fallback["repairs"] = [
                *list(fallback.get("repairs") or []),
                {
                    "repair_type": "conservative_role_rephase",
                    "event_range": [1, 1],
                    "source_ranges": [[1, 1]],
                    "replacement_ranges": [[1, 1]],
                },
            ]
            payload["fallback_repair"] = fallback
            tail["payload"] = payload
        return tail

    monkeypatch.setattr(
        same_level_recursive_module,
        "_classify_l0_global_tail_entry",
        tail_with_role_rephase,
    )

    initial = classify_same_level_authoritative(
        _tail_rows(100),
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
    )
    incremental = classify_same_level_authoritative(
        _tail_rows(102),
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
        previous_state=initial["next_state"],
    )
    force_full = classify_same_level_authoritative(
        _tail_rows(102),
        symbol="XAUUSD",
        base_level="5M",
        algorithm_revision="rev-1",
        force_full=True,
    )

    assert incremental["update_mode"] == "incremental"
    assert incremental["requires_full_audit"] is False
    l0_metric = next(
        metric
        for metric in incremental["diagnostics"]["levels"]
        if metric["level"] == "L0"
    )
    assert l0_metric["mode"] == "level_full_repair_fallback"
    assert l0_metric["decision"] == "level_full_repair_fallback"
    assert l0_metric["reason"] == "nonlocal_role_rephase"
    assert l0_metric["effective_root_range"] == [1, 102]
    assert l0_metric["stable_prefix_input_count"] == 0
    assert l0_metric["stable_prefix_root_end"] == 0
    assert incremental["diagnostics"]["root_recompute_range"] == [1, 102]
    assert incremental["diagnostics"]["decision"] == "level_full_repair_fallback"
    assert incremental["diagnostics"]["reason"] == "nonlocal_role_rephase"
    assert incremental["next_state"]["dependency"]["stable_prefix_root_end"] == 0

    unit_keys = (
        "start_seg_idx",
        "end_seg_idx",
        "unit_type",
        "direction",
        "label",
        "source_layer",
        "segment_count",
    )
    segment_keys = (
        "source_root_l0_segment_indices",
        "direction",
        "source_layer",
        "source_final_unit_label",
        "segment_count",
        "source_level_local_indices",
    )
    actual_l0 = incremental["report"]["levels"][0]
    expected_l0 = force_full["report"]["levels"][0]
    assert [
        [unit.get(key) for key in unit_keys]
        for unit in actual_l0["payload"]["final_units"]
    ] == [
        [unit.get(key) for key in unit_keys]
        for unit in expected_l0["payload"]["final_units"]
    ]
    assert [
        [segment.get(key) for key in segment_keys]
        for segment in actual_l0["next_segments"]
    ] == [
        [segment.get(key) for key in segment_keys]
        for segment in expected_l0["next_segments"]
    ]


def test_higher_level_tail_uses_local_idx_not_root_provenance() -> None:
    """A higher-level tail starts at local 1 while its root provenance starts at 13."""
    level_rows: list[dict] = []
    for local_idx, source in enumerate(_rows(25), start=1):
        row = dict(source)
        row["idx"] = local_idx
        row["source_level_local_indices"] = [local_idx]
        row["source_root_l0_segment_indices"] = [local_idx + 12]
        level_rows.append(row)
    original_rows = copy.deepcopy(level_rows)
    global_payload = classify_l0_same_level_walks(
        level_rows,
        symbol="日本225指数",
        base_level="L2",
    )
    original_payload = copy.deepcopy(global_payload)

    # Root 18 maps to current-level local idx 6.  The complete containing unit
    # starts at local idx 4, so the tail contains local rows 4..25 (renumbered
    # 1..22); root provenance remains independent from those local indices.
    tail = _classify_l0_global_tail_entry(
        level_rows,
        symbol="日本225指数",
        level_name="L2",
        guard_root_start=18,
        global_payload=global_payload,
    )
    tail_input = tail["payload"]["segments"]
    assert [row["idx"] for row in tail_input] == list(range(1, 23))
    assert [row["source_root_l0_segment_indices"] for row in tail_input] == [
        [root] for root in range(16, 38)
    ]

    expected_input = [dict(row) for row in level_rows[3:]]
    for local_idx, row in enumerate(expected_input, start=1):
        row["idx"] = local_idx
        row["source_level_local_indices"] = [local_idx]
    expected_payload = classify_l0_same_level_walks(
        expected_input,
        symbol="日本225指数",
        base_level="L2",
    )
    full = _classify_global_full_repair_entry(
        expected_input,
        symbol="日本225指数",
        level_name="L2",
        global_payload=expected_payload,
    )

    unit_keys = ("start_seg_idx", "end_seg_idx", "unit_type", "direction", "segment_count")
    segment_keys = (
        "source_root_l0_segment_indices",
        "direction",
        "source_level_local_indices",
        "segment_count",
    )
    assert [
        [unit.get(key) for key in unit_keys]
        for unit in tail["payload"]["final_units"]
    ] == [
        [unit.get(key) for key in unit_keys]
        for unit in full["payload"]["final_units"]
    ]
    assert [
        [segment.get(key) for key in segment_keys]
        for segment in tail["next_segments"]
    ] == [
        [segment.get(key) for key in segment_keys]
        for segment in full["next_segments"]
    ]

    validation = tail["validation"]
    assert validation["confirmed_plus_pending_exactly_covers_input"] is True
    assert validation["no_same_direction_adjacent_walk"] is True
    assert validation["same_direction_adjacent_pairs"] == []
    assert validation["l1_projection_sequence_valid"] is True
    assert validation["projected_count_matches_final_walks"] is True
    assert validation["projected_direction_matches_source_walk"] is True
    assert validation["only_edge_nonprojectable_walks"] is True
    assert validation["no_internal_residual"] is True
    assert validation["no_even_confirmed_unit"] is True

    # The tail classifier must not mutate the caller's level input or global
    # classifier state while preserving root provenance on copied rows.
    assert level_rows == original_rows
    assert global_payload == original_payload
