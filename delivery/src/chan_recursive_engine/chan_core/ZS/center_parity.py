from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from .center_detection import _normalize_segments
from .center_engine import LOGGER
from .center_models import (
    ParityGroupExtremeIntervalRecord,
    ParityNonOverlapGroupRecord,
    SegmentView,
)


def _segments_price_overlap(left: SegmentView, right: SegmentView) -> bool:
    overlap_low = max(float(left.low), float(right.low))
    overlap_high = min(float(left.high), float(right.high))
    return overlap_low < overlap_high


def _non_overlap_relation(prev: SegmentView, current: SegmentView) -> str:
    if float(current.low) >= float(prev.high):
        return "up_gap"
    if float(current.high) <= float(prev.low):
        return "down_gap"
    return "non_overlap"


def build_parity_non_overlap_groups(
    segments: Sequence[Any],
    *,
    min_group_segments: int = 2,
    logger: logging.Logger | None = None,
) -> list[ParityNonOverlapGroupRecord]:
    """Group odd/even segment sequences where adjacent same-parity segments do not overlap."""

    active_logger = logger or LOGGER
    normalized = _normalize_segments(segments)
    if not normalized:
        return []

    min_count = max(2, int(min_group_segments))
    result: list[ParityNonOverlapGroupRecord] = []
    next_group_id = 0

    for parity_value, parity_name in ((0, "even"), (1, "odd")):
        parity_segments = [item for item in normalized if int(item.index) % 2 == parity_value]
        if len(parity_segments) < min_count:
            continue

        current_indices: list[int] = [int(parity_segments[0].index)]
        relation_sequence: list[str] = []
        prev = parity_segments[0]

        for segment in parity_segments[1:]:
            if _segments_price_overlap(prev, segment):
                if len(current_indices) >= min_count:
                    result.append(
                        ParityNonOverlapGroupRecord(
                            group_id=next_group_id,
                            parity=parity_name,
                            start_seg_index=int(current_indices[0]),
                            end_seg_index=int(current_indices[-1]),
                            segment_indices=list(current_indices),
                            segment_count=len(current_indices),
                            relation_sequence=list(relation_sequence),
                        )
                    )
                    next_group_id += 1
                current_indices = [int(segment.index)]
                relation_sequence = []
                prev = segment
                continue

            relation_sequence.append(_non_overlap_relation(prev, segment))
            current_indices.append(int(segment.index))
            prev = segment

        if len(current_indices) >= min_count:
            result.append(
                ParityNonOverlapGroupRecord(
                    group_id=next_group_id,
                    parity=parity_name,
                    start_seg_index=int(current_indices[0]),
                    end_seg_index=int(current_indices[-1]),
                    segment_indices=list(current_indices),
                    segment_count=len(current_indices),
                    relation_sequence=list(relation_sequence),
                )
            )
            next_group_id += 1

    active_logger.info(
        "build_parity_non_overlap_groups: groups=%s min_group_segments=%s",
        len(result),
        min_count,
    )
    return result


def _edge_extreme_on_peer(current: SegmentView, peer: SegmentView) -> bool:
    direction = str(current.direction or "").strip().lower()
    if direction == "up":
        return float(peer.high) > float(current.high)
    if direction == "down":
        return float(peer.low) < float(current.low)
    return False


