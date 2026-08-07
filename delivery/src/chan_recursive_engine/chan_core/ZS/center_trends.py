from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from .center_detection import _normalize_segments, segment_in_zs
from .center_engine import (
    DEFAULT_MIN_CONFIRM_SEGMENTS,
    DEFAULT_MIN_OVERLAP_RATIO,
    DEFAULT_TREND_TERMINATION_WINDOW,
    LOGGER,
)
from .center_layers import build_zs_list
from .center_models import (
    CenterZSRecord,
    SegmentView,
    TrendSplitAnchorRecord,
    TrendSplitPipelineResult,
    TrendTerminationRecord,
)


def _effective_window_size(value: int) -> int:
    parsed = int(value)
    if parsed <= 0:
        LOGGER.warning("trend termination window=%s is invalid, fallback to %s", parsed, DEFAULT_TREND_TERMINATION_WINDOW)
        return DEFAULT_TREND_TERMINATION_WINDOW
    return parsed


def _segment_index_to_pos(segments: Sequence[SegmentView]) -> dict[int, int]:
    return {int(segment.index): idx for idx, segment in enumerate(segments)}


def _find_first_direction_pos(
    segments: Sequence[SegmentView],
    *,
    start_pos: int,
    direction: str,
) -> int | None:
    target = str(direction or "").strip().lower()
    if target not in {"up", "down"}:
        return None
    for pos in range(max(0, int(start_pos)), len(segments)):
        if str(segments[pos].direction or "").strip().lower() == target:
            return pos
    return None


def _find_rebound_pos_after_leave(
    segments: Sequence[SegmentView],
    zs: CenterZSRecord,
    *,
    leave_pos: int,
) -> tuple[int | None, str]:
    leave_direction = str(zs.leave_direction or "").strip().lower()
    rebound_direction = "down" if leave_direction == "up" else "up" if leave_direction == "down" else ""
    if rebound_direction not in {"up", "down"}:
        return None, "invalid_leave_direction"

    rebound_pos = _find_first_direction_pos(
        segments,
        start_pos=int(leave_pos) + 1,
        direction=rebound_direction,
    )
    if rebound_pos is None:
        return None, "no_opposite_rebound"
    if segment_in_zs(segments[rebound_pos], zs):
        return rebound_pos, "reentered_core_on_rebound"
    return rebound_pos, "ok"


def _find_extreme_in_window(
    segments: Sequence[SegmentView],
    *,
    leave_pos: int,
    rebound_pos: int,
    leave_direction: str,
    window_size: int,
) -> tuple[int | None, int]:
    leave_segment = segments[int(leave_pos)]
    last_pos = min(len(segments) - 1, int(rebound_pos) + int(window_size) - 1)
    extreme_pos: int | None = None

    direction = str(leave_direction or "").strip().lower()
    if direction == "up":
        best_value = float(leave_segment.high)
        for pos in range(int(rebound_pos), last_pos + 1):
            price = float(segments[pos].high)
            if price > best_value:
                best_value = price
                extreme_pos = pos
            elif extreme_pos is not None and price == best_value and pos > extreme_pos:
                extreme_pos = pos
        return extreme_pos, last_pos

    best_value = float(leave_segment.low)
    for pos in range(int(rebound_pos), last_pos + 1):
        price = float(segments[pos].low)
        if price < best_value:
            best_value = price
            extreme_pos = pos
        elif extreme_pos is not None and price == best_value and pos > extreme_pos:
            extreme_pos = pos
    return extreme_pos, last_pos


