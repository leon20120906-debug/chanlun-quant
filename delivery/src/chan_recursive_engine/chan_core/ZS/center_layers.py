from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from .center_detection import (
    _extend_confirmed_zs,
    _normalize_required_direction,
    _normalize_segments,
    _scan_candidate_confirmation,
    detect_triplet_zs,
)
from .center_engine import (
    DEFAULT_MIN_CONFIRM_SEGMENTS,
    DEFAULT_MIN_OVERLAP_RATIO,
    LOGGER,
)
from .center_models import CenterZSRecord, SegmentView


def _build_zs_layers_normalized(
    normalized: Sequence[SegmentView],
    *,
    start_pos: int,
    include_candidates: bool,
    min_confirm_segments: int,
    min_overlap_ratio: float | None,
    required_start_direction: str | None,
    stop_after_first_confirmed: bool,
    logger: logging.Logger,
) -> dict[str, list[CenterZSRecord]]:
    payload: dict[str, list[CenterZSRecord]] = {"confirmed_zs": []}
    if include_candidates:
        payload["candidate_zs"] = []

    if len(normalized) < 3 or start_pos > len(normalized) - 3:
        logger.info(
            "build_zs_layers: not enough segments to detect center from start_pos=%s (segment_count=%s)",
            start_pos,
            len(normalized),
        )
        return payload

    cursor = max(0, int(start_pos))
    required_direction = _normalize_required_direction(required_start_direction)
    next_candidate_id = 0
    logger.info(
        "build_zs_layers start: segment_count=%s start_pos=%s min_confirm_segments=%s min_overlap_ratio=%s required_start_direction=%s",
        len(normalized),
        cursor,
        min_confirm_segments,
        min_overlap_ratio,
        required_direction,
    )

    while cursor <= len(normalized) - 3:
        if required_direction is not None and normalized[cursor].direction != required_direction:
            logger.debug(
                "skip cursor=%s for required_start_direction=%s (actual=%s)",
                cursor,
                required_direction,
                normalized[cursor].direction,
            )
            cursor += 1
            continue
        candidate = detect_triplet_zs(
            normalized[cursor : cursor + 3],
            zs_id=next_candidate_id,
            min_overlap_ratio=min_overlap_ratio,
            logger=logger,
        )
        if candidate is None:
            cursor += 1
            continue

        candidate.source_start_pos = cursor
        candidate.source_end_pos = cursor + 2
        next_candidate_id += 1
        logger.info(
            "candidate zs[%s] found at pos=%s core=[%.8f, %.8f]",
            candidate.zs_id,
            cursor,
            candidate.zd,
            candidate.zg,
        )

        if candidate.status == "discarded" and candidate.confirm_reason == "failed_overlap_ratio_filter":
            if include_candidates:
                payload["candidate_zs"].append(candidate)
            cursor += 1
            continue

        confirmed, next_pos = _scan_candidate_confirmation(
            normalized,
            candidate,
            start_pos=cursor + 3,
            min_confirm_segments=min_confirm_segments,
            logger=logger,
        )

        if include_candidates:
            payload["candidate_zs"].append(candidate)

        if confirmed is None:
            cursor += 1
            continue

        confirmed.source_start_pos = candidate.source_start_pos
        confirmed.source_end_pos = candidate.source_end_pos
        next_cursor = _extend_confirmed_zs(normalized, confirmed, start_pos=next_pos, logger=logger)
        payload["confirmed_zs"].append(confirmed)

        if stop_after_first_confirmed:
            logger.info("build_zs_layers stop after first confirmed zs[%s]", confirmed.zs_id)
            break

        cursor = int(next_cursor)

    logger.info(
        "build_zs_layers done: confirmed=%s%s",
        len(payload["confirmed_zs"]),
        f", candidate={len(payload['candidate_zs'])}" if include_candidates else "",
    )
    return payload


def build_zs_layers(
    segments: Sequence[Any],
    *,
    include_candidates: bool = False,
    min_confirm_segments: int = DEFAULT_MIN_CONFIRM_SEGMENTS,
    min_overlap_ratio: float | None = DEFAULT_MIN_OVERLAP_RATIO,
    required_start_direction: str | None = None,
    start_pos: int = 0,
    logger: logging.Logger | None = None,
) -> dict[str, list[CenterZSRecord]]:
    active_logger = logger or LOGGER
    normalized = _normalize_segments(segments)
    return _build_zs_layers_normalized(
        normalized,
        start_pos=start_pos,
        include_candidates=include_candidates,
        min_confirm_segments=min_confirm_segments,
        min_overlap_ratio=min_overlap_ratio,
        required_start_direction=required_start_direction,
        stop_after_first_confirmed=False,
        logger=active_logger,
    )


def find_next_zs(
    segments: Sequence[Any],
    start_pos: int = 0,
    *,
    min_confirm_segments: int = DEFAULT_MIN_CONFIRM_SEGMENTS,
    min_overlap_ratio: float | None = DEFAULT_MIN_OVERLAP_RATIO,
    required_start_direction: str | None = None,
    logger: logging.Logger | None = None,
) -> CenterZSRecord | None:
    active_logger = logger or LOGGER
    normalized = _normalize_segments(segments)
    payload = _build_zs_layers_normalized(
        normalized,
        start_pos=max(0, int(start_pos)),
        include_candidates=False,
        min_confirm_segments=min_confirm_segments,
        min_overlap_ratio=min_overlap_ratio,
        required_start_direction=required_start_direction,
        stop_after_first_confirmed=True,
        logger=active_logger,
    )
    return payload["confirmed_zs"][0] if payload["confirmed_zs"] else None


def find_first_zs(
    segments: Sequence[Any],
    *,
    min_confirm_segments: int = DEFAULT_MIN_CONFIRM_SEGMENTS,
    min_overlap_ratio: float | None = DEFAULT_MIN_OVERLAP_RATIO,
    required_start_direction: str | None = None,
    logger: logging.Logger | None = None,
) -> CenterZSRecord | None:
    return find_next_zs(
        segments,
        start_pos=0,
        min_confirm_segments=min_confirm_segments,
        min_overlap_ratio=min_overlap_ratio,
        required_start_direction=required_start_direction,
        logger=logger,
    )


def build_zs_list(
    segments: Sequence[Any],
    *,
    min_confirm_segments: int = DEFAULT_MIN_CONFIRM_SEGMENTS,
    min_overlap_ratio: float | None = DEFAULT_MIN_OVERLAP_RATIO,
    required_start_direction: str | None = None,
    logger: logging.Logger | None = None,
) -> list[CenterZSRecord]:
    payload = build_zs_layers(
        segments,
        include_candidates=False,
        min_confirm_segments=min_confirm_segments,
        min_overlap_ratio=min_overlap_ratio,
        required_start_direction=required_start_direction,
        logger=logger,
    )
    return payload["confirmed_zs"]
