from __future__ import annotations

import pytest

from chan_recursive_engine.pipeline.complex_pivot_split import (
    LineSegment,
    Pivot,
    calc_pivot,
    decompose_to_trends,
    find_candidate_pivots,
    is_valid_pivot,
    optimal_pivot_split,
    split_complex_pivot,
)


def _seg(
    segment_id: int,
    start_price: float,
    end_price: float,
    direction: int,
    *,
    index: int | None = None,
) -> LineSegment:
    return LineSegment(
        id=segment_id,
        start_price=start_price,
        end_price=end_price,
        high=max(start_price, end_price),
        low=min(start_price, end_price),
        direction=direction,
        index=index,
    )


def test_line_segment_exposes_price_range_and_optional_index() -> None:
    segment = _seg(7, 10.0, 13.0, 1, index=22)

    assert segment.id == 7
    assert segment.high == 13.0
    assert segment.low == 10.0
    assert segment.direction == 1
    assert segment.index == 22


def test_valid_pivot_requires_alternating_directions_and_zg_above_zd() -> None:
    a = _seg(0, 9.0, 13.0, 1)
    b = _seg(1, 12.0, 8.0, -1)
    c = _seg(2, 9.5, 12.0, 1)

    assert is_valid_pivot(a, b, c) is True


def test_non_alternating_segments_do_not_form_pivot() -> None:
    a = _seg(0, 9.0, 13.0, 1)
    b = _seg(1, 8.0, 12.0, 1)
    c = _seg(2, 12.0, 9.0, -1)

    assert is_valid_pivot(a, b, c) is False


def test_touching_zg_and_zd_is_not_valid_pivot() -> None:
    a = _seg(0, 9.0, 12.0, 1)
    b = _seg(1, 12.0, 10.0, -1)
    c = _seg(2, 10.0, 13.0, 1)

    # Up-segment highs: min(12, 13) = 12; down-segment lows: 10.
    # Adjust the down low to exactly touch ZG.
    b = LineSegment(id=1, start_price=13.0, end_price=12.0, high=13.0, low=12.0, direction=-1)

    assert is_valid_pivot(a, b, c) is False


def test_calc_pivot_uses_direction_specific_zg_zd_and_records_indices() -> None:
    a = _seg(0, 9.0, 13.0, 1)
    b = _seg(1, 12.0, 8.0, -1)
    c = _seg(2, 9.5, 12.0, 1)

    pivot = calc_pivot(a, b, c, start_idx=40)

    assert isinstance(pivot, Pivot)
    assert pivot.segments == [a, b, c]
    assert pivot.zg == 12.0
    assert pivot.zd == 8.0
    assert pivot.start_index == 40
    assert pivot.end_index == 42


def test_calc_pivot_rejects_invalid_three_segment_structure() -> None:
    a = _seg(0, 9.0, 13.0, 1)
    b = _seg(1, 8.0, 12.0, 1)
    c = _seg(2, 12.0, 9.0, -1)

    with pytest.raises(ValueError, match="valid three-segment pivot"):
        calc_pivot(a, b, c, start_idx=0)


def test_line_segment_rejects_direction_outside_plus_or_minus_one() -> None:
    with pytest.raises(ValueError, match="direction must be 1 or -1"):
        LineSegment(id=1, start_price=10.0, end_price=11.0, high=11.0, low=10.0, direction=0)


def test_find_candidate_pivots_scans_every_continuous_three_segment_window() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 12.0, 8.0, -1),
        _seg(2, 9.5, 12.0, 1),
        _seg(3, 13.0, 9.0, -1),
    ]

    pivots = find_candidate_pivots(segments)

    assert [(pivot.start_index, pivot.end_index) for pivot in pivots] == [(0, 2), (1, 3)]
    assert pivots[0].segments == segments[0:3]
    assert pivots[1].segments == segments[1:4]


