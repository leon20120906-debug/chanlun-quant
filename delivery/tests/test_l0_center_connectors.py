from __future__ import annotations

from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _center_dd_gg,
    _detect_fixed_overlap_centers_in_rows,
    _walk_structure_violations,
    detect_l0_centers,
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


def _one_seg_connector_rows() -> list[dict]:
    # 中枢 ~4173-4187, then 1-seg 连接 4186→4023, then a lower 中枢 ~4052-4110.
    return [
        _seg(1, 4228.0, 4173.0),
        _seg(2, 4173.0, 4187.0),
        _seg(3, 4187.0, 4174.0),
        _seg(4, 4174.0, 4185.0),
        _seg(5, 4185.0, 4023.0),
        _seg(6, 4023.0, 4118.0),
        _seg(7, 4118.0, 4052.0),
        _seg(8, 4052.0, 4110.0),
        _seg(9, 4110.0, 4060.0),
    ]


def _three_seg_connector_rows() -> list[dict]:
    # 4-seg 中枢 A, then 3 L0 that are not a 4-seg 中枢, then 4-seg 中枢 B.
    return [
        _seg(1, 120.0, 100.0),
        _seg(2, 100.0, 110.0),
        _seg(3, 110.0, 101.0),
        _seg(4, 101.0, 108.0),
        _seg(5, 108.0, 70.0),
        _seg(6, 70.0, 82.0),
        _seg(7, 82.0, 55.0),
        _seg(8, 55.0, 48.0),
        _seg(9, 48.0, 52.0),
        _seg(10, 52.0, 40.0),
        _seg(11, 40.0, 50.0),
        _seg(12, 50.0, 42.0),
    ]


def test_one_seg_leave_is_connector_not_center_extension() -> None:
    rows = _one_seg_connector_rows()
    centers = _detect_fixed_overlap_centers_in_rows(rows)
    first = centers[0]
    assert 5 not in first["segment_indices"]
    assert first["end_seg_idx"] < 5
    assert first["dd"] > 4023.0
    assert first["zd"] >= 4170.0
    assert first["zg"] <= 4190.0


def test_three_seg_bridge_without_same_level_center_is_connector() -> None:
    rows = _three_seg_connector_rows()
    payload = detect_l0_centers(rows)
    first = payload["centers"][0]
    members = {int(i) for i in (first.get("segment_indices") or [])}
    leaves = {int(i) for i in (first.get("leave_segment_indices") or [])}
    absorbed = members - leaves
    assert 5 not in absorbed
    assert 6 not in absorbed
    assert 7 not in absorbed
    assert float(first.get("range_low", first.get("dd", 0.0))) > 70.0


def test_detect_l0_centers_does_not_expand_range_with_one_seg_connector() -> None:
    rows = _one_seg_connector_rows()
    payload = detect_l0_centers(rows)
    first = payload["centers"][0]
    members = set(first.get("segment_indices") or [])
    assert 5 not in members or 5 in set(first.get("leave_segment_indices") or [])
    assert float(first.get("range_low", first.get("dd", 0.0))) > 4023.0
    assert float(first["zd"]) >= 4170.0


def test_center_dd_gg_excludes_explicit_connector_and_leave_members() -> None:
    segments = {
        1: _seg(1, 120.0, 100.0),
        2: _seg(2, 100.0, 110.0),
        3: _seg(3, 110.0, 101.0),
        4: _seg(4, 101.0, 40.0),   # connector: extreme low must not enter DD
        5: _seg(5, 40.0, 200.0),   # leave: extreme high must not enter GG
    }
    center = {
        "segment_indices": [1, 2, 3, 4, 5],
        "connector_segment_indices": [4],
        "leave_segment_indices": [5],
    }

    assert _center_dd_gg(center, segments) == (100.0, 120.0)


def test_center_dd_gg_accepts_review_global_role_fields() -> None:
    segments = {
        1: _seg(1, 120.0, 100.0),
        2: _seg(2, 100.0, 110.0),
        3: _seg(3, 110.0, 101.0),
        4: _seg(4, 101.0, 40.0),   # connector in the review payload
        5: _seg(5, 40.0, 200.0),   # leave in the review payload
    }
    center = {
        # The review HTML keeps a display envelope, while the role fields
        # identify the only rows that may contribute to DD/GG.
        "segment_indices": [1, 2, 3, 4, 5],
        "member_global_indices": [1, 2, 3],
        "extension_global_indices": [],
        "connector_global_indices": [4],
        "leave_global_indices": [5],
    }

    assert _center_dd_gg(center, segments) == (100.0, 120.0)


