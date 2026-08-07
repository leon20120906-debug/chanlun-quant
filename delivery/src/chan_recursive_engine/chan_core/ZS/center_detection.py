from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from .center_engine import (
    DEFAULT_MIN_CONFIRM_SEGMENTS,
    DEFAULT_MIN_OVERLAP_RATIO,
    LOGGER,
)
from .center_models import CenterZSRecord, SegmentView


def _get_field(item: Any, *names: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        for name in names:
            if name in item and item[name] is not None:
                return item[name]
    for name in names:
        if hasattr(item, name):
            value = getattr(item, name)
            if value is not None:
                return value
    return default


def _normalize_direction(value: Any) -> str:
    raw = getattr(value, "name", value)
    text = str(raw or "").strip().lower().replace(" ", "")
    if not text:
        raise ValueError("segment.direction / dir is required")
    text = text.split(".")[-1]
    if text in {"up", "down"}:
        return text
    raise ValueError(f"unsupported segment direction: {value!r}")


def _normalize_segment(item: Any) -> SegmentView:
    if isinstance(item, SegmentView):
        return item

    index = int(_get_field(item, "index", "idx"))
    start_time = _get_field(item, "start_time", "t1")
    end_time = _get_field(item, "end_time", "t2")
    start_price = float(_get_field(item, "start_price", "p1"))
    end_price = float(_get_field(item, "end_price", "p2"))
    high = float(_get_field(item, "high"))
    low = float(_get_field(item, "low"))
    direction = _normalize_direction(_get_field(item, "direction", "dir"))

    if high < low:
        LOGGER.warning("segment[%s] high < low, swap values for overlap calculation", index)
        high, low = low, high

    return SegmentView(
        index=index,
        start_time=start_time,
        end_time=end_time,
        start_price=start_price,
        end_price=end_price,
        high=high,
        low=low,
        direction=direction,
    )


def _normalize_segments(segments: Sequence[Any]) -> list[SegmentView]:
    return [_normalize_segment(segment) for segment in list(segments)]


def _normalize_required_direction(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text not in {"up", "down"}:
        raise ValueError(f"required_start_direction must be 'up' or 'down', got {value!r}")
    return text


def _effective_min_confirm_segments(value: int) -> int:
    parsed = int(value)
    if parsed < DEFAULT_MIN_CONFIRM_SEGMENTS:
        LOGGER.warning(
            "min_confirm_segments=%s is below %s, fallback to %s",
            parsed,
            DEFAULT_MIN_CONFIRM_SEGMENTS,
            DEFAULT_MIN_CONFIRM_SEGMENTS,
        )
        return DEFAULT_MIN_CONFIRM_SEGMENTS
    return parsed


def _calc_overlap_ratio(items: Sequence[SegmentView], overlap_low: float, overlap_high: float) -> float:
    overlap_width = overlap_high - overlap_low
    total_high = max(segment.high for segment in items)
    total_low = min(segment.low for segment in items)
    total_range = total_high - total_low
    if total_range <= 0:
        return 0.0
    return overlap_width / total_range


def detect_triplet_zs(
    triplet: Sequence[Any],
    *,
    zs_id: int = 0,
    min_overlap_ratio: float | None = DEFAULT_MIN_OVERLAP_RATIO,
    logger: logging.Logger | None = None,
) -> CenterZSRecord | None:
    """Detect candidate center from exactly 3 consecutive segments."""

    active_logger = logger or LOGGER
    items = _normalize_segments(triplet)
    if len(items) != 3:
        raise ValueError(f"detect_triplet_zs expects exactly 3 segments, got {len(items)}")

    overlap_low = max(segment.low for segment in items)
    overlap_high = min(segment.high for segment in items)
    segment_indexes = [segment.index for segment in items]

    if overlap_low >= overlap_high:
        active_logger.debug(
            "triplet %s has no overlap: overlap_low=%.8f overlap_high=%.8f",
            segment_indexes,
            overlap_low,
            overlap_high,
        )
        return None

    overlap_ratio = _calc_overlap_ratio(items, overlap_low, overlap_high)
    candidate = CenterZSRecord(
        zs_id=zs_id,
        kind="candidate",
        start_seg_index=items[0].index,
        end_seg_index=items[-1].index,
        core_start_seg_index=items[0].index,
        core_end_seg_index=items[-1].index,
        zg=overlap_high,
        zd=overlap_low,
        gg=max(segment.high for segment in items),
        dd=min(segment.low for segment in items),
        segment_count=3,
        status="candidate",
        confirm_reason=None,
        source_start_pos=0,
        source_end_pos=2,
        overlap_ratio=overlap_ratio,
    )

    if min_overlap_ratio is not None:
        ratio_threshold = float(min_overlap_ratio)
        if overlap_ratio < ratio_threshold:
            candidate.status = "discarded"
            candidate.confirm_reason = "failed_overlap_ratio_filter"
            active_logger.info(
                "candidate zs[%s] rejected by overlap ratio: ratio=%.6f threshold=%.6f triplet=%s",
                candidate.zs_id,
                overlap_ratio,
                ratio_threshold,
                segment_indexes,
            )
        else:
            candidate.confirm_reason = "passed_overlap_ratio_filter"

    active_logger.debug(
        "triplet %s forms candidate zs[%s] core=[%.8f, %.8f] ratio=%.6f status=%s",
        segment_indexes,
        candidate.zs_id,
        candidate.zd,
        candidate.zg,
        overlap_ratio,
        candidate.status,
    )
    return candidate


def segment_in_zs(segment: Any, zs: CenterZSRecord) -> bool:
    """Strict overlap with fixed core zone [zd, zg]."""

    view = _normalize_segment(segment)
    return view.high > zs.zd and view.low < zs.zg


def detect_leave_direction(segment: Any, zs: CenterZSRecord) -> str | None:
    """Strict center leave detection."""

    view = _normalize_segment(segment)
    if view.low > zs.zg:
        return "up"
    if view.high < zs.zd:
        return "down"
    return None


def _candidate_to_confirmed(candidate: CenterZSRecord) -> CenterZSRecord:
    return replace(
        candidate,
        kind="confirmed",
        status="open",
        confirm_reason="reentered_core_zone",
    )


def _scan_candidate_confirmation(
    segments: Sequence[SegmentView],
    candidate: CenterZSRecord,
    *,
    start_pos: int,
    min_confirm_segments: int,
    logger: logging.Logger,
) -> tuple[CenterZSRecord | None, int]:
    required_reentries = max(1, _effective_min_confirm_segments(min_confirm_segments) - 3)
    reentry_count = 0
    pos = max(start_pos, candidate.source_end_pos + 1)

    while pos < len(segments):
        segment = segments[pos]
        if segment_in_zs(segment, candidate):
            reentry_count += 1
            candidate.end_seg_index = segment.index
            candidate.segment_count += 1
            candidate.gg = max(candidate.gg, segment.high)
            candidate.dd = min(candidate.dd, segment.low)
            candidate.source_end_pos = pos
            logger.info(
                "candidate zs[%s] reentered by segment[%s] (%s/%s)",
                candidate.zs_id,
                segment.index,
                reentry_count,
                required_reentries,
            )
            if reentry_count >= required_reentries:
                candidate.status = "confirmed"
                candidate.confirm_seg_index = segment.index
                candidate.confirm_reason = "reentered_core_zone"
                confirmed = _candidate_to_confirmed(candidate)
                logger.info(
                    "candidate zs[%s] upgraded to confirmed by segment[%s]",
                    candidate.zs_id,
                    segment.index,
                )
                return confirmed, pos + 1
            pos += 1
            continue

        leave_direction = detect_leave_direction(segment, candidate)
        if leave_direction is not None:
            candidate.status = "discarded"
            candidate.leave_seg_index = segment.index
            candidate.leave_direction = leave_direction
            candidate.confirm_reason = "left_without_reentry"
            logger.info(
                "candidate zs[%s] discarded: leave segment[%s] direction=%s before confirmation",
                candidate.zs_id,
                segment.index,
                leave_direction,
            )
            return None, pos + 1

        logger.debug(
            "segment[%s] neither reenters nor leaves candidate zs[%s], keep scanning",
            segment.index,
            candidate.zs_id,
        )
        pos += 1

    if candidate.status == "candidate":
        candidate.status = "discarded"
        candidate.confirm_reason = "no_reentry_before_end"
        logger.info("candidate zs[%s] discarded: no reentry before end", candidate.zs_id)
    return None, len(segments)


def _extend_confirmed_zs(
    segments: Sequence[SegmentView],
    zs: CenterZSRecord,
    *,
    start_pos: int,
    logger: logging.Logger,
) -> int:
    pos = max(start_pos, zs.source_end_pos + 1)
    while pos < len(segments):
        segment = segments[pos]
        if segment_in_zs(segment, zs):
            zs.end_seg_index = segment.index
            zs.segment_count += 1
            zs.gg = max(zs.gg, segment.high)
            zs.dd = min(zs.dd, segment.low)
            zs.source_end_pos = pos
            logger.info(
                "confirmed zs[%s] extended by segment[%s]: count=%s gg=%.8f dd=%.8f",
                zs.zs_id,
                segment.index,
                zs.segment_count,
                zs.gg,
                zs.dd,
            )
            pos += 1
            continue

        leave_direction = detect_leave_direction(segment, zs)
        if leave_direction is not None:
            zs.status = "closed"
            zs.leave_seg_index = segment.index
            zs.leave_direction = leave_direction
            logger.info(
                "confirmed zs[%s] closed by segment[%s], direction=%s",
                zs.zs_id,
                segment.index,
                leave_direction,
            )
            return pos + 1

        logger.debug(
            "segment[%s] touches boundary of confirmed zs[%s], keep scanning",
            segment.index,
            zs.zs_id,
        )
        pos += 1

    logger.info("confirmed zs[%s] remains open at end of input", zs.zs_id)
    return pos