def build_trend_termination_list(
    segments: Sequence[Any],
    *,
    zs_list: Sequence[CenterZSRecord] | None = None,
    window_size: int = DEFAULT_TREND_TERMINATION_WINDOW,
    include_pending: bool = False,
    logger: logging.Logger | None = None,
) -> list[TrendTerminationRecord]:
    """Split trend termination by strict leave-rebound-window rule.

    Rule summary:
    1) Start from confirmed center leave segment.
    2) Find opposite rebound segment that does not reenter center core.
    3) Count `window_size` segments from rebound segment:
       - no new extreme -> end at leave segment
       - has new extreme -> end at extreme segment
    4) If another valid leave+rebound pair appears inside the window,
       reset anchor to that new leave center and continue.
    """

    active_logger = logger or LOGGER
    normalized_segments = _normalize_segments(segments)
    if not normalized_segments:
        return []

    centers = list(zs_list if zs_list is not None else build_zs_list(normalized_segments, logger=active_logger))
    confirmed = [
        item
        for item in centers
        if str(item.kind or "").lower() == "confirmed"
        and item.leave_seg_index is not None
        and str(item.leave_direction or "").lower() in {"up", "down"}
    ]
    if not confirmed:
        return []

    segment_pos_by_index = _segment_index_to_pos(normalized_segments)
    sorted_centers = sorted(
        [item for item in confirmed if int(item.leave_seg_index) in segment_pos_by_index],
        key=lambda item: segment_pos_by_index[int(item.leave_seg_index)],
    )
    if not sorted_centers:
        return []

    window = _effective_window_size(window_size)
    consumed_center_ids: set[int] = set()
    result: list[TrendTerminationRecord] = []
    trend_start_seg_index = int(normalized_segments[0].index)

    while True:
        root_center = next(
            (
                item
                for item in sorted_centers
                if int(item.zs_id) not in consumed_center_ids
                and int(item.start_seg_index) >= int(trend_start_seg_index)
            ),
            None,
        )
        if root_center is None:
            break

        chain_center_ids: list[int] = []
        reset_count = 0
        active_center = root_center
        termination: TrendTerminationRecord | None = None

        while True:
            chain_center_ids.append(int(active_center.zs_id))
            leave_index = int(active_center.leave_seg_index)  # type: ignore[arg-type]
            leave_pos = segment_pos_by_index.get(leave_index)
            if leave_pos is None:
                break

            rebound_pos, rebound_status = _find_rebound_pos_after_leave(
                normalized_segments,
                active_center,
                leave_pos=leave_pos,
            )
            if rebound_pos is None or rebound_status != "ok":
                if include_pending:
                    termination = TrendTerminationRecord(
                        trend_id=len(result),
                        origin_zs_id=int(root_center.zs_id),
                        active_zs_id=int(active_center.zs_id),
                        leave_seg_index=int(normalized_segments[leave_pos].index),
                        leave_direction=str(active_center.leave_direction),
                        rebound_seg_index=None if rebound_pos is None else int(normalized_segments[rebound_pos].index),
                        window_end_seg_index=None,
                        final_end_seg_index=int(normalized_segments[leave_pos].index),
                        new_trend_start_seg_index=int(normalized_segments[leave_pos].index),
                        final_end_reason=rebound_status,
                        extreme_seg_index=None,
                        reset_count=reset_count,
                    )
                break

            extreme_pos, window_end_pos = _find_extreme_in_window(
                normalized_segments,
                leave_pos=leave_pos,
                rebound_pos=rebound_pos,
                leave_direction=str(active_center.leave_direction),
                window_size=window,
            )

            reset_center: CenterZSRecord | None = None
            for candidate in sorted_centers:
                if int(candidate.zs_id) in chain_center_ids:
                    continue
                if int(candidate.start_seg_index) < int(trend_start_seg_index):
                    continue
                candidate_leave_pos = segment_pos_by_index.get(int(candidate.leave_seg_index))  # type: ignore[arg-type]
                if candidate_leave_pos is None:
                    continue
                if candidate_leave_pos <= leave_pos:
                    continue
                if candidate_leave_pos > window_end_pos:
                    break
                candidate_rebound_pos, candidate_status = _find_rebound_pos_after_leave(
                    normalized_segments,
                    candidate,
                    leave_pos=candidate_leave_pos,
                )
                if candidate_rebound_pos is None or candidate_status != "ok":
                    continue
                if candidate_rebound_pos <= window_end_pos:
                    reset_center = candidate
                    break

            if reset_center is not None:
                reset_count += 1
                active_logger.info(
                    "trend termination reset: root_zs=%s active_zs=%s -> new_active_zs=%s",
                    root_center.zs_id,
                    active_center.zs_id,
                    reset_center.zs_id,
                )
                active_center = reset_center
                continue

            final_pos = extreme_pos if extreme_pos is not None else leave_pos
            termination = TrendTerminationRecord(
                trend_id=len(result),
                origin_zs_id=int(root_center.zs_id),
                active_zs_id=int(active_center.zs_id),
                leave_seg_index=int(normalized_segments[leave_pos].index),
                leave_direction=str(active_center.leave_direction),
                rebound_seg_index=int(normalized_segments[rebound_pos].index),
                window_end_seg_index=int(normalized_segments[window_end_pos].index),
                final_end_seg_index=int(normalized_segments[final_pos].index),
                new_trend_start_seg_index=int(normalized_segments[final_pos].index),
                final_end_reason="terminated_on_extreme" if extreme_pos is not None else "terminated_on_leave",
                extreme_seg_index=None if extreme_pos is None else int(normalized_segments[extreme_pos].index),
                reset_count=reset_count,
            )
            break

        if termination is not None:
            termination.trend_id = len(result)
            result.append(termination)
            trend_start_seg_index = int(termination.new_trend_start_seg_index)
        for center_id in chain_center_ids:
            consumed_center_ids.add(int(center_id))

    return result