def adjust_parity_non_overlap_groups(
    groups: Sequence[ParityNonOverlapGroupRecord],
    segments: Sequence[Any],
    *,
    min_group_segments: int = 1,
    logger: logging.Logger | None = None,
) -> list[ParityNonOverlapGroupRecord]:
    """Adjust parity non-overlap groups by edge-extreme rule.

    Rule:
    - compare first segment with previous same-parity segment.
      - always include first-1 opposite segment.
      - if current holds extreme => remove first segment from group.
    - compare last segment with next same-parity segment.
      - if peer holds extreme => include last+1 opposite segment.
      - if current holds extreme => include last-1 opposite segment and remove last segment.
    """

    active_logger = logger or LOGGER
    normalized = _normalize_segments(segments)
    if not normalized:
        return []
    by_index = {int(item.index): item for item in normalized}
    min_count = max(1, int(min_group_segments))

    adjusted: list[ParityNonOverlapGroupRecord] = []
    next_group_id = 0
    for group in groups:
        indices = sorted({int(item) for item in group.segment_indices})
        if not indices:
            continue

        original_first = int(indices[0])
        first_seg = by_index.get(original_first)
        prev_same = by_index.get(original_first - 2)
        if first_seg is not None and prev_same is not None:
            opposite_idx = original_first - 1
            if opposite_idx in by_index:
                indices.append(int(opposite_idx))
            if not _edge_extreme_on_peer(first_seg, prev_same):
                if original_first in indices:
                    indices.remove(original_first)
            indices = sorted(set(indices))

        if not indices:
            continue

        original_last = int(indices[-1])
        last_seg = by_index.get(original_last)
        next_same = by_index.get(original_last + 2)
        if last_seg is not None and next_same is not None:
            if _edge_extreme_on_peer(last_seg, next_same):
                opposite_idx = original_last + 1
                if opposite_idx in by_index:
                    indices.append(int(opposite_idx))
            else:
                opposite_idx = original_last - 1
                if opposite_idx in by_index:
                    indices.append(int(opposite_idx))
                if original_last in indices:
                    indices.remove(original_last)
            indices = sorted(set(indices))

        if len(indices) < min_count:
            continue

        relation_sequence: list[str] = []
        for left_idx, right_idx in zip(indices, indices[1:]):
            left_seg = by_index.get(int(left_idx))
            right_seg = by_index.get(int(right_idx))
            if left_seg is None or right_seg is None:
                continue
            relation_sequence.append(_non_overlap_relation(left_seg, right_seg))

        adjusted.append(
            ParityNonOverlapGroupRecord(
                group_id=next_group_id,
                parity=str(group.parity),
                start_seg_index=int(indices[0]),
                end_seg_index=int(indices[-1]),
                segment_indices=[int(item) for item in indices],
                segment_count=len(indices),
                relation_sequence=relation_sequence,
            )
        )
        next_group_id += 1

    active_logger.info(
        "adjust_parity_non_overlap_groups: raw=%s adjusted=%s min_group_segments=%s",
        len(groups),
        len(adjusted),
        min_count,
    )
    return adjusted


def build_parity_group_extreme_intervals(
    groups: Sequence[ParityNonOverlapGroupRecord],
    segments: Sequence[Any],
    *,
    logger: logging.Logger | None = None,
) -> list[ParityGroupExtremeIntervalRecord]:
    """Extract earliest high/low extreme segment for each group and build interval."""

    active_logger = logger or LOGGER
    normalized = _normalize_segments(segments)
    if not normalized:
        return []
    by_index = {int(item.index): item for item in normalized}

    def _is_close(a: float, b: float, eps: float = 1e-9) -> bool:
        return abs(float(a) - float(b)) <= eps

    def _pick_earliest_with_optional_direction(
        candidates: Sequence[SegmentView],
        preferred_direction: str | None,
    ) -> SegmentView:
        if preferred_direction:
            matched = [
                item
                for item in candidates
                if str(item.direction or "").strip().lower() == str(preferred_direction).strip().lower()
            ]
            if matched:
                return min(matched, key=lambda item: int(item.index))
        return min(candidates, key=lambda item: int(item.index))

    result: list[ParityGroupExtremeIntervalRecord] = []
    for group in groups:
        indices = sorted({int(item) for item in group.segment_indices})
        views = [by_index[idx] for idx in indices if idx in by_index]
        if not views:
            continue

        max_high = max(float(item.high) for item in views)
        min_low = min(float(item.low) for item in views)
        high_candidates = [item for item in views if _is_close(float(item.high), max_high)]
        low_candidates = [item for item in views if _is_close(float(item.low), min_low)]

        earliest_high = min(high_candidates, key=lambda item: int(item.index))
        earliest_low = min(low_candidates, key=lambda item: int(item.index))
        preferred_direction: str | None = None
        if int(earliest_high.index) < int(earliest_low.index):
            preferred_direction = "down"
        elif int(earliest_high.index) > int(earliest_low.index):
            preferred_direction = "up"

        high_seg = _pick_earliest_with_optional_direction(high_candidates, preferred_direction)
        low_seg = _pick_earliest_with_optional_direction(low_candidates, preferred_direction)

        interval_start = min(int(high_seg.index), int(low_seg.index))
        interval_end = max(int(high_seg.index), int(low_seg.index))
        interval_count = int(interval_end - interval_start + 1)

        result.append(
            ParityGroupExtremeIntervalRecord(
                group_id=int(group.group_id),
                parity=str(group.parity),
                high_seg_index=int(high_seg.index),
                low_seg_index=int(low_seg.index),
                high_price=float(high_seg.high),
                low_price=float(low_seg.low),
                interval_start_seg_index=interval_start,
                interval_end_seg_index=interval_end,
                interval_segment_count=interval_count,
                segment_indices=indices,
            )
        )

    active_logger.info("build_parity_group_extreme_intervals: intervals=%s", len(result))
    return result