def test_find_candidate_pivots_ignores_invalid_windows_and_keeps_sorted_indices() -> None:
    segments = [
        _seg(10, 9.0, 13.0, 1),
        _seg(11, 8.0, 12.0, 1),   # window 0 is not alternating
        _seg(12, 13.0, 9.0, -1),
        _seg(13, 9.5, 12.0, 1),   # window 1 is valid
        _seg(14, 13.0, 9.0, -1),  # window 2 is valid
    ]

    pivots = find_candidate_pivots(segments)

    assert [pivot.start_index for pivot in pivots] == [1, 2]


def test_find_candidate_pivots_returns_empty_when_fewer_than_three_segments() -> None:
    segments = [_seg(0, 9.0, 13.0, 1), _seg(1, 12.0, 8.0, -1)]

    assert find_candidate_pivots(segments) == []


def test_optimal_pivot_split_selects_adjacent_non_overlapping_pivots() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
        _seg(3, 13.0, 9.0, -1),
        _seg(4, 9.5, 12.0, 1),
        _seg(5, 12.0, 8.5, -1),
    ]

    selected, gaps = optimal_pivot_split(segments)

    assert [(pivot.start_index, pivot.end_index) for pivot in selected] == [(0, 2), (3, 5)]
    assert gaps == [0, 0]


def test_optimal_pivot_split_avoids_single_segment_gap_when_one_pivot_is_better() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),   # pivot 0-2
        _seg(3, 30.0, 31.0, 1),  # isolated one-segment gap
        _seg(4, 9.0, 13.0, 1),
        _seg(5, 13.0, 8.0, -1),
        _seg(6, 9.0, 12.0, 1),   # pivot 4-6
    ]

    selected, gaps = optimal_pivot_split(segments)

    assert len(selected) == 1
    assert selected[0].start_index in {0, 4}
    assert gaps == ([4] if selected[0].start_index == 0 else [0])


def test_optimal_pivot_split_accepts_two_segment_gap_due_to_lower_penalty() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
        _seg(3, 30.0, 31.0, 1),
        _seg(4, 31.0, 32.0, 1),
        _seg(5, 9.0, 13.0, 1),
        _seg(6, 13.0, 8.0, -1),
        _seg(7, 9.0, 12.0, 1),
    ]

    selected, gaps = optimal_pivot_split(segments)

    assert [(pivot.start_index, pivot.end_index) for pivot in selected] == [(0, 2), (5, 7)]
    assert gaps == [2, 0]


def test_optimal_pivot_split_allows_long_recursive_connector_without_penalty() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
        _seg(3, 30.0, 31.0, 1),
        _seg(4, 31.0, 32.0, 1),
        _seg(5, 32.0, 33.0, 1),
        _seg(6, 9.0, 13.0, 1),
        _seg(7, 13.0, 8.0, -1),
        _seg(8, 9.0, 12.0, 1),
    ]

    selected, gaps = optimal_pivot_split(segments)

    assert [(pivot.start_index, pivot.end_index) for pivot in selected] == [(0, 2), (6, 8)]
    assert gaps == [3, 0]


def test_optimal_pivot_split_no_candidate_returns_whole_sequence_as_connector() -> None:
    segments = [
        _seg(0, 10.0, 11.0, 1),
        _seg(1, 11.0, 12.0, 1),
        _seg(2, 12.0, 13.0, 1),
        _seg(3, 13.0, 14.0, 1),
        _seg(4, 14.0, 15.0, 1),
    ]

    assert optimal_pivot_split(segments) == ([], [5])


def test_decompose_pure_three_segment_pivot_returns_one_trend() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
    ]

    trends = decompose_to_trends(segments)

    assert len(trends) == 1
    assert trends[0]["enter"] is None
    assert trends[0]["pivot"].start_index == 0
    assert trends[0]["leave"] is None


def test_decompose_single_gap_segment_is_shared_as_leave_and_next_enter() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
        _seg(3, 30.0, 31.0, 1),
        _seg(4, 9.0, 13.0, 1),
        _seg(5, 13.0, 8.0, -1),
        _seg(6, 9.0, 12.0, 1),
    ]

    # Force the two-pivot interpretation for this assembly test. The DP itself
    # intentionally avoids this expensive one-segment gap.
    trends = decompose_to_trends(segments, selected_pivots=find_candidate_pivots(segments))

    assert len(trends) == 2
    assert trends[0]["leave"] is segments[3]
    assert trends[1]["enter"] is segments[3]
    assert trends[0]["leave"] is trends[1]["enter"]