def _extract_trend_start_seg_index(item: Any) -> int | None:
    if isinstance(item, TrendTerminationRecord):
        return int(item.new_trend_start_seg_index)
    if isinstance(item, Mapping):
        value = item.get("new_trend_start_seg_index")
        if value is None:
            return None
        return int(value)
    if hasattr(item, "new_trend_start_seg_index"):
        return int(getattr(item, "new_trend_start_seg_index"))
    return None


def _extract_anchor_seg_index(item: Any) -> int | None:
    if isinstance(item, TrendSplitAnchorRecord):
        return int(item.anchor_seg_index)
    if isinstance(item, Mapping):
        value = item.get("anchor_seg_index")
        if value is None:
            return None
        return int(value)
    if hasattr(item, "anchor_seg_index"):
        return int(getattr(item, "anchor_seg_index"))
    return None


def _extract_anchor_source(item: Any) -> str:
    if isinstance(item, TrendSplitAnchorRecord):
        return str(item.source)
    if isinstance(item, Mapping):
        return str(item.get("source") or "")
    if hasattr(item, "source"):
        return str(getattr(item, "source"))
    return ""


def _extract_anchor_relation_direction(item: Any) -> str | None:
    if isinstance(item, TrendSplitAnchorRecord):
        value = item.relation_direction
    elif isinstance(item, Mapping):
        value = item.get("relation_direction")
    elif hasattr(item, "relation_direction"):
        value = getattr(item, "relation_direction")
    else:
        value = None
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in {"up", "down"}:
        return text
    return None


def _extract_anchor_pivot_point(item: Any) -> str:
    if isinstance(item, TrendSplitAnchorRecord):
        value = item.pivot_point
    elif isinstance(item, Mapping):
        value = item.get("pivot_point")
    elif hasattr(item, "pivot_point"):
        value = getattr(item, "pivot_point")
    else:
        value = None
    text = str(value or "").strip().lower()
    if text == "end":
        return "end"
    return "start"