def test_structure_validator_ignores_review_connector_price() -> None:
    segments = {
        1: _seg(1, 120.0, 100.0),
        2: _seg(2, 100.0, 110.0),
        3: _seg(3, 110.0, 101.0),
        4: _seg(4, 101.0, 200.0),   # connector spans both centers
        5: _seg(5, 200.0, 130.0),
        6: _seg(6, 130.0, 140.0),
        7: _seg(7, 140.0, 131.0),
    }
    centers = [
        {
            "segment_indices": [1, 2, 3, 4],
            "member_global_indices": [1, 2, 3],
            "connector_global_indices": [4],
        },
        {
            "segment_indices": [5, 6, 7],
            "member_global_indices": [5, 6, 7],
        },
    ]

    assert _walk_structure_violations(
        list(range(1, 8)),
        segments,
        source_centers=centers,
    ) == []


def _two_seg_connector_rows() -> list[dict]:
    # 中枢 A, then TWO L0 (not 1/3/5), then 中枢 B.  Both bridge segs are 连接.
    return [
        _seg(1, 120.0, 100.0),
        _seg(2, 100.0, 110.0),
        _seg(3, 110.0, 101.0),
        _seg(4, 101.0, 108.0),
        _seg(5, 108.0, 80.0),
        _seg(6, 80.0, 85.0),
        _seg(7, 85.0, 40.0),
        _seg(8, 40.0, 55.0),
        _seg(9, 55.0, 42.0),
    ]


def test_two_seg_bridge_between_centers_is_connector() -> None:
    rows = _two_seg_connector_rows()
    centers = _detect_fixed_overlap_centers_in_rows(rows)
    first = centers[0]
    assert 4 in first["segment_indices"]
    assert 5 not in first["segment_indices"]
    assert 6 not in first["segment_indices"]
    assert first["dd"] > 80.0


def _nine_member_overlap_rows() -> list[dict]:
    prices = [0.0, 10.0, 1.0, 9.0, 2.0, 8.0, 3.0, 7.0, 4.0, 6.0]
    return [_seg(index, prices[index - 1], prices[index]) for index in range(1, 10)]


def test_explicit_zero_centers_are_authoritative_against_generic_scan() -> None:
    rows = _nine_member_overlap_rows()
    segment_by_idx = {int(row["idx"]): row for row in rows}
    indices = list(segment_by_idx)

    # No facts means the legacy detector is requested and the real nine-
    # member center remains a structural violation.
    assert "center_segment_count_gte_9" in _walk_structure_violations(
        indices,
        segment_by_idx,
        source_centers=None,
    )
    # An explicit empty fact set means a valid connector-only parse; it must
    # not be replaced by the generic sliding-window detector.
    assert _walk_structure_violations(
        indices,
        segment_by_idx,
        source_centers=[],
    ) == []


def test_real_nine_member_and_overlapping_two_center_facts_still_block() -> None:
    rows = _nine_member_overlap_rows()
    segment_by_idx = {int(row["idx"]): row for row in rows}
    indices = list(segment_by_idx)
    nine_member_fact = {
        "segment_indices": indices,
        "member_global_indices": indices,
    }
    assert "center_segment_count_gte_9" in _walk_structure_violations(
        indices,
        segment_by_idx,
        source_centers=[nine_member_fact],
    )

    values = [10.0, 4.0, 9.0, 5.0, 20.0, 8.0, 16.0, 9.0]
    overlap_rows = [_seg(index, values[index - 1], values[index]) for index in range(1, 8)]
    overlap_by_idx = {int(row["idx"]): row for row in overlap_rows}
    centers = [
        {
            "segment_indices": [1, 2, 3, 4],
            "member_global_indices": [1, 2, 3],
            "connector_global_indices": [4],
        },
        {
            "segment_indices": [5, 6, 7],
            "member_global_indices": [5, 6, 7],
        },
    ]
    # The connector spans both price regions but is excluded from both
    # member-only DD/GG envelopes; the two actual centers still overlap.
    assert "center_dd_gg_overlap" in _walk_structure_violations(
        list(overlap_by_idx),
        overlap_by_idx,
        source_centers=centers,
    )
