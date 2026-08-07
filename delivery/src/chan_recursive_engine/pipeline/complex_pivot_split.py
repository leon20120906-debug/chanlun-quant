"""同级别复杂中枢拆分的基础数据类型与三段中枢计算。

当前模块只实现步骤 1，不参与现有生产主流程。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Sequence, Tuple


@dataclass(frozen=True, slots=True)
class LineSegment:
    """一条次级别线段。"""

    id: int
    start_price: float
    end_price: float
    high: float
    low: float
    direction: int
    time: datetime | None = None
    index: int | None = None

    def __post_init__(self) -> None:
        if self.direction not in {1, -1}:
            raise ValueError("direction must be 1 or -1")
        if float(self.high) < float(self.low):
            raise ValueError("high must be greater than or equal to low")
        if not float(self.low) <= float(self.start_price) <= float(self.high):
            raise ValueError("start_price must be inside [low, high]")
        if not float(self.low) <= float(self.end_price) <= float(self.high):
            raise ValueError("end_price must be inside [low, high]")


@dataclass(frozen=True, slots=True)
class Pivot:
    """由恰好三条方向交替线段构成的同级别中枢。"""

    segments: List[LineSegment]
    zg: float
    zd: float
    start_index: int
    end_index: int

    def __post_init__(self) -> None:
        if len(self.segments) != 3:
            raise ValueError("Pivot must contain exactly three segments")
        if self.end_index != self.start_index + 2:
            raise ValueError("Pivot end_index must equal start_index + 2")
        if float(self.zg) <= float(self.zd):
            raise ValueError("Pivot requires zg > zd")


@dataclass(frozen=True, slots=True)
class TrendBlock:
    """完整覆盖一段连续线段、且内部至少包含一个有效三段中枢的走势块。"""

    segments: List[LineSegment]
    pivot: Pivot
    start_index: int
    end_index: int

    def __post_init__(self) -> None:
        if not self.segments:
            raise ValueError("TrendBlock must contain segments")
        if self.end_index != self.start_index + len(self.segments) - 1:
            raise ValueError("TrendBlock indices do not match its segment count")
        if self.pivot.start_index < self.start_index or self.pivot.end_index > self.end_index:
            raise ValueError("TrendBlock pivot must be inside the block")

    @property
    def segment_count(self) -> int:
        return len(self.segments)


def _calc_zg_zd(
    seg_a: LineSegment,
    seg_b: LineSegment,
    seg_c: LineSegment,
) -> tuple[float, float]:
    segments = (seg_a, seg_b, seg_c)
    up_segments = [segment for segment in segments if segment.direction == 1]
    down_segments = [segment for segment in segments if segment.direction == -1]
    if not up_segments or not down_segments:
        raise ValueError("Pivot requires both up and down segments")
    zg = min(float(segment.high) for segment in up_segments)
    zd = max(float(segment.low) for segment in down_segments)
    return float(zg), float(zd)


def is_valid_pivot(
    seg_a: LineSegment,
    seg_b: LineSegment,
    seg_c: LineSegment,
) -> bool:
    """判断三条线段能否构成方向交替且 ``zg > zd`` 的中枢。"""

    directions_alternate = (
        seg_a.direction != seg_b.direction
        and seg_b.direction != seg_c.direction
    )
    if not directions_alternate:
        return False
    zg, zd = _calc_zg_zd(seg_a, seg_b, seg_c)
    return bool(zg > zd)


def calc_pivot(
    seg_a: LineSegment,
    seg_b: LineSegment,
    seg_c: LineSegment,
    start_idx: int,
) -> Pivot:
    """根据三条有效线段创建中枢；无效结构直接拒绝。"""

    if not is_valid_pivot(seg_a, seg_b, seg_c):
        raise ValueError("segments do not form a valid three-segment pivot")
    zg, zd = _calc_zg_zd(seg_a, seg_b, seg_c)
    return Pivot(
        segments=[seg_a, seg_b, seg_c],
        zg=zg,
        zd=zd,
        start_index=int(start_idx),
        end_index=int(start_idx) + 2,
    )


def find_candidate_pivots(segments: List[LineSegment]) -> List[Pivot]:
    """枚举时间序列中所有连续三段构成的有效候选中枢。

    候选之间允许共享线段；本函数只收集候选，不执行筛选或分解。
    """

    candidates: List[Pivot] = []
    for start_index in range(max(0, len(segments) - 2)):
        seg_a, seg_b, seg_c = segments[start_index : start_index + 3]
        if not is_valid_pivot(seg_a, seg_b, seg_c):
            continue
        candidates.append(calc_pivot(seg_a, seg_b, seg_c, start_idx=start_index))
    return sorted(candidates, key=lambda pivot: pivot.start_index)


def _connector_penalty(length: int) -> int:
    if length == 1:
        return 200
    if length == 2:
        return 50
    return 0


@dataclass(frozen=True, slots=True)
class _PivotDPState:
    """以某个候选中枢结尾的最优中枢链。"""

    cost: int
    selected_candidate_indices: Tuple[int, ...]


def optimal_pivot_split(
    segments: List[LineSegment],
) -> Tuple[List[Pivot], List[int]]:
    """通过动态规划选择互不重叠且连接段最不零散的候选中枢。

    DP 状态以“最后一个被选候选中枢”为结尾。每增加一个中枢获得
    ``-100`` 收益；头部、相邻中枢之间及尾部连接段统一使用连接段
    惩罚函数。返回的 ``gaps_lengths`` 与选中中枢一一对应，表示每个
    中枢之后的连接段长度，最后一个值表示尾部连接段长度。

    如果没有有效候选中枢，整个输入作为一个连接段返回。
    """

    candidates = find_candidate_pivots(segments)
    segment_count = len(segments)
    if not candidates:
        return [], [segment_count]

    states: List[_PivotDPState] = []

    def state_rank(state: _PivotDPState) -> tuple[int, int, Tuple[int, ...]]:
        starts = tuple(candidates[idx].start_index for idx in state.selected_candidate_indices)
        return state.cost, -len(state.selected_candidate_indices), starts

    for current_index, current in enumerate(candidates):
        # 当前中枢作为链中的第一个中枢；它之前的线段构成头部连接段。
        options = [
            _PivotDPState(
                cost=_connector_penalty(current.start_index) - 100,
                selected_candidate_indices=(current_index,),
            )
        ]
        for previous_index, previous in enumerate(candidates[:current_index]):
            if previous.end_index >= current.start_index:
                continue
            gap_length = current.start_index - previous.end_index - 1
            previous_state = states[previous_index]
            options.append(
                _PivotDPState(
                    cost=previous_state.cost + _connector_penalty(gap_length) - 100,
                    selected_candidate_indices=(
                        *previous_state.selected_candidate_indices,
                        current_index,
                    ),
                )
            )
        states.append(min(options, key=state_rank))

    # “不选择任何中枢”也是合法方案，整个输入作为连接段。
    final_options: List[_PivotDPState] = [
        _PivotDPState(
            cost=_connector_penalty(segment_count),
            selected_candidate_indices=(),
        )
    ]
    for candidate_index, candidate in enumerate(candidates):
        tail_length = segment_count - candidate.end_index - 1
        state = states[candidate_index]
        final_options.append(
            _PivotDPState(
                cost=state.cost + _connector_penalty(tail_length),
                selected_candidate_indices=state.selected_candidate_indices,
            )
        )
    best = min(final_options, key=state_rank)
    if not best.selected_candidate_indices:
        return [], [segment_count]

    selected = [candidates[index] for index in best.selected_candidate_indices]
    gaps_lengths = [
        selected[position + 1].start_index - pivot.end_index - 1
        if position + 1 < len(selected)
        else segment_count - pivot.end_index - 1
        for position, pivot in enumerate(selected)
    ]
    return selected, gaps_lengths


@dataclass(frozen=True, slots=True)
class _TrendBlockDPState:
    blocks: Tuple[TrendBlock, ...]
    boundary_extreme_miss_count: int
    boundary_extreme_distance: float
    even_block_count: int
    pivot_center_distance: float


@dataclass(frozen=True, slots=True)
class _TrendBlockSplitPlan:
    blocks: Tuple[TrendBlock, ...]
    merge_into_previous: Tuple[LineSegment, ...]
    merge_into_next: Tuple[LineSegment, ...]
    boundary_extreme_miss_count: int
    boundary_extreme_distance: float
    pivot_center_distance: float


def _block_boundary_extreme_metrics(block: TrendBlock) -> Dict[str, bool | float | str]:
    points = [float(block.segments[0].start_price)] + [
        float(segment.end_price) for segment in block.segments
    ]
    start_price, end_price = points[0], points[-1]
    lowest, highest = min(points), max(points)
    direction = "up" if end_price >= start_price else "down"
    if direction == "up":
        start_is_extreme = start_price == lowest
        end_is_extreme = end_price == highest
        distance = (start_price - lowest) + (highest - end_price)
    else:
        start_is_extreme = start_price == highest
        end_is_extreme = end_price == lowest
        distance = (highest - start_price) + (end_price - lowest)
    price_span = highest - lowest
    return {
        "direction": direction,
        "start_is_extreme": start_is_extreme,
        "end_is_extreme": end_is_extreme,
        "both_are_extremes": start_is_extreme and end_is_extreme,
        "normalized_distance": float(distance / price_span) if price_span > 0 else 0.0,
    }


def optimal_trend_block_split(
    segments: List[LineSegment],
    *,
    min_block_segments: int = 3,
    max_block_segments: int = 7,
) -> List[TrendBlock]:
    """将线段完整划分为尽量少的普通走势块。

    与旧的“奖励更多三段中枢”规则不同，本 DP 的状态是完整走势块：

    1. 每根输入线段必须且只能属于一个块；
    2. 每块长度在 ``min_block_segments`` 到 ``max_block_segments`` 之间；
    3. 每块内部至少包含一个有效三段中枢；
    4. 优先最少块数，其次最少偶数块，再让中枢尽量位于块中央。

    如果无法满足完整覆盖约束，返回空列表，禁止伪造走势。
    """

    return list(
        _optimal_trend_block_plan(
            segments,
            min_block_segments=min_block_segments,
            max_block_segments=max_block_segments,
        ).blocks
    )


def _optimal_trend_block_plan(
    segments: List[LineSegment],
    *,
    min_block_segments: int = 3,
    max_block_segments: int = 7,
) -> _TrendBlockSplitPlan:
    if min_block_segments < 3:
        raise ValueError("min_block_segments must be at least 3")
    if max_block_segments < min_block_segments:
        raise ValueError("max_block_segments must be >= min_block_segments")
    if min_block_segments % 2 == 0 or max_block_segments % 2 == 0:
        raise ValueError("block segment limits must be odd")
    segment_count = len(segments)
    if segment_count < min_block_segments:
        return _TrendBlockSplitPlan((), (), (), 0, 0.0, 0.0)

    candidates = find_candidate_pivots(segments)

    def select_block_pivot(start: int, end: int) -> Pivot | None:
        available = [
            pivot
            for pivot in candidates
            if pivot.start_index >= start and pivot.end_index < end
        ]
        if not available:
            return None
        block_center = (start + end - 1) / 2.0
        return min(
            available,
            key=lambda pivot: (
                abs(((pivot.start_index + pivot.end_index) / 2.0) - block_center),
                -(float(pivot.zg) - float(pivot.zd)),
                pivot.start_index,
            ),
        )

    def state_rank(state: _TrendBlockDPState) -> tuple[object, ...]:
        lengths = tuple(block.segment_count for block in state.blocks)
        length_spread = max(lengths) - min(lengths) if lengths else 0
        return (
            len(state.blocks),
            state.boundary_extreme_miss_count,
            state.boundary_extreme_distance,
            length_spread,
            state.pivot_center_distance,
            tuple(-length for length in lengths),
        )

    plans: List[_TrendBlockSplitPlan] = []
    for core_start in range(0, segment_count - min_block_segments + 1):
        states: List[_TrendBlockDPState | None] = [None] * (segment_count + 1)
        states[core_start] = _TrendBlockDPState((), 0, 0.0, 0, 0.0)
        for end in range(core_start + min_block_segments, segment_count + 1):
            options: List[_TrendBlockDPState] = []
            for start in range(max(core_start, end - max_block_segments), end - min_block_segments + 1):
                previous = states[start]
                block_length = end - start
                if previous is None or block_length % 2 == 0:
                    continue
                if segments[start].direction != segments[end - 1].direction:
                    continue
                pivot = select_block_pivot(start, end)
                if pivot is None:
                    continue
                block = TrendBlock(list(segments[start:end]), pivot, start, end - 1)
                block_center = (start + end - 1) / 2.0
                pivot_center = (pivot.start_index + pivot.end_index) / 2.0
                extreme_metrics = _block_boundary_extreme_metrics(block)
                options.append(
                    _TrendBlockDPState(
                        blocks=(*previous.blocks, block),
                        boundary_extreme_miss_count=previous.boundary_extreme_miss_count
                        + int(not bool(extreme_metrics["start_is_extreme"]))
                        + int(not bool(extreme_metrics["end_is_extreme"])),
                        boundary_extreme_distance=previous.boundary_extreme_distance
                        + float(extreme_metrics["normalized_distance"]),
                        even_block_count=0,
                        pivot_center_distance=previous.pivot_center_distance
                        + abs(pivot_center - block_center),
                    )
                )
            if options:
                states[end] = min(options, key=state_rank)
                state = states[end]
                assert state is not None
                plans.append(
                    _TrendBlockSplitPlan(
                        blocks=state.blocks,
                        merge_into_previous=tuple(segments[:core_start]),
                        merge_into_next=tuple(segments[end:]),
                        boundary_extreme_miss_count=state.boundary_extreme_miss_count,
                        boundary_extreme_distance=state.boundary_extreme_distance,
                        pivot_center_distance=state.pivot_center_distance,
                    )
                )

    if not plans:
        return _TrendBlockSplitPlan((), (), (), 0, 0.0, 0.0)

    def plan_rank(plan: _TrendBlockSplitPlan) -> tuple[object, ...]:
        lengths = tuple(block.segment_count for block in plan.blocks)
        return (
            len(plan.merge_into_previous) + len(plan.merge_into_next),
            len(plan.blocks),
            plan.boundary_extreme_miss_count,
            plan.boundary_extreme_distance,
            max(lengths) - min(lengths),
            plan.pivot_center_distance,
            len(plan.merge_into_previous),
        )

    return min(plans, key=plan_rank)


def _shift_pivot(pivot: Pivot, offset: int) -> Pivot:
    if offset == 0:
        return pivot
    return Pivot(
        segments=list(pivot.segments),
        zg=float(pivot.zg),
        zd=float(pivot.zd),
        start_index=int(pivot.start_index) + int(offset),
        end_index=int(pivot.end_index) + int(offset),
    )


def decompose_to_trends(
    segments: List[LineSegment],
    *,
    selected_pivots: Sequence[Pivot] | None = None,
) -> List[Dict[str, LineSegment | Pivot | None]]:
    """递归分解为平铺的同级别盘整走势单元。

    ``selected_pivots`` 是可选的装配入口，主要用于调用方已经完成候选
    选择的场景；默认使用 :func:`optimal_pivot_split`。

    长连接段会递归分解。若长连接段内部没有有效中枢，递归返回空，
    不会伪造盘整走势。单段连接同时作为前走势 ``leave`` 和后走势
    ``enter``；双段连接分别分配给前走势和后走势。
    """

    def decompose_range(
        range_segments: List[LineSegment],
        *,
        offset: int,
        forced_pivots: Sequence[Pivot] | None = None,
    ) -> List[Dict[str, LineSegment | Pivot | None]]:
        if len(range_segments) < 3:
            return []

        if forced_pivots is None:
            local_pivots, _ = optimal_pivot_split(range_segments)
            pivots = [_shift_pivot(pivot, offset) for pivot in local_pivots]
        else:
            pivots = sorted(list(forced_pivots), key=lambda pivot: pivot.start_index)
        if not pivots:
            return []

        def recurse_connector(local_start: int, local_end: int) -> List[Dict[str, LineSegment | Pivot | None]]:
            connector = range_segments[local_start:local_end]
            if len(connector) < 3:
                return []
            return decompose_range(connector, offset=offset + local_start)

        def trend_unit(pivot: Pivot) -> Dict[str, LineSegment | Pivot | None]:
            return {"enter": None, "pivot": pivot, "leave": None}

        result: List[Dict[str, LineSegment | Pivot | None]] = []
        current = trend_unit(pivots[0])

        # 处理第一个中枢之前的头部连接段。
        first_local_start = int(pivots[0].start_index) - offset
        head_recursive = recurse_connector(0, first_local_start)
        if head_recursive:
            result.extend(head_recursive)
        elif first_local_start > 0:
            # 无法递归形成盘整时，最靠近中枢的一段作为进入段。
            current["enter"] = range_segments[first_local_start - 1]

        for next_pivot in pivots[1:]:
            gap_start = int(current["pivot"].end_index) - offset + 1  # type: ignore[union-attr]
            gap_end = int(next_pivot.start_index) - offset
            gap = range_segments[gap_start:gap_end]
            next_unit = trend_unit(next_pivot)

            if len(gap) == 1:
                current["leave"] = gap[0]
                next_unit["enter"] = gap[0]
                result.append(current)
            elif len(gap) == 2:
                current["leave"] = gap[0]
                next_unit["enter"] = gap[1]
                result.append(current)
            elif len(gap) >= 3:
                recursive = recurse_connector(gap_start, gap_end)
                if recursive:
                    result.append(current)
                    result.extend(recursive)
                else:
                    # 连接段无法形成盘整时，仅保留靠近两端的进入/离开引用。
                    current["leave"] = gap[0]
                    next_unit["enter"] = gap[-1]
                    result.append(current)
            else:
                result.append(current)
            current = next_unit

        # 处理最后一个中枢之后的尾部连接段。
        tail_start = int(current["pivot"].end_index) - offset + 1  # type: ignore[union-attr]
        tail_recursive = recurse_connector(tail_start, len(range_segments))
        if tail_recursive:
            result.append(current)
            result.extend(tail_recursive)
        else:
            tail = range_segments[tail_start:]
            if tail:
                current["leave"] = tail[0]
            result.append(current)
        return result

    return decompose_range(segments, offset=0, forced_pivots=selected_pivots)


def _serialize_segment(segment: LineSegment | None) -> Dict[str, int | float] | None:
    if segment is None:
        return None
    return {
        "id": int(segment.id),
        "direction": int(segment.direction),
        "high": float(segment.high),
        "low": float(segment.low),
    }


def _serialize_pivot(pivot: Pivot) -> Dict[str, List[int] | float]:
    return {
        "seg_ids": [int(segment.id) for segment in pivot.segments],
        "zg": float(pivot.zg),
        "zd": float(pivot.zd),
    }


def _build_coverage_report(
    segments: List[LineSegment],
    trends: List[Dict[str, LineSegment | Pivot | None]],
) -> Dict[str, bool | List[int]]:
    """审计拆分结果是否覆盖输入；只允许相邻走势共享同一条连接段。"""

    original_ids = [int(segment.id) for segment in segments]
    if len(set(original_ids)) != len(original_ids):
        raise ValueError("LineSegment ids must be unique")

    reference_counts = {segment_id: 0 for segment_id in original_ids}
    for trend in trends:
        for edge_name in ("enter", "leave"):
            edge = trend[edge_name]
            if isinstance(edge, LineSegment) and edge.id in reference_counts:
                reference_counts[edge.id] += 1
        pivot = trend["pivot"]
        if isinstance(pivot, Pivot):
            for segment in pivot.segments:
                if segment.id in reference_counts:
                    reference_counts[segment.id] += 1

    shared_ids: set[int] = set()
    for index in range(len(trends) - 1):
        leave = trends[index]["leave"]
        enter = trends[index + 1]["enter"]
        if isinstance(leave, LineSegment) and leave is enter:
            shared_ids.add(int(leave.id))

    missing_ids = [
        segment_id for segment_id in original_ids if reference_counts[segment_id] == 0
    ]
    unexpected_duplicate_ids = [
        segment_id
        for segment_id in original_ids
        if reference_counts[segment_id] > (2 if segment_id in shared_ids else 1)
    ]
    covered_ids = [
        segment_id for segment_id in original_ids if reference_counts[segment_id] > 0
    ]
    return {
        "all_covered": not missing_ids and not unexpected_duplicate_ids,
        "covered_ids": covered_ids,
        "missing_ids": missing_ids,
        "shared_ids": sorted(shared_ids),
        "unexpected_duplicate_ids": unexpected_duplicate_ids,
    }


def _serialize_trend_block(block: TrendBlock) -> Dict[str, object]:
    pivot_local_start = block.pivot.start_index - block.start_index
    pivot_local_end = block.pivot.end_index - block.start_index
    enter_segments = block.segments[:pivot_local_start]
    leave_segments = block.segments[pivot_local_end + 1 :]
    return {
        "trend_type": "盘整",
        "segment_ids": [int(segment.id) for segment in block.segments],
        "segment_count": block.segment_count,
        "start_index": int(block.start_index),
        "end_index": int(block.end_index),
        "enter": _serialize_segment(enter_segments[-1] if enter_segments else None),
        "enter_segment_ids": [int(segment.id) for segment in enter_segments],
        "pivot": _serialize_pivot(block.pivot),
        "leave": _serialize_segment(leave_segments[0] if leave_segments else None),
        "leave_segment_ids": [int(segment.id) for segment in leave_segments],
        "boundary_extremes": _block_boundary_extreme_metrics(block),
    }


def _build_block_coverage_report(
    segments: List[LineSegment],
    blocks: List[TrendBlock],
    merge_into_previous: Sequence[LineSegment] = (),
    merge_into_next: Sequence[LineSegment] = (),
) -> Dict[str, bool | List[int]]:
    original_ids = [int(segment.id) for segment in segments]
    if len(set(original_ids)) != len(original_ids):
        raise ValueError("LineSegment ids must be unique")

    counts = {segment_id: 0 for segment_id in original_ids}
    for block in blocks:
        for segment in block.segments:
            if segment.id in counts:
                counts[int(segment.id)] += 1
    for segment in (*merge_into_previous, *merge_into_next):
        if segment.id in counts:
            counts[int(segment.id)] += 1
    covered_ids = [segment_id for segment_id in original_ids if counts[segment_id] > 0]
    missing_ids = [segment_id for segment_id in original_ids if counts[segment_id] == 0]
    duplicate_ids = [segment_id for segment_id in original_ids if counts[segment_id] > 1]
    return {
        "all_covered": not missing_ids and not duplicate_ids,
        "all_accounted": not missing_ids and not duplicate_ids,
        "covered_ids": covered_ids,
        "missing_ids": missing_ids,
        "shared_ids": [],
        "unexpected_duplicate_ids": duplicate_ids,
    }


def split_complex_pivot(segments: List[LineSegment]) -> Dict[str, object]:
    """使用完整走势块 DP 拆分复杂中枢，并返回覆盖审计。"""

    plan = _optimal_trend_block_plan(segments)
    blocks = list(plan.blocks)
    return {
        "original_count": len(segments),
        "trends": [_serialize_trend_block(block) for block in blocks],
        "adjacent_merge": {
            "merge_into_previous_ids": [
                int(segment.id) for segment in plan.merge_into_previous
            ],
            "merge_into_next_ids": [int(segment.id) for segment in plan.merge_into_next],
        },
        "coverage": _build_block_coverage_report(
            segments,
            blocks,
            plan.merge_into_previous,
            plan.merge_into_next,
        ),
        "connection_notes": "所有走势均为同级别盘整，形成趋势或盘整的连接",
    }


__all__ = [
    "LineSegment",
    "Pivot",
    "TrendBlock",
    "is_valid_pivot",
    "calc_pivot",
    "find_candidate_pivots",
    "optimal_pivot_split",
    "optimal_trend_block_split",
    "decompose_to_trends",
    "split_complex_pivot",
]