def _center_relation_direction(left: CenterZSRecord, right: CenterZSRecord) -> str | None:
    if float(right.zd) > float(left.zg):
        return "up"
    if float(right.zg) < float(left.zd):
        return "down"
    left_mid = (float(left.zd) + float(left.zg)) / 2.0
    right_mid = (float(right.zd) + float(right.zg)) / 2.0
    if right_mid > left_mid:
        return "up"
    if right_mid < left_mid:
        return "down"
    return None


def _resolve_anchor_pivot_point(
    source: str,
    relation_direction: str | None,
    *,
    segment_direction: str | None = None,
) -> str:
    source_text = str(source or "").strip().lower()
    direction_text = str(relation_direction or "").strip().lower()
    segment_text = str(segment_direction or "").strip().lower()
    if source_text == "center_gap_extremum":
        if direction_text == "up":
            return "end" if segment_text == "up" else "start"
        if direction_text == "down":
            return "end" if segment_text == "down" else "start"
    return "start"


def _find_gap_extremum_anchor_seg_index(
    segments: Sequence[SegmentView],
    *,
    left_end_seg_index: int,
    right_start_seg_index: int,
    relation_direction: str,
) -> int | None:
    candidates = [
        segment
        for segment in segments
        if int(left_end_seg_index) < int(segment.index) < int(right_start_seg_index)
    ]
    if not candidates:
        return None

    direction = str(relation_direction or "").strip().lower()
    if direction == "up":
        best = max(candidates, key=lambda seg: (float(seg.high), int(seg.index)))
        return int(best.index)
    if direction == "down":
        best = min(candidates, key=lambda seg: (float(seg.low), -int(seg.index)))
        # tie with equal low keeps larger index because of -index in min tuple
        return int(best.index)
    return None


def build_trend_split_anchor_list(
    segments: Sequence[Any],
    *,
    zs_list: Sequence[CenterZSRecord] | None = None,
    trend_terminations: Sequence[Any] | None = None,
    logger: logging.Logger | None = None,
) -> list[TrendSplitAnchorRecord]:
    """Build split anchors from yellow lines and center-gap extrema fallback."""

    active_logger = logger or LOGGER
    normalized_segments = _normalize_segments(segments)
    if not normalized_segments:
        return []
    segment_by_index = {int(item.index): item for item in normalized_segments}

    centers = list(zs_list if zs_list is not None else build_zs_list(normalized_segments, logger=active_logger))
    confirmed = sorted(
        [item for item in centers if str(item.kind or "").lower() == "confirmed"],
        key=lambda item: (int(item.start_seg_index), int(item.end_seg_index)),
    )
    terminations = (
        list(trend_terminations)
        if trend_terminations is not None
        else list(build_trend_termination_list(normalized_segments, zs_list=confirmed, logger=active_logger))
    )

    pos_by_seg_index = _segment_index_to_pos(normalized_segments)
    anchor_by_seg_index: dict[int, TrendSplitAnchorRecord] = {}
    yellow_indices: list[int] = []

    for item in terminations:
        seg_index = _extract_trend_start_seg_index(item)
        if seg_index is None:
            continue
        if int(seg_index) not in pos_by_seg_index:
            continue
        yellow_indices.append(int(seg_index))
        if int(seg_index) not in anchor_by_seg_index:
            anchor_by_seg_index[int(seg_index)] = TrendSplitAnchorRecord(
                anchor_seg_index=int(seg_index),
                source="yellow",
                pivot_point=_resolve_anchor_pivot_point("yellow", None),
            )

    yellow_set = set(yellow_indices)
    for left_center, right_center in zip(confirmed, confirmed[1:]):
        left_end = int(left_center.end_seg_index)
        right_start = int(right_center.start_seg_index)
        if left_end >= right_start:
            continue
        has_yellow_between = any(left_end < idx <= right_start for idx in yellow_set)
        if has_yellow_between:
            continue

        relation_direction = _center_relation_direction(left_center, right_center)
        if relation_direction not in {"up", "down"}:
            continue

        anchor_seg_index = _find_gap_extremum_anchor_seg_index(
            normalized_segments,
            left_end_seg_index=left_end,
            right_start_seg_index=right_start,
            relation_direction=relation_direction,
        )
        if anchor_seg_index is None:
            continue
        if anchor_seg_index in anchor_by_seg_index:
            continue
        anchor_segment = segment_by_index.get(int(anchor_seg_index))
        anchor_by_seg_index[anchor_seg_index] = TrendSplitAnchorRecord(
            anchor_seg_index=int(anchor_seg_index),
            source="center_gap_extremum",
            relation_direction=relation_direction,
            pivot_point=_resolve_anchor_pivot_point(
                "center_gap_extremum",
                relation_direction,
                segment_direction=None if anchor_segment is None else anchor_segment.direction,
            ),
            left_zs_id=int(left_center.zs_id),
            right_zs_id=int(right_center.zs_id),
        )

    anchors = sorted(anchor_by_seg_index.values(), key=lambda item: int(item.anchor_seg_index))
    active_logger.info(
        "build_trend_split_anchor_list: anchor_count=%s yellow_count=%s fallback_count=%s",
        len(anchors),
        sum(1 for item in anchors if item.source == "yellow"),
        sum(1 for item in anchors if item.source == "center_gap_extremum"),
    )
    return anchors


