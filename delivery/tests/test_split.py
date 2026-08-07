"""复杂中枢同级别拆分的端到端与极端情况测试。"""

from __future__ import annotations

from typing import Callable

import pytest

from chan_recursive_engine.pipeline.complex_pivot_split import (
    LineSegment,
    decompose_to_trends,
    optimal_pivot_split,
    optimal_trend_block_split,
    split_complex_pivot,
)


@pytest.fixture
def make_segments() -> Callable[[list[tuple[float, float, int]]], list[LineSegment]]:
    """根据 ``(start_price, end_price, direction)`` 列表生成有序线段。"""

    def factory(specs: list[tuple[float, float, int]]) -> list[LineSegment]:
        return [
            LineSegment(
                id=index,
                start_price=start_price,
                end_price=end_price,
                high=max(start_price, end_price),
                low=min(start_price, end_price),
                direction=direction,
                index=index,
            )
            for index, (start_price, end_price, direction) in enumerate(specs)
        ]

    return factory


def test_standard_nine_segment_extension_is_fully_split_without_gaps(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    """九段全部重叠时，奇数与首尾同向硬约束要求拆成三个三段走势。"""

    segments = make_segments(
        [(9.0, 13.0, 1) if index % 2 == 0 else (13.0, 8.0, -1) for index in range(9)]
    )

    blocks = optimal_trend_block_split(segments)
    result = split_complex_pivot(segments)

    assert [(block.start_index, block.end_index) for block in blocks] == [
        (0, 2),
        (3, 5),
        (6, 8),
    ]
    assert [block.segment_count for block in blocks] == [3, 3, 3]
    assert len(result["trends"]) == 3
    assert [trend["segment_count"] for trend in result["trends"]] == [3, 3, 3]
    assert result["coverage"]["all_covered"] is True


def test_seven_segment_oscillation_does_not_select_single_segment_gap(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    """存在多种候选时，DP 不应选择带一段孤立连接的方案。"""

    segments = make_segments(
        [
            (9.0, 13.0, 1),
            (13.0, 8.0, -1),
            (9.0, 12.0, 1),
            (30.0, 31.0, 1),  # 若同时选择两侧中枢，会形成 gap=1
            (9.0, 13.0, 1),
            (13.0, 8.0, -1),
            (9.0, 12.0, 1),
        ]
    )

    selected, gaps = optimal_pivot_split(segments)

    assert len(selected) == 1
    assert 1 not in gaps


def test_five_segments_without_pivot_are_reported_as_unresolved_connection(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    """无中枢序列不能伪造成盘整，全部线段应留在覆盖审计的未解决连接中。"""

    segments = make_segments([(10.0 + index, 11.0 + index, 1) for index in range(5)])

    selected, gaps = optimal_pivot_split(segments)
    result = split_complex_pivot(segments)

    assert selected == []
    assert gaps == [5]
    assert result["trends"] == []
    assert result["coverage"]["all_covered"] is False
    assert result["coverage"]["missing_ids"] == [0, 1, 2, 3, 4]


def test_one_segment_between_two_pivots_is_shared_by_adjacent_trends(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    segments = make_segments(
        [
            (9.0, 13.0, 1),
            (13.0, 8.0, -1),
            (9.0, 12.0, 1),
            (30.0, 31.0, 1),
            (9.0, 13.0, 1),
            (13.0, 8.0, -1),
            (9.0, 12.0, 1),
        ]
    )
    first = optimal_pivot_split(segments[:3])[0][0]
    second = optimal_pivot_split(segments[4:])[0][0]
    second = type(second)(
        segments=second.segments,
        zg=second.zg,
        zd=second.zd,
        start_index=4,
        end_index=6,
    )

    trends = decompose_to_trends(segments, selected_pivots=[first, second])

    assert trends[0]["leave"] is segments[3]
    assert trends[1]["enter"] is segments[3]
    assert trends[0]["leave"] is trends[1]["enter"]


def test_exactly_three_segments_form_one_trend_without_enter_or_leave(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    segments = make_segments(
        [
            (9.0, 13.0, 1),
            (13.0, 8.0, -1),
            (9.0, 12.0, 1),
        ]
    )

    result = split_complex_pivot(segments)

    assert len(result["trends"]) == 1
    assert result["trends"][0]["enter"] is None
    assert result["trends"][0]["leave"] is None
    assert result["trends"][0]["pivot"]["seg_ids"] == [0, 1, 2]
    assert result["coverage"]["all_covered"] is True


def test_thirty_two_segment_extension_is_fully_covered_by_odd_blocks(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    segments = make_segments(
        [(9.0, 13.0, 1) if index % 2 == 0 else (13.0, 8.0, -1) for index in range(32)]
    )

    blocks = optimal_trend_block_split(segments)
    result = split_complex_pivot(segments)

    assert len(blocks) == 6
    assert [block.segment_count for block in blocks] == [7, 5, 5, 5, 5, 5]
    assert result["coverage"]["all_covered"] is True
    assert result["coverage"]["missing_ids"] == []


def test_ten_segment_extension_prefers_two_odd_complete_blocks(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    segments = make_segments(
        [(9.0, 13.0, 1) if index % 2 == 0 else (13.0, 8.0, -1) for index in range(10)]
    )

    blocks = optimal_trend_block_split(segments)

    assert [block.segment_count for block in blocks] == [5, 5]


def test_equal_count_partition_prefers_blocks_whose_endpoints_are_price_extremes(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    points = [0.0, 3.0, 1.0, 4.0, 2.0, 10.0, 8.0, 9.0, 7.0, 8.0, 6.0, 7.0, 5.0]
    segments = make_segments(
        [
            (points[index], points[index + 1], 1 if index % 2 == 0 else -1)
            for index in range(12)
        ]
    )

    blocks = optimal_trend_block_split(segments)
    result = split_complex_pivot(segments)

    assert [block.segment_count for block in blocks] == [5, 7]
    assert all(trend["boundary_extremes"]["both_are_extremes"] for trend in result["trends"])


def test_strict_blocks_are_odd_and_start_end_segment_directions_match(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    segments = make_segments(
        [(9.0, 13.0, 1) if index % 2 == 0 else (13.0, 8.0, -1) for index in range(12)]
    )

    result = split_complex_pivot(segments)

    assert result["trends"]
    for trend in result["trends"]:
        assert trend["segment_count"] in {3, 5, 7}
        block = [segments[index] for index in trend["segment_ids"]]
        assert block[0].direction == block[-1].direction


def test_unusable_head_and_tail_are_assigned_to_adjacent_ordinary_trends(
    make_segments: Callable[[list[tuple[float, float, int]]], list[LineSegment]],
) -> None:
    segments = make_segments(
        [
            (30.0, 31.0, 1),  # head remainder: cannot join the alternating block
            (9.0, 13.0, 1),
            (13.0, 8.0, -1),
            (9.0, 12.0, 1),
            (13.0, 9.0, -1),
            (9.0, 12.0, 1),
        ]
    )

    result = split_complex_pivot(segments)

    assert len(result["trends"]) == 1
    assert result["trends"][0]["segment_count"] == 5
    merged = (
        result["adjacent_merge"]["merge_into_previous_ids"]
        + result["adjacent_merge"]["merge_into_next_ids"]
    )
    assert len(merged) == 1
    assert result["coverage"]["all_accounted"] is True
