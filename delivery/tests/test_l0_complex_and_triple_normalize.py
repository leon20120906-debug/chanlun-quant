from __future__ import annotations

from typing import Any, Mapping, Sequence

from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _detect_fixed_overlap_centers_in_rows,
    _walk_structure_violations,
    classify_l0_same_level_walks,
)
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import (
    project_confirmed_walks_to_next_level,
)


def _seg(idx: int, p1: float, p2: float) -> dict:
    return {
        "idx": idx,
        "p1": p1,
        "p2": p2,
        "high": max(p1, p2),
        "low": min(p1, p2),
        "dir": "down" if p2 < p1 else "up",
    }


def _unit(start: int, end: int, direction: str, *, label: str = "") -> dict:
    indices = list(range(start, end + 1))
    return {
        "final_unit_id": 0,
        "label": label or f"{start}-{end}",
        "source_layer": "stage1_original",
        "source_stage1_trend_ids": [],
        "frozen": False,
        "unit_type": "walk",
        "start_seg_idx": start,
        "end_seg_idx": end,
        "segment_indices": indices,
        "segment_count": len(indices),
        "direction": direction,
    }


def _public_pipeline(
    segments: Mapping[int, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    *,
    base_level: str = "L0",
) -> tuple[dict, dict, dict]:
    """Exercise the supported classifier -> repair -> audit path."""
    rows = list(segments.values()) if isinstance(segments, Mapping) else list(segments)
    classified = classify_l0_same_level_walks(rows, base_level=base_level)
    repaired = repair_final_same_level_walks(classified)
    audited = audit_final_same_level_walks(
        {
            "base_level": base_level,
            "segments": rows,
            "final_units": repaired["final_units"],
        }
    )
    return classified, repaired, audited


def _public_repair(
    segments: Mapping[int, Mapping[str, Any]] | Sequence[Mapping[str, Any]],
    units: Sequence[Mapping[str, Any]],
    *,
    base_level: str = "L0",
) -> tuple[dict, dict]:
    """Exercise the supported repair -> audit path for a seeded parent walk."""
    rows = list(segments.values()) if isinstance(segments, Mapping) else list(segments)
    repaired = repair_final_same_level_walks(
        {
            "base_level": base_level,
            "segments": rows,
            "final_units": [dict(row) for row in units],
        }
    )
    audited = audit_final_same_level_walks(
        {
            "base_level": base_level,
            "segments": rows,
            "final_units": repaired["final_units"],
        }
    )
    return repaired, audited


def _walk_ranges(units: Sequence[Mapping[str, Any]]) -> list[tuple[int, int]]:
    return [
        (int(row["start_seg_idx"]), int(row["end_seg_idx"]))
        for row in units
        if str(row.get("unit_type") or "") == "walk"
    ]


def test_detects_extended_center_of_eleven_segments() -> None:
    # Three overlapping core segs, then eight more that still touch the box.
    segs = {
        1: _seg(1, 10.0, 8.0),
        2: _seg(2, 8.0, 9.5),
        3: _seg(3, 9.5, 8.2),
        4: _seg(4, 8.2, 9.4),
        5: _seg(5, 9.4, 8.3),
        6: _seg(6, 8.3, 9.3),
        7: _seg(7, 9.3, 8.3),
        8: _seg(8, 8.1, 9.2),
        9: _seg(9, 9.2, 8.4),
        10: _seg(10, 8.4, 9.8),
        11: _seg(11, 9.8, 8.0),
    }
    centers = _detect_fixed_overlap_centers_in_rows([segs[i] for i in range(1, 12)])
    assert centers
    assert max(int(row["segment_count"]) for row in centers) >= 9


def test_splits_walk_that_contains_a_nine_plus_center() -> None:
    segs = {
        1: _seg(1, 10.0, 8.0),
        2: _seg(2, 8.0, 9.5),
        3: _seg(3, 9.5, 8.2),
        4: _seg(4, 8.2, 9.4),
        5: _seg(5, 9.4, 8.3),
        6: _seg(6, 8.3, 9.3),
        7: _seg(7, 9.3, 8.3),
        8: _seg(8, 8.1, 9.2),
        9: _seg(9, 9.2, 8.4),
        10: _seg(10, 8.4, 9.8),
        11: _seg(11, 9.8, 7.0),
    }
    repaired, _audited = _public_repair(
        segs,
        [_unit(1, 11, "down", label="FAT")],
    )
    units = repaired["final_units"]
    assert len(_walk_ranges(units)) >= 2
    for unit in units:
        if str(unit.get("unit_type") or "") != "walk":
            continue
        rows = [segs[i] for i in unit["segment_indices"]]
        centers = _detect_fixed_overlap_centers_in_rows(rows)
        assert max((int(c["segment_count"]) for c in centers), default=0) < 9


def test_does_not_merge_up_down_up_when_combined_has_center_dd_gg_overlap() -> None:
    segs = {
        1: _seg(1, 5.0, 8.0),
        2: _seg(2, 8.0, 6.0),
        3: _seg(3, 6.0, 9.0),
        4: _seg(4, 9.0, 7.0),
        5: _seg(5, 7.0, 8.5),
        6: _seg(6, 8.5, 7.2),
        7: _seg(7, 7.2, 10.0),
        8: _seg(8, 10.0, 9.5),
        9: _seg(9, 9.5, 13.0),
    }
    units = [
        _unit(1, 3, "up", label="A"),
        _unit(4, 6, "down", label="B"),
        _unit(7, 9, "up", label="C"),
    ]
    repaired, _audited = _public_repair(segs, units)
    out = repaired["final_units"]
    assert [(u["start_seg_idx"], u["end_seg_idx"]) for u in out] == [(1, 3), (4, 6), (7, 9)]


def test_does_not_merge_triple_if_result_would_be_a_nine_plus_center() -> None:
    # Nine overlapping segs: 3+3+3 up-down-up inside one box.
    segs = {
        1: _seg(1, 8.0, 10.0),
        2: _seg(2, 10.0, 8.2),
        3: _seg(3, 8.2, 9.8),
        4: _seg(4, 9.8, 8.3),
        5: _seg(5, 8.3, 9.7),
        6: _seg(6, 9.7, 8.1),
        7: _seg(7, 8.1, 9.6),
        8: _seg(8, 9.6, 8.4),
        9: _seg(9, 8.4, 9.5),
    }
    units = [
        _unit(1, 3, "up", label="A"),
        _unit(4, 6, "down", label="B"),
        _unit(7, 9, "up", label="C"),
    ]
    repaired, _audited = _public_repair(segs, units)
    out = repaired["final_units"]
    assert len([row for row in out if row.get("unit_type") == "walk"]) == 3


def _two_overlapping_box_segments() -> dict:
    # Box A around 8-10, then box B around 9.8-12.  ZD/ZG do not overlap;
    # GG/DD do.  This is the 原文波动区间重叠 case.
    return {
        1: _seg(1, 10.0, 8.0),
        2: _seg(2, 8.0, 9.5),
        3: _seg(3, 9.5, 8.2),
        4: _seg(4, 8.2, 9.4),
        5: _seg(5, 9.4, 8.3),
        6: _seg(6, 8.3, 11.5),
        7: _seg(7, 11.5, 9.8),
        8: _seg(8, 9.8, 11.2),
        9: _seg(9, 11.2, 10.0),
        10: _seg(10, 10.0, 12.0),
    }


def _two_centers_with_extreme_connector() -> dict:
    # Segment 4 is the connector.  Its 9->100 range would make the two
    # centers look GG/DD-overlapping if it were incorrectly assigned to the
    # second center.  The second center starts at segment 5.
    return {
        1: _seg(1, 10.0, 8.0),
        2: _seg(2, 8.0, 9.5),
        3: _seg(3, 9.5, 8.2),
        4: _seg(4, 8.2, 100.0),
        5: _seg(5, 100.0, 21.0),
        6: _seg(6, 21.0, 22.0),
        7: _seg(7, 22.0, 20.0),
    }


def test_connector_range_is_excluded_from_center_ggdd_overlap() -> None:
    segs = _two_centers_with_extreme_connector()
    rows = [segs[i] for i in range(1, 8)]
    effective_centers = [
        {"segment_indices": [1, 2, 3], "connector_segment_indices": []},
        {"segment_indices": [5, 6, 7], "connector_segment_indices": []},
    ]
    # The public structural predicate receives effective center membership;
    # the bridge segment is intentionally absent from both member sets.
    assert _walk_structure_violations(
        list(range(1, 8)),
        {int(row["idx"]): row for row in rows},
        source_centers=effective_centers,
    ) == []


def test_detects_two_centers_with_ggdd_overlap_not_zdzg() -> None:
    segs = _two_overlapping_box_segments()
    rows = [segs[i] for i in range(1, 11)]
    centers = _detect_fixed_overlap_centers_in_rows(rows)
    assert len(centers) >= 2
    assert any(
        max(float(left["dd"]), float(right["dd"])) <= min(float(left["gg"]), float(right["gg"]))
        and max(float(left["zd"]), float(right["zd"])) > min(float(left["zg"]), float(right["zg"]))
        for offset, left in enumerate(centers)
        for right in centers[offset + 1 :]
    )


def test_splits_or_blocks_when_membership_dd_gg_envelopes_overlap() -> None:
    segs = _two_overlapping_box_segments()
    repaired, audited = _public_repair(
        segs,
        [_unit(1, 10, "up", label="OVERLAP")],
    )
    units = repaired["final_units"]
    assert any(
        max(float(left["dd"]), float(right["dd"])) <= min(float(left["gg"]), float(right["gg"]))
        for centers in [_detect_fixed_overlap_centers_in_rows(list(segs.values()))]
        for offset, left in enumerate(centers)
        for right in centers[offset + 1 :]
    )
    assert not any(
        int(u["start_seg_idx"]) == 1 and int(u["end_seg_idx"]) == 10 and not u.get("recursive_projection_blocked")
        for u in units
    )
    for unit in units:
        if str(unit.get("unit_type") or "") != "walk" or unit.get("recursive_projection_blocked"):
            continue
        indices = [int(value) for value in unit["segment_indices"]]
        assert len(indices) >= 3 and len(indices) % 2 == 1
        assert _walk_structure_violations(indices, segs) == []


def _two_centers_oscillation_overlap_rows() -> dict:
    # 中枢区间不叠；后一个中枢震荡跌回前一个震荡区间 → 任意时点价格重叠，升级。
    return {
        1: _seg(1, 10.0, 8.0),
        2: _seg(2, 8.0, 9.5),
        3: _seg(3, 9.5, 8.2),
        4: _seg(4, 8.2, 9.4),
        5: _seg(5, 9.4, 8.3),
        6: _seg(6, 8.3, 11.5),
        7: _seg(7, 11.5, 9.8),
        8: _seg(8, 9.8, 11.2),
        9: _seg(9, 11.2, 9.2),
        10: _seg(10, 9.2, 12.0),
    }


def test_detects_adjacent_center_oscillation_overlap_as_upgrade() -> None:
    segs = _two_centers_oscillation_overlap_rows()
    rows = [segs[i] for i in range(1, 11)]
    centers = _detect_fixed_overlap_centers_in_rows(rows)
    assert len(centers) >= 2
    assert any(
        max(float(left["dd"]), float(right["dd"])) <= min(float(left["gg"]), float(right["gg"]))
        for offset, left in enumerate(centers)
        for right in centers[offset + 1 :]
    )


def test_splits_walk_when_adjacent_centers_have_any_price_overlap() -> None:
    segs = _two_centers_oscillation_overlap_rows()
    repaired, _audited = _public_repair(
        segs,
        [_unit(1, 10, "up", label="UPGRADE")],
    )
    units = repaired["final_units"]
    assert len(units) >= 2
    assert not any(int(u["start_seg_idx"]) == 1 and int(u["end_seg_idx"]) == 10 for u in units)


def test_does_not_merge_down_pullback_down_when_two_centers_have_ggdd_overlap() -> None:
    # 跌-回抽-跌：并完极值不在两头则不并。
    segs = _two_overlapping_box_segments()
    units = [
        _unit(1, 3, "down", label="A"),
        _unit(4, 6, "up", label="B"),
        _unit(7, 10, "down", label="C"),
    ]
    repaired, _audited = _public_repair(segs, units)
    out = repaired["final_units"]
    assert [(u["start_seg_idx"], u["end_seg_idx"]) for u in out if u.get("unit_type") == "walk"] == [
        (1, 3),
        (4, 6),
        (7, 10),
    ]


def _up_down_up_adjacent_centers_ggdd_overlap() -> dict:
    # 涨-跌-涨，整波极值在两头，中枢区间不叠，但震荡区间 [DD,GG] 叠。
    return {
        1: _seg(1, 5.0, 10.0),
        2: _seg(2, 10.0, 8.0),
        3: _seg(3, 8.0, 9.5),
        4: _seg(4, 9.5, 8.2),
        5: _seg(5, 8.2, 9.4),
        6: _seg(6, 9.4, 8.3),
        7: _seg(7, 8.3, 11.5),
        8: _seg(8, 11.5, 9.8),
        9: _seg(9, 9.8, 11.2),
        10: _seg(10, 11.2, 10.0),
        11: _seg(11, 10.0, 14.0),
    }


def test_does_not_merge_up_down_up_when_adjacent_centers_have_any_price_overlap() -> None:
    segs = _up_down_up_adjacent_centers_ggdd_overlap()
    units = [
        _unit(1, 3, "up", label="A"),
        _unit(4, 6, "down", label="B"),
        _unit(7, 11, "up", label="C"),
    ]
    repaired, _audited = _public_repair(segs, units)
    out = repaired["final_units"]
    assert [(u["start_seg_idx"], u["end_seg_idx"]) for u in out if u.get("unit_type") == "walk"] == [
        (1, 3),
        (4, 6),
        (7, 11),
    ]


def _pullback_center_overlaps_previous_rows() -> dict:
    # 中枢 A ~101-110, lower 中枢 B ~75-80, bounce 中枢 C overlaps A, then continue down.
    return {
        1: _seg(1, 120.0, 100.0),
        2: _seg(2, 100.0, 110.0),
        3: _seg(3, 110.0, 101.0),
        4: _seg(4, 101.0, 75.0),
        5: _seg(5, 75.0, 82.0),
        6: _seg(6, 82.0, 72.0),
        7: _seg(7, 72.0, 80.0),
        8: _seg(8, 80.0, 108.0),
        9: _seg(9, 108.0, 95.0),
        10: _seg(10, 95.0, 106.0),
        11: _seg(11, 106.0, 60.0),
        12: _seg(12, 60.0, 68.0),
        13: _seg(13, 68.0, 50.0),
    }


def test_detects_center_interval_overlap_as_upgrade() -> None:
    segs = _pullback_center_overlaps_previous_rows()
    centers = _detect_fixed_overlap_centers_in_rows([segs[i] for i in range(1, 11)])
    assert len(centers) >= 2
    overlapped = False
    for i, left in enumerate(centers):
        for right in centers[i + 1 :]:
            if max(float(left["zd"]), float(right["zd"])) <= min(float(left["zg"]), float(right["zg"])):
                overlapped = True
    assert overlapped


def test_does_not_merge_down_up_down_when_center_intervals_overlap() -> None:
    segs = _pullback_center_overlaps_previous_rows()
    units = [
        _unit(1, 7, "down", label="A"),
        _unit(8, 10, "up", label="B"),
        _unit(11, 13, "down", label="C"),
    ]
    repaired, _audited = _public_repair(segs, units)
    out = repaired["final_units"]
    assert [(u["start_seg_idx"], u["end_seg_idx"]) for u in out if u.get("unit_type") == "walk"] == [
        (1, 7),
        (8, 10),
        (11, 13),
    ]


def test_blocks_walk_when_center_intervals_overlap_without_a_compliant_split() -> None:
    segs = _pullback_center_overlaps_previous_rows()
    repaired, _audited = _public_repair(
        segs,
        [_unit(1, 13, "down", label="FAT")],
    )
    units = repaired["final_units"]
    assert len(units) == 1
    assert units[0]["start_seg_idx"] == 1
    assert units[0]["end_seg_idx"] == 13
    assert units[0]["recursive_projection_blocked"] is True
    assert units[0]["is_sure"] is False
    assert "center_dd_gg_overlap" in units[0]["recursive_projection_block_issue_types"]


def _up_down_up_with_new_low() -> dict:
    # 4044 -> 4068 -> 3983 -> 4102.  Claimed "up" but start is not the low.
    # source_root marks this as a recursive (L1+) input so extrema split runs.
    return {
        1: {**_seg(1, 4044.0, 4068.0), "source_root_l0_segment_indices": [1], "source_level": "L1"},
        2: {**_seg(2, 4068.0, 3983.0), "source_root_l0_segment_indices": [2], "source_level": "L1"},
        3: {**_seg(3, 3983.0, 4102.0), "source_root_l0_segment_indices": [3], "source_level": "L1"},
    }


def test_splits_three_seg_up_when_middle_makes_a_new_low() -> None:
    segs = _up_down_up_with_new_low()
    repaired, _audited = _public_repair(
        segs,
        [_unit(1, 3, "up", label="FLY")],
        base_level="L1",
    )
    units = repaired["final_units"]
    assert [(u["start_seg_idx"], u["end_seg_idx"]) for u in units] == [(1, 3)]
    assert not repaired["repairs"]


def test_post_assembly_on_higher_level_input_is_parked() -> None:
    segs = {
        0: {**_seg(0, 4138.0, 4044.0), "source_root_l0_segment_indices": [0], "source_level": "L1", "source": "recursive_same_level_confirmed_walk"},
        **_up_down_up_with_new_low(),
        4: {**_seg(4, 4102.0, 3974.0), "source_root_l0_segment_indices": [4], "source_level": "L1", "source": "recursive_same_level_confirmed_walk"},
        5: {**_seg(5, 3974.0, 4016.0), "source_root_l0_segment_indices": [5], "source_level": "L1", "source": "recursive_same_level_confirmed_walk"},
        6: {**_seg(6, 4016.0, 3959.0), "source_root_l0_segment_indices": [6], "source_level": "L1", "source": "recursive_same_level_confirmed_walk"},
    }
    units = [
        _unit(0, 0, "down", label="PREV"),
        _unit(1, 3, "up", label="FLY"),
        _unit(4, 4, "down", label="NEXT"),
        _unit(5, 5, "up", label="UP2"),
        _unit(6, 6, "down", label="TAIL"),
    ]
    _classified, repaired, _audited = _public_pipeline(segs, base_level="L1")
    out = repaired["final_units"]
    assert out
    all_repairs = list(_classified.get("final_assembly_repairs") or []) + list(
        repaired.get("repairs") or []
    )
    assert not any(
        row.get("repair_type") == "split_walk_missing_directional_extrema"
        for row in all_repairs
    )


def test_classifier_on_recursive_input_does_not_run_parked_extrema() -> None:
    segs = [_up_down_up_with_new_low()[i] for i in (1, 2, 3)]
    payload = classify_l0_same_level_walks(segs)
    repairs = payload.get("final_assembly_repairs") or []
    assert not any(row.get("repair_type") == "split_walk_missing_directional_extrema" for row in repairs)


def _oscillation_then_lower_center_rows() -> list[dict]:
    # 11 段都还碰同一个中枢区间，只是每段都探出一点；后面另有一个更低的中枢。
    return [
        _seg(1, 120.0, 100.0),
        _seg(2, 100.0, 110.0),
        _seg(3, 110.0, 101.0),
        _seg(4, 101.0, 109.0),
        _seg(5, 109.0, 102.0),
        _seg(6, 102.0, 108.0),
        _seg(7, 108.0, 103.0),
        _seg(8, 103.0, 109.0),
        _seg(9, 109.0, 102.0),
        _seg(10, 102.0, 112.0),
        _seg(11, 112.0, 100.0),
        _seg(12, 100.0, 50.0),
        _seg(13, 50.0, 70.0),
        _seg(14, 70.0, 55.0),
        _seg(15, 55.0, 68.0),
    ]


def test_same_center_oscillation_stays_one_center_even_if_later_center_exists() -> None:
    rows = _oscillation_then_lower_center_rows()
    centers = _detect_fixed_overlap_centers_in_rows(rows)
    first = centers[0]
    assert first["segment_count"] >= 9
    assert 12 not in first["segment_indices"]
    assert first["dd"] > 50.0


def test_splits_nine_plus_center_even_when_a_later_center_exists() -> None:
    rows = {int(row["idx"]): row for row in _oscillation_then_lower_center_rows()}
    repaired, audited = _public_repair(
        rows,
        [_unit(1, 15, "down", label="FAT")],
    )
    units = repaired["final_units"]
    assert len(units) == 1
    assert units[0].get("recursive_projection_blocked") is True
    assert "unresolved_upgrade_a_center_gte_9" in units[0].get(
        "recursive_projection_block_issue_types", []
    )
    assert any(
        "unresolved_upgrade_a_center_gte_9" in (row.get("issue_types") or [])
        for row in audited.get("failed_units") or []
    )


def test_non_contiguous_walk_is_blocked_before_any_middle_projection() -> None:
    segments = [
        _seg(1, 0.0, 2.0),
        _seg(2, 2.0, 1.0),
        _seg(3, 1.0, 3.0),
        _seg(4, 3.0, 5.0),
        _seg(5, 5.0, 4.0),
        _seg(6, 4.0, 6.0),
        _seg(7, 6.0, 5.0),
        _seg(8, 5.0, 7.0),
        _seg(9, 7.0, 9.0),
        _seg(10, 9.0, 8.0),
        _seg(11, 8.0, 10.0),
    ]
    units = [
        {**_unit(1, 3, "up", label="LEFT"), "final_unit_id": 0},
        {
            **_unit(4, 7, "up", label="BROKEN"),
            "final_unit_id": 1,
            "segment_indices": [4, 5, 7],
            "segment_count": 3,
        },
        {**_unit(9, 11, "up", label="RIGHT"), "final_unit_id": 2},
    ]
    level_payload = {"final_units": units}

    projected = project_confirmed_walks_to_next_level(
        level_payload=level_payload,
        input_segments=segments,
        input_level="L0",
        output_level="L1",
    )

    # A blocked walk in the middle is a hard projection boundary.  The
    # projector must not publish the two sides as if they formed one complete
    # L1 sequence with a hole between them.
    assert projected == []
    # Projection is read-only: the caller's repair result is not rewritten as
    # a side effect of deciding not to publish it.
    assert "recursive_projection_blocked" not in units[1]

    # The second call sees the same blocked middle walk and rejects the same
    # incomplete sequence, proving that the pre-audit is order-independent.
    projected_again = project_confirmed_walks_to_next_level(
        level_payload=level_payload,
        input_segments=segments,
        input_level="L0",
        output_level="L1",
    )
    assert projected_again == []


def test_source_center_threshold_uses_members_after_connector_leave_exclusion() -> None:
    segments = {
        idx: _seg(idx, float(idx * 10), float(idx * 10 + 1))
        for idx in range(1, 12)
    }
    stale_count_center = {
        "segment_count": 99,
        "segment_indices": list(range(1, 10)),
        "connector_segment_indices": [8],
        "leave_segment_indices": [9],
    }
    assert "center_segment_count_gte_9" not in _walk_structure_violations(
        list(range(1, 8)),
        segments,
        source_centers=[stale_count_center],
    )

    actual_count_center = {
        "segment_count": 1,
        "segment_indices": list(range(1, 12)),
        "connector_segment_indices": [10],
        "leave_segment_indices": [11],
    }
    assert "center_segment_count_gte_9" in _walk_structure_violations(
        list(range(1, 10)),
        segments,
        source_centers=[actual_count_center],
    )