def build_trend_split_pipeline(
    segments: Sequence[Any],
    *,
    min_confirm_segments: int = DEFAULT_MIN_CONFIRM_SEGMENTS,
    min_overlap_ratio: float | None = DEFAULT_MIN_OVERLAP_RATIO,
    window_size: int = DEFAULT_TREND_TERMINATION_WINDOW,
    exclude_trend_anchor_from_center: bool = True,
    logger: logging.Logger | None = None,
) -> TrendSplitPipelineResult:
    """Strict trend split pipeline.

    Pipeline order:
    1) Build base confirmed centers.
    2) Build yellow trend terminations from base centers.
    3) Rebuild confirmed centers in yellow-scoped windows (yellow first).
    4) Build split anchors from scoped centers, fallback to cyan extrema only
       when yellow is absent between adjacent centers.
    """

    active_logger = logger or LOGGER
    normalized = _normalize_segments(segments)
    if not normalized:
        return TrendSplitPipelineResult(
            base_confirmed_zs=[],
            trend_terminations=[],
            trend_scoped_confirmed_zs=[],
            split_anchors=[],
        )

    base_confirmed = build_zs_list(
        normalized,
        min_confirm_segments=min_confirm_segments,
        min_overlap_ratio=min_overlap_ratio,
        logger=active_logger,
    )
    trend_terminations = build_trend_termination_list(
        normalized,
        zs_list=base_confirmed,
        window_size=window_size,
        logger=active_logger,
    )
    yellow_indices = sorted({int(item.new_trend_start_seg_index) for item in trend_terminations})
    yellow_anchors = [
        TrendSplitAnchorRecord(
            anchor_seg_index=int(index),
            source="yellow",
            pivot_point=_resolve_anchor_pivot_point("yellow", None),
        )
        for index in yellow_indices
    ]
    trend_scoped_confirmed = build_trend_scoped_zs_list(
        normalized,
        split_anchors=yellow_anchors,
        trend_terminations=trend_terminations,
        min_confirm_segments=min_confirm_segments,
        min_overlap_ratio=min_overlap_ratio,
        exclude_trend_anchor_from_center=exclude_trend_anchor_from_center,
        logger=active_logger,
    )
    split_anchors = build_trend_split_anchor_list(
        normalized,
        zs_list=trend_scoped_confirmed,
        trend_terminations=trend_terminations,
        logger=active_logger,
    )

    return TrendSplitPipelineResult(
        base_confirmed_zs=base_confirmed,
        trend_terminations=trend_terminations,
        trend_scoped_confirmed_zs=trend_scoped_confirmed,
        split_anchors=split_anchors,
    )