def test_decompose_two_segment_gap_assigns_first_leave_and_second_next_enter() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
        _seg(3, 30.0, 31.0, 1),
        _seg(4, 31.0, 32.0, 1),
        _seg(5, 9.0, 13.0, 1),
        _seg(6, 13.0, 8.0, -1),
        _seg(7, 9.0, 12.0, 1),
    ]

    trends = decompose_to_trends(segments)

    assert len(trends) == 2
    assert trends[0]["leave"] is segments[3]
    assert trends[1]["enter"] is segments[4]


def test_decompose_long_gap_recursively_inserts_internal_pivot_trend() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
        # Three-segment recursive connector pivot.
        _seg(3, 19.0, 23.0, 1),
        _seg(4, 23.0, 18.0, -1),
        _seg(5, 19.0, 22.0, 1),
        _seg(6, 29.0, 33.0, 1),
        _seg(7, 33.0, 28.0, -1),
        _seg(8, 29.0, 32.0, 1),
    ]

    outer_pivots = [
        calc_pivot(*segments[0:3], start_idx=0),
        calc_pivot(*segments[6:9], start_idx=6),
    ]
    trends = decompose_to_trends(segments, selected_pivots=outer_pivots)

    assert [trend["pivot"].start_index for trend in trends] == [0, 3, 6]


def test_decompose_no_pivot_or_fewer_than_three_returns_empty() -> None:
    no_pivot = [_seg(idx, 10.0 + idx, 11.0 + idx, 1) for idx in range(5)]
    assert decompose_to_trends(no_pivot) == []
    assert decompose_to_trends(no_pivot[:2]) == []


def test_split_complex_pivot_serializes_trends_and_reports_complete_coverage() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
    ]

    result = split_complex_pivot(segments)

    assert result["original_count"] == 3
    assert len(result["trends"]) == 1
    assert result["trends"][0]["trend_type"] == "盘整"
    assert result["trends"][0]["segment_ids"] == [0, 1, 2]
    assert result["trends"][0]["segment_count"] == 3
    assert result["trends"][0]["enter"] is None
    assert result["trends"][0]["pivot"] == {
        "seg_ids": [0, 1, 2],
        "zg": 12.0,
        "zd": 8.0,
    }
    assert result["trends"][0]["leave"] is None
    assert result["coverage"] == {
        "all_covered": True,
        "all_accounted": True,
        "covered_ids": [0, 1, 2],
        "missing_ids": [],
        "shared_ids": [],
        "unexpected_duplicate_ids": [],
    }


def test_split_complex_pivot_absorbs_short_connector_into_one_complete_block() -> None:
    segments = [
        _seg(0, 9.0, 13.0, 1),
        _seg(1, 13.0, 8.0, -1),
        _seg(2, 9.0, 12.0, 1),
        _seg(3, 30.0, 31.0, 1),
        _seg(4, 9.0, 13.0, 1),
        _seg(5, 13.0, 8.0, -1),
        _seg(6, 9.0, 12.0, 1),
    ]

    result = split_complex_pivot(segments)

    assert len(result["trends"]) == 1
    assert result["trends"][0]["segment_ids"] == [0, 1, 2, 3, 4, 5, 6]
    assert result["trends"][0]["leave"]["id"] == 3
    assert result["coverage"]["all_covered"] is True
    assert result["coverage"]["shared_ids"] == []
    assert result["coverage"]["unexpected_duplicate_ids"] == []


def test_split_complex_pivot_reports_unresolved_segments_instead_of_claiming_coverage() -> None:
    segments = [_seg(idx, 10.0 + idx, 11.0 + idx, 1) for idx in range(5)]

    result = split_complex_pivot(segments)

    assert result["trends"] == []
    assert result["coverage"]["all_covered"] is False
    assert result["coverage"]["missing_ids"] == [0, 1, 2, 3, 4]