def build_trend_scoped_zs_list(
    segments: Sequence[Any],
    *,
    split_anchors: Sequence[Any] | None = None,
    trend_terminations: Sequence[Any] | None = None,
    min_confirm_segments: int = DEFAULT_MIN_CONFIRM_SEGMENTS,
    min_overlap_ratio: float | None = DEFAULT_MIN_OVERLAP_RATIO,
    exclude_trend_anchor_from_center: bool = True,
    logger: logging.Logger | None = None,
) -> list[CenterZSRecord]:
    """Rebuild confirmed centers in trend windows.

    Window split rule:
    - each trend starts from `new_trend_start_seg_index` (yellow segment);
    - center search for that new trend starts from the next segment by default
      (`exclude_trend_anchor_from_center=True`), so yellow cannot be first
      segment of a center.
    - for center-gap-extremum anchors with `relation_direction='up'` (high-point
      divider), trend ends at that anchor segment endpoint, so next trend center
      search starts from the following segment.
    """

    active_logger = logger or LOGGER
    normalized = _normalize_segments(segments)
    if not normalized:
        return []

    pos_by_index = _segment_index_to_pos(normalized)
    base_centers = build_zs_list(
        normalized,
        min_confirm_segments=min_confirm_segments,
        min_overlap_ratio=min_overlap_ratio,
        logger=active_logger,
    )
    raw_anchors = (
        list(split_anchors)
        if split_anchors is not None
        else list(
            build_trend_split_anchor_list(
                normalized,
                zs_list=base_centers,
                trend_terminations=trend_terminations,
                logger=active_logger,
            )
        )
    )

    anchor_items: list[dict[str, Any]] = [{"pos": 0, "source": "root", "relation_direction": None, "pivot_point": "start"}]
    used_positions = {0}
    for item in raw_anchors:
        seg_index = _extract_anchor_seg_index(item)
        if seg_index is None:
            continue
        pos = pos_by_index.get(int(seg_index))
        if pos is None or int(pos) in used_positions:
            continue
        used_positions.add(int(pos))
        anchor_items.append(
            {
                "pos": int(pos),
                "source": _extract_anchor_source(item),
                "relation_direction": _extract_anchor_relation_direction(item),
                "pivot_point": _extract_anchor_pivot_point(item),
            }
        )
    anchor_items.sort(key=lambda item: int(item["pos"]))

    confirmed: list[CenterZSRecord] = []
    next_id = 0
    for idx, anchor in enumerate(anchor_items):
        anchor_pos = int(anchor["pos"])
        next_anchor_pos = int(anchor_items[idx + 1]["pos"]) if idx + 1 < len(anchor_items) else len(normalized)
        window_start_pos = int(anchor_pos)
        required_start_direction: str | None = None
        anchor_source = str(anchor.get("source") or "")
        pivot_point = _extract_anchor_pivot_point(anchor)
        if idx > 0 and anchor_source == "yellow":
            anchor_direction = str(normalized[anchor_pos].direction)
            required_start_direction = "down" if anchor_direction == "up" else "up"
        if idx > 0 and anchor_source == "yellow" and exclude_trend_anchor_from_center:
            window_start_pos += 1
        if idx > 0 and anchor_source == "center_gap_extremum" and pivot_point == "end":
            window_start_pos += 1
        window_end_pos = int(next_anchor_pos) - 1
        if window_start_pos > window_end_pos:
            continue

        window_segments = normalized[window_start_pos : window_end_pos + 1]
        if len(window_segments) < 3:
            continue
        window_centers = build_zs_list(
            window_segments,
            min_confirm_segments=min_confirm_segments,
            min_overlap_ratio=min_overlap_ratio,
            required_start_direction=required_start_direction,
            logger=active_logger,
        )
        for center in window_centers:
            center.zs_id = next_id
            next_id += 1
            confirmed.append(center)
    return confirmed
