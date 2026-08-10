from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from .l0_same_level_partition_solver import (
    PartitionRuleProfile,
    solve_partition_window,
)

STRUCTURE_CENTER = "center"
STRUCTURE_EXPANSION = "expansion"
STRUCTURE_CONNECTOR = "connector"
RELATION_UP_NON_OVERLAP = "up_non_overlap"
RELATION_DOWN_NON_OVERLAP = "down_non_overlap"
RELATION_OVERLAP_OR_EXPANSION = "overlap_or_expansion"

def _ordered_segments(source_segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for fallback_idx, item in enumerate(source_segments, start=1):
        row = dict(item)
        row["idx"] = int(row.get("idx", fallback_idx))
        rows.append(row)
    return sorted(rows, key=lambda item: int(item["idx"]))


def _seg_high(segment: Mapping[str, Any]) -> float:
    if segment.get("high") is not None:
        return float(segment["high"])
    return max(float(segment.get("p1", 0.0)), float(segment.get("p2", 0.0)))


def _seg_low(segment: Mapping[str, Any]) -> float:
    if segment.get("low") is not None:
        return float(segment["low"])
    return min(float(segment.get("p1", 0.0)), float(segment.get("p2", 0.0)))


def _overlap_bounds(segments: Sequence[Mapping[str, Any]]) -> tuple[float, float] | None:
    if len(segments) < 3:
        return None
    zd = max(_seg_low(seg) for seg in segments)
    zg = min(_seg_high(seg) for seg in segments)
    if zd <= zg:
        return float(zd), float(zg)
    return None


def _segment_overlaps_interval(segment: Mapping[str, Any], *, zd: float, zg: float) -> bool:
    return _seg_low(segment) <= float(zg) and _seg_high(segment) >= float(zd)


def _segment_external_side(segment: Mapping[str, Any], *, zd: float, zg: float) -> str | None:
    if _seg_low(segment) > float(zg):
        return "up"
    if _seg_high(segment) < float(zd):
        return "down"
    return None


def _find_center_candidate(
    ordered: Sequence[Mapping[str, Any]],
    start_pos: int,
) -> dict[str, Any] | None:
    for pos in range(max(0, int(start_pos)), len(ordered) - 2):
        window = list(ordered[pos : pos + 3])
        bounds = _overlap_bounds(window)
        if bounds is None:
            continue
        zd, zg = bounds
        return {
            "start_pos": int(pos),
            "end_pos": int(pos + 2),
            "start_seg_idx": int(window[0]["idx"]),
            "end_seg_idx": int(window[-1]["idx"]),
            "core_segment_indices": [int(seg["idx"]) for seg in window],
            "zd": float(zd),
            "zg": float(zg),
        }
    return None


def _find_external_takeover_candidate(
    ordered: Sequence[Mapping[str, Any]],
    start_pos: int,
    *,
    old_zd: float,
    old_zg: float,
) -> dict[str, Any] | None:
    for pos in range(max(0, int(start_pos)), len(ordered) - 2):
        window = list(ordered[pos : pos + 3])
        bounds = _overlap_bounds(window)
        if bounds is None:
            continue
        zd, zg = bounds
        if zd > old_zg:
            side = "up"
        elif zg < old_zd:
            side = "down"
        else:
            continue
        if all(_segment_external_side(seg, zd=old_zd, zg=old_zg) == side for seg in window):
            return {
                "start_pos": int(pos),
                "end_pos": int(pos + 2),
                "start_seg_idx": int(window[0]["idx"]),
                "end_seg_idx": int(window[-1]["idx"]),
                "core_segment_indices": [int(seg["idx"]) for seg in window],
                "zd": float(zd),
                "zg": float(zg),
                "side": side,
            }
    return None


def _has_confirming_external_center(
    ordered: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
    *,
    side: str,
) -> bool:
    confirmation = _find_external_takeover_candidate(
        ordered,
        int(candidate["end_pos"]) + 1,
        old_zd=float(candidate["zd"]),
        old_zg=float(candidate["zg"]),
    )
    return confirmation is not None and str(confirmation.get("side") or "") == str(side)


def _third_bsp_type(segment: Mapping[str, Any]) -> str | None:
    raw_values: list[Any] = []
    for key in ("bsp_type", "setup_type", "expected_bsp_type"):
        if segment.get(key) is not None:
            raw_values.append(segment.get(key))
    for key in ("bsp_types", "bsp_type_set"):
        value = segment.get(key)
        if isinstance(value, (list, tuple, set)):
            raw_values.extend(value)
    for value in raw_values:
        text = str(value or "").strip()
        if text in {"third_buy", "third_sell"}:
            return text
    return None


def _make_center(
    *,
    center_id: int,
    candidate: Mapping[str, Any],
    movement_id: int,
    inherited_from_center_id: int | None = None,
) -> dict[str, Any]:
    return {
        "center_id": int(center_id),
        "movement_id": int(movement_id),
        "zd": float(candidate["zd"]),
        "zg": float(candidate["zg"]),
        "core_start_seg_idx": int(candidate["start_seg_idx"]),
        "core_end_seg_idx": int(candidate["end_seg_idx"]),
        "core_segment_indices": [int(v) for v in candidate["core_segment_indices"]],
        "start_seg_idx": int(candidate["start_seg_idx"]),
        "end_seg_idx": int(candidate["end_seg_idx"]),
        "segment_indices": [int(v) for v in candidate["core_segment_indices"]],
        "segment_count": 3,
        "upgrade_trigger_idx": None,
        "inherited_from_center_id": inherited_from_center_id,
        "rule": "fixed_three_segment_overlap_center",
    }


def _make_center_detector_annotation(segment: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "idx": int(segment["idx"]),
        "begin_idx": int(segment.get("begin_idx", segment["idx"])),
        "end_idx": int(segment.get("end_idx", segment["idx"])),
        "t1": str(segment.get("t1") or ""),
        "t2": str(segment.get("t2") or ""),
        "p1": float(segment.get("p1", 0.0)),
        "p2": float(segment.get("p2", 0.0)),
        "high": _seg_high(segment),
        "low": _seg_low(segment),
        "dir": str(segment.get("dir") or ""),
        "center_id": None,
        "center_role": "none",
        "reason": "no_center",
    }


def _center_candidate_at(
    ordered: Sequence[Mapping[str, Any]],
    start_pos: int,
    *,
    core_segment_count: int = 3,
) -> dict[str, Any] | None:
    pos = int(start_pos)
    count = max(3, int(core_segment_count))
    if pos < 0 or pos > len(ordered) - count:
        return None
    window = list(ordered[pos : pos + count])
    bounds = _overlap_bounds(window)
    if bounds is None:
        return None
    zd, zg = bounds
    return {
        "start_pos": pos,
        "end_pos": pos + count - 1,
        "start_seg_idx": int(window[0]["idx"]),
        "end_seg_idx": int(window[-1]["idx"]),
        "core_segment_indices": [int(seg["idx"]) for seg in window],
        "zd": float(zd),
        "zg": float(zg),
    }


def _find_detector_center_candidate(
    ordered: Sequence[Mapping[str, Any]],
    start_pos: int,
    *,
    core_segment_count: int,
) -> dict[str, Any] | None:
    for pos in range(max(0, int(start_pos)), len(ordered) - max(3, int(core_segment_count)) + 1):
        candidate = _center_candidate_at(ordered, pos, core_segment_count=core_segment_count)
        if candidate is not None:
            return candidate
    return None


def _detected_center_from_candidate(
    *,
    center_id: int,
    candidate: Mapping[str, Any],
    previous_center: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if previous_center is None:
        relation = "none"
        direction = "none"
    else:
        relation = _classify_center_relation(previous_center, candidate)
        if relation == RELATION_UP_NON_OVERLAP:
            direction = "up"
        elif relation == RELATION_DOWN_NON_OVERLAP:
            direction = "down"
        else:
            direction = "overlap"
    return {
        "center_id": int(center_id),
        "zd": float(candidate["zd"]),
        "zg": float(candidate["zg"]),
        "range_low": float(candidate.get("range_low", candidate["zd"])),
        "range_high": float(candidate.get("range_high", candidate["zg"])),
        "core_start_seg_idx": int(candidate["start_seg_idx"]),
        "core_end_seg_idx": int(candidate["end_seg_idx"]),
        "core_segment_indices": [int(value) for value in candidate["core_segment_indices"]],
        "start_seg_idx": int(candidate["start_seg_idx"]),
        "end_seg_idx": int(candidate["end_seg_idx"]),
        "segment_indices": [int(value) for value in candidate["core_segment_indices"]],
        "inside_segment_indices": [],
        "expand_segment_indices": [],
        "leave_segment_indices": [],
        "extension_candidate_core_segment_indices": [],
        "extension_candidate_count": 0,
        "center_type": "candidate",
        "merge_type": "new_center",
        "segment_count": int(len(candidate["core_segment_indices"])),
        "direction_from_previous": direction,
        "relation_to_previous": relation,
        "rule": "first_n_consecutive_l0_segments_with_common_overlap",
    }


def _candidate_price_range(
    ordered: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
) -> tuple[float, float]:
    rows = ordered[int(candidate["start_pos"]) : int(candidate["end_pos"]) + 1]
    return min(_seg_low(row) for row in rows), max(_seg_high(row) for row in rows)


def _price_ranges_overlap(
    *,
    left_low: float,
    left_high: float,
    right_low: float,
    right_high: float,
) -> bool:
    return float(left_low) <= float(right_high) and float(right_low) <= float(left_high)


def _record_extension_candidate(center: dict[str, Any], candidate: Mapping[str, Any]) -> None:
    core_indices = [int(value) for value in candidate.get("core_segment_indices") or []]
    if not core_indices:
        return
    existing = center.setdefault("extension_candidate_core_segment_indices", [])
    if existing:
        return
    if core_indices in existing:
        return
    existing.append(core_indices)
    center["extension_candidate_count"] = int(len(existing))


def _finalize_detected_center_type(center: dict[str, Any]) -> None:
    if center.get("expand_segment_indices"):
        center["center_type"] = "expansion"
    elif int(center.get("extension_candidate_count") or 0) > 0:
        center["center_type"] = "extension"
    elif center.get("leave_segment_indices"):
        center["center_type"] = "candidate"
    else:
        center["center_type"] = "independent_center"


def _mark_center_detector_segment(
    annotations: list[dict[str, Any]],
    idx_to_pos: Mapping[int, int],
    *,
    segment_idx: int,
    center_id: int,
    role: str,
    reason: str,
) -> None:
    pos = idx_to_pos.get(int(segment_idx))
    if pos is None:
        return
    annotations[pos].update(
        {
            "center_id": int(center_id),
            "center_role": str(role),
            "reason": str(reason),
        }
    )


def _center_detector_role(segment: Mapping[str, Any], *, center: Mapping[str, Any]) -> tuple[str, str]:
    if _segment_overlaps_interval(segment, zd=float(center["zd"]), zg=float(center["zg"])):
        if _seg_high(segment) > float(center["zg"]) or _seg_low(segment) < float(center["zd"]):
            return "expand", "overlaps_fixed_center_and_expands_range"
        return "inside", "inside_fixed_center_interval"
    return "leave", "outside_fixed_center_interval_without_new_independent_center"


def detect_all_l0_center_candidates(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "",
    core_segment_count: int = 4,
) -> dict[str, Any]:
    """Return every overlapping consecutive N-segment window without merging."""
    ordered = _ordered_segments(source_segments)
    window_size = max(3, int(core_segment_count))
    annotations = [
        {
            **_make_center_detector_annotation(segment),
            "center_candidate_ids": [],
        }
        for segment in ordered
    ]
    centers: list[dict[str, Any]] = []

    for start_pos in range(max(0, len(ordered) - window_size + 1)):
        window = ordered[start_pos : start_pos + window_size]
        bounds = _overlap_bounds(window)
        if bounds is None:
            continue

        zd, zg = bounds
        center_id = len(centers)
        segment_indices = [int(segment["idx"]) for segment in window]
        centers.append(
            {
                "center_id": int(center_id),
                "start_pos": int(start_pos),
                "end_pos": int(start_pos + window_size - 1),
                "start_seg_idx": int(segment_indices[0]),
                "end_seg_idx": int(segment_indices[-1]),
                "segment_indices": segment_indices,
                "zd": float(zd),
                "zg": float(zg),
                "range_low": float(min(_seg_low(segment) for segment in window)),
                "range_high": float(max(_seg_high(segment) for segment in window)),
                "segment_count": int(window_size),
                "rule": "every_consecutive_n_l0_segments_with_common_overlap",
            }
        )
        for pos in range(start_pos, start_pos + window_size):
            annotations[pos]["center_candidate_ids"].append(int(center_id))

    return {
        "schema_version": "l0_raw_centers_v1",
        "symbol": str(symbol),
        "base_level": str(base_level).upper(),
        "rules": {
            "center_rule": "every_consecutive_n_l0_segments_with_common_overlap",
            "core_segment_count": int(window_size),
            "merge": "none",
            "deduplicate": False,
            "scan_order": "oldest_to_newest_sliding_window",
        },
        "segment_count": int(len(ordered)),
        "center_count": int(len(centers)),
        "centers": centers,
        "segments": annotations,
    }


def detect_non_overlapping_l0_centers(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "",
    core_segment_count: int = 4,
) -> dict[str, Any]:
    """Detect centers statefully so one oscillation phase produces only one center."""
    ordered = _ordered_segments(source_segments)
    window_size = max(3, int(core_segment_count))
    annotations = [_make_center_detector_annotation(segment) for segment in ordered]
    centers: list[dict[str, Any]] = []
    cursor = 0

    while cursor <= len(ordered) - window_size:
        candidate: dict[str, Any] | None = None
        for start_pos in range(cursor, len(ordered) - window_size + 1):
            window = ordered[start_pos : start_pos + window_size]
            bounds = _overlap_bounds(window)
            if bounds is None:
                continue
            zd, zg = bounds
            candidate = {
                "start_pos": int(start_pos),
                "core_end_pos": int(start_pos + window_size - 1),
                "zd": float(zd),
                "zg": float(zg),
            }
            break
        if candidate is None:
            break

        start_pos = int(candidate["start_pos"])
        core_end_pos = int(candidate["core_end_pos"])
        zd = float(candidate["zd"])
        zg = float(candidate["zg"])
        end_pos = core_end_pos
        while end_pos + 1 < len(ordered) and _segment_overlaps_interval(
            ordered[end_pos + 1],
            zd=zd,
            zg=zg,
        ):
            end_pos += 1

        core_segments = ordered[start_pos : core_end_pos + 1]
        extension_segments = ordered[core_end_pos + 1 : end_pos + 1]
        member_segments = ordered[start_pos : end_pos + 1]
        center_id = len(centers)
        center = {
            "center_id": int(center_id),
            "start_pos": int(start_pos),
            "end_pos": int(end_pos),
            "core_start_seg_idx": int(core_segments[0]["idx"]),
            "core_end_seg_idx": int(core_segments[-1]["idx"]),
            "core_segment_indices": [int(segment["idx"]) for segment in core_segments],
            "extension_segment_indices": [int(segment["idx"]) for segment in extension_segments],
            "start_seg_idx": int(member_segments[0]["idx"]),
            "end_seg_idx": int(member_segments[-1]["idx"]),
            "segment_indices": [int(segment["idx"]) for segment in member_segments],
            "segment_count": int(len(member_segments)),
            "zd": float(zd),
            "zg": float(zg),
            "range_low": float(min(_seg_low(segment) for segment in member_segments)),
            "range_high": float(max(_seg_high(segment) for segment in member_segments)),
            "leave_pos": int(end_pos + 1) if end_pos + 1 < len(ordered) else None,
            "leave_seg_idx": int(ordered[end_pos + 1]["idx"]) if end_pos + 1 < len(ordered) else None,
            "rule": "first_n_segment_core_then_extend_while_each_next_segment_overlaps_fixed_zd_zg",
        }
        centers.append(center)
        for pos in range(start_pos, core_end_pos + 1):
            annotations[pos].update(
                center_id=int(center_id),
                center_role="core",
                reason="stateful_non_overlapping_center_core",
            )
        for pos in range(core_end_pos + 1, end_pos + 1):
            annotations[pos].update(
                center_id=int(center_id),
                center_role="oscillation",
                reason="overlaps_fixed_center_interval",
            )

        # The first non-overlapping segment belongs to neither center. It becomes
        # the earliest possible starting segment when searching for the next core.
        cursor = end_pos + 1

    return {
        "schema_version": "l0_non_overlapping_centers_v1",
        "symbol": str(symbol),
        "base_level": str(base_level).upper(),
        "rules": {
            "center_core_rule": "first_n_consecutive_l0_segments_with_common_overlap",
            "core_segment_count": int(window_size),
            "zd_zg_rule": "fixed_after_core",
            "extension": "each_next_segment_must_overlap_fixed_zd_zg",
            "end": "first_segment_not_overlapping_fixed_zd_zg_is_not_a_center_member",
            "next_scan": "restart_from_first_non_overlapping_segment",
            "segment_membership": "at_most_one_center",
        },
        "segment_count": int(len(ordered)),
        "center_count": int(len(centers)),
        "centers": centers,
        "segments": annotations,
    }


def detect_l0_center_third_bsps(
    source_segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Detect the first post-exit pullback/rebound that does not return to a center."""
    ordered = _ordered_segments(source_segments)
    events: list[dict[str, Any]] = []

    for center in centers:
        segment_indices = [int(value) for value in center.get("segment_indices") or []]
        if int(center.get("segment_count") or 0) != 4 or len(segment_indices) != 4:
            continue
        zd = float(center["zd"])
        zg = float(center["zg"])
        leave_pos: int | None = None
        leave_side: str | None = None
        for pos in range(int(center["end_pos"]) + 1, len(ordered)):
            segment = ordered[pos]
            direction = "up" if float(segment["p2"]) > float(segment["p1"]) else "down"
            endpoint = float(segment["p2"])
            if direction == "up" and endpoint > zg:
                leave_pos, leave_side = pos, "up"
                break
            if direction == "down" and endpoint < zd:
                leave_pos, leave_side = pos, "down"
                break
        if leave_pos is None or leave_side is None:
            continue

        for pos in range(leave_pos + 1, len(ordered)):
            segment = ordered[pos]
            direction = "up" if float(segment["p2"]) > float(segment["p1"]) else "down"
            expected_direction = "down" if leave_side == "up" else "up"
            if direction != expected_direction:
                continue

            if leave_side == "up" and _seg_low(segment) > zg:
                bsp_type = "third_buy"
                pivot_price = float(segment["p2"])
            elif leave_side == "down" and _seg_high(segment) < zd:
                bsp_type = "third_sell"
                pivot_price = float(segment["p2"])
            else:
                break
            events.append(
                {
                    "event_id": int(len(events)),
                    "event_type": "third_bsp",
                    "bsp_type": bsp_type,
                    "center_id": int(center["center_id"]),
                    "center_zd": zd,
                    "center_zg": zg,
                    "leave_seg_idx": int(ordered[leave_pos]["idx"]),
                    "pivot_seg_idx": int(segment["idx"]),
                    "pivot_pos": int(pos),
                    "pivot_endpoint_pos": int(pos + 1),
                    "pivot_price": float(pivot_price),
                    "rule": "first_post_exit_pullback_or_rebound_must_not_return_to_center",
                }
            )
            break

    return events


def classify_l0_center_midpoint_trends(
    centers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Split exact four-segment centers into monotonic midpoint up/down runs."""
    ordered = sorted(
        (
            dict(center)
            for center in centers
            if int(center.get("segment_count") or 0) == 4
            and len(center.get("segment_indices") or []) == 4
        ),
        key=lambda center: (int(center["start_pos"]), int(center["center_id"])),
    )
    for center in ordered:
        center["midpoint_price"] = (float(center["zd"]) + float(center["zg"])) / 2.0

    trends: list[dict[str, Any]] = []

    def append_trend(start_pos: int, end_pos: int, direction: str) -> None:
        rows = ordered[start_pos : end_pos + 1]
        midpoints = [float(row["midpoint_price"]) for row in rows]
        trends.append(
            {
                "trend_id": int(len(trends)),
                "direction": str(direction),
                "start_center_id": int(rows[0]["center_id"]),
                "end_center_id": int(rows[-1]["center_id"]),
                "center_ids": [int(row["center_id"]) for row in rows],
                "start_center_pos": int(start_pos),
                "end_center_pos": int(end_pos),
                "start_seg_idx": int(rows[0]["start_seg_idx"]),
                "end_seg_idx": int(rows[-1]["end_seg_idx"]),
                "start_midpoint_price": float(midpoints[0]),
                "end_midpoint_price": float(midpoints[-1]),
                "midpoint_low": float(min(midpoints)),
                "midpoint_high": float(max(midpoints)),
                "center_count": int(len(rows)),
                "rule": "continuous_center_midpoint_increase_or_decrease",
            }
        )

    run_start = 0
    current_direction: str | None = None
    for pos in range(1, len(ordered)):
        previous_midpoint = float(ordered[pos - 1]["midpoint_price"])
        current_midpoint = float(ordered[pos]["midpoint_price"])
        direction = "up" if current_midpoint > previous_midpoint else "down" if current_midpoint < previous_midpoint else None
        if direction is None:
            continue
        if current_direction is None:
            current_direction = direction
            continue
        if direction == current_direction:
            continue
        append_trend(run_start, pos - 1, current_direction)
        run_start = pos - 1
        current_direction = direction

    if current_direction is not None and ordered:
        append_trend(run_start, len(ordered) - 1, current_direction)

    return {
        "schema_version": "l0_center_midpoint_trends_v1",
        "rules": {
            "center_filter": "only_exactly_four_consecutive_segment_centers",
            "center_order": "start_pos_ascending",
            "midpoint_price": "(zd+zg)/2",
            "direction": "continuous_strict_midpoint_increase_or_decrease",
            "equal_midpoint": "absorbed_into_current_run_without_direction_change",
            "reversal_boundary": "pivot_center_shared_by_adjacent_trends",
        },
        "center_count": int(len(ordered)),
        "trend_count": int(len(trends)),
        "trends": trends,
        "centers": ordered,
    }


def classify_l0_center_interval_trends(
    centers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Split exact four-segment centers by adjacent full ZD/ZG interval relations."""
    ordered = sorted(
        (
            dict(center)
            for center in centers
            if int(center.get("segment_count") or 0) == 4
            and len(center.get("segment_indices") or []) == 4
        ),
        key=lambda center: (int(center["start_pos"]), int(center["center_id"])),
    )
    for center in ordered:
        center["midpoint_price"] = (float(center["zd"]) + float(center["zg"])) / 2.0

    trends: list[dict[str, Any]] = []

    def append_trend(start_pos: int, end_pos: int, direction: str) -> None:
        rows = ordered[start_pos : end_pos + 1]
        midpoints = [float(row["midpoint_price"]) for row in rows]
        trends.append(
            {
                "trend_id": int(len(trends)),
                "direction": str(direction),
                "start_center_id": int(rows[0]["center_id"]),
                "end_center_id": int(rows[-1]["center_id"]),
                "center_ids": [int(row["center_id"]) for row in rows],
                "start_center_pos": int(start_pos),
                "end_center_pos": int(end_pos),
                "start_seg_idx": int(rows[0]["start_seg_idx"]),
                "end_seg_idx": int(rows[-1]["end_seg_idx"]),
                "start_midpoint_price": float(midpoints[0]),
                "end_midpoint_price": float(midpoints[-1]),
                "midpoint_low": float(min(midpoints)),
                "midpoint_high": float(max(midpoints)),
                "center_count": int(len(rows)),
                "rule": "continuous_adjacent_center_zd_zg_non_overlap_direction",
            }
        )

    run_start = 0
    current_direction: str | None = None
    relation_counts = {"up": 0, "down": 0, "overlap": 0}
    for pos in range(1, len(ordered)):
        previous = ordered[pos - 1]
        current = ordered[pos]
        if float(current["zd"]) > float(previous["zg"]):
            direction: str | None = "up"
        elif float(current["zg"]) < float(previous["zd"]):
            direction = "down"
        else:
            direction = None
        relation_counts[direction or "overlap"] += 1
        if direction is None:
            continue
        if current_direction is None:
            current_direction = direction
            continue
        if direction == current_direction:
            continue
        append_trend(run_start, pos - 1, current_direction)
        run_start = pos - 1
        current_direction = direction

    if current_direction is not None and ordered:
        append_trend(run_start, len(ordered) - 1, current_direction)

    return {
        "schema_version": "l0_center_interval_trends_v1",
        "rules": {
            "center_filter": "only_exactly_four_consecutive_segment_centers",
            "center_order": "start_pos_ascending",
            "up": "next_zd_gt_previous_zg",
            "down": "next_zg_lt_previous_zd",
            "overlap_or_containment": "absorbed_into_current_run_without_direction_change",
            "reversal_boundary": "pivot_center_shared_by_adjacent_trends",
        },
        "center_count": int(len(ordered)),
        "relation_counts": relation_counts,
        "trend_count": int(len(trends)),
        "trends": trends,
        "centers": ordered,
    }


def classify_l0_center_fluctuation_trends(
    centers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Split centers by DD-down first, otherwise GG-up boundary movement."""
    ordered = sorted(
        (
            dict(center)
            for center in centers
            if int(center.get("segment_count") or 0) == 4
            and len(center.get("segment_indices") or []) == 4
        ),
        key=lambda center: (int(center["start_pos"]), int(center["center_id"])),
    )
    for center in ordered:
        center["midpoint_price"] = (float(center["zd"]) + float(center["zg"])) / 2.0
        center["dd"] = float(center.get("dd", center.get("range_low", center["zd"])))
        center["gg"] = float(center.get("gg", center.get("range_high", center["zg"])))

    trends: list[dict[str, Any]] = []

    def append_trend(start_pos: int, end_pos: int, direction: str) -> None:
        rows = ordered[start_pos : end_pos + 1]
        midpoints = [float(row["midpoint_price"]) for row in rows]
        trends.append(
            {
                "trend_id": int(len(trends)),
                "direction": str(direction),
                "start_center_id": int(rows[0]["center_id"]),
                "end_center_id": int(rows[-1]["center_id"]),
                "center_ids": [int(row["center_id"]) for row in rows],
                "start_center_pos": int(start_pos),
                "end_center_pos": int(end_pos),
                "start_seg_idx": int(rows[0]["start_seg_idx"]),
                "end_seg_idx": int(rows[-1]["end_seg_idx"]),
                "start_midpoint_price": float(midpoints[0]),
                "end_midpoint_price": float(midpoints[-1]),
                "midpoint_low": float(min(midpoints)),
                "midpoint_high": float(max(midpoints)),
                "center_count": int(len(rows)),
                "rule": "continuous_simultaneous_dd_gg_boundary_movement",
            }
        )

    run_start = 0
    current_direction: str | None = None
    relation_counts = {"up": 0, "down": 0, "neutral": 0}
    for pos in range(1, len(ordered)):
        previous = ordered[pos - 1]
        current = ordered[pos]
        if float(current["dd"]) < float(previous["dd"]):
            direction: str | None = "down"
        elif float(current["gg"]) > float(previous["gg"]):
            direction = "up"
        else:
            direction = None
        relation_counts[direction or "neutral"] += 1
        if direction is None:
            continue
        if current_direction is None:
            current_direction = direction
            continue
        if direction == current_direction:
            continue
        append_trend(run_start, pos - 1, current_direction)
        run_start = pos - 1
        current_direction = direction

    if current_direction is not None and ordered:
        append_trend(run_start, len(ordered) - 1, current_direction)

    return {
        "schema_version": "l0_center_fluctuation_trends_v1",
        "rules": {
            "center_filter": "only_exactly_four_consecutive_segment_centers",
            "center_order": "start_pos_ascending",
            "dd": "full_center_fluctuation_low",
            "gg": "full_center_fluctuation_high",
            "down": "next_dd_lt_previous_dd",
            "up": "otherwise_next_gg_gt_previous_gg",
            "expansion_conflict": "dd_down_has_priority_over_gg_up",
            "neutral": "absorbed_into_current_run_without_direction_change",
            "reversal_boundary": "pivot_center_shared_by_adjacent_trends",
        },
        "center_count": int(len(ordered)),
        "relation_counts": relation_counts,
        "trend_count": int(len(trends)),
        "trends": trends,
        "centers": ordered,
    }


def classify_l0_center_zd_zg_movement_trends(
    centers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Split centers by ZD-down first, otherwise ZG-up boundary movement."""
    ordered = sorted(
        (
            dict(center)
            for center in centers
            if int(center.get("segment_count") or 0) == 4
            and len(center.get("segment_indices") or []) == 4
        ),
        key=lambda center: (int(center["start_pos"]), int(center["center_id"])),
    )
    for center in ordered:
        center["midpoint_price"] = (float(center["zd"]) + float(center["zg"])) / 2.0

    trends: list[dict[str, Any]] = []

    def append_trend(start_pos: int, end_pos: int, direction: str) -> None:
        rows = ordered[start_pos : end_pos + 1]
        midpoints = [float(row["midpoint_price"]) for row in rows]
        trends.append(
            {
                "trend_id": int(len(trends)),
                "direction": str(direction),
                "start_center_id": int(rows[0]["center_id"]),
                "end_center_id": int(rows[-1]["center_id"]),
                "center_ids": [int(row["center_id"]) for row in rows],
                "start_center_pos": int(start_pos),
                "end_center_pos": int(end_pos),
                "start_seg_idx": int(rows[0]["start_seg_idx"]),
                "end_seg_idx": int(rows[-1]["end_seg_idx"]),
                "start_midpoint_price": float(midpoints[0]),
                "end_midpoint_price": float(midpoints[-1]),
                "midpoint_low": float(min(midpoints)),
                "midpoint_high": float(max(midpoints)),
                "center_count": int(len(rows)),
                "rule": "continuous_zd_down_first_otherwise_zg_up",
            }
        )

    run_start = 0
    current_direction: str | None = None
    relation_counts = {"up": 0, "down": 0, "neutral": 0}
    for pos in range(1, len(ordered)):
        previous = ordered[pos - 1]
        current = ordered[pos]
        if float(current["zd"]) < float(previous["zd"]):
            direction: str | None = "down"
        elif float(current["zg"]) > float(previous["zg"]):
            direction = "up"
        else:
            direction = None
        relation_counts[direction or "neutral"] += 1
        if direction is None:
            continue
        if current_direction is None:
            current_direction = direction
            continue
        if direction == current_direction:
            continue
        append_trend(run_start, pos - 1, current_direction)
        run_start = pos - 1
        current_direction = direction

    if current_direction is not None and ordered:
        append_trend(run_start, len(ordered) - 1, current_direction)

    return {
        "schema_version": "l0_center_zd_zg_movement_trends_v1",
        "rules": {
            "center_filter": "only_exactly_four_consecutive_segment_centers",
            "center_order": "start_pos_ascending",
            "down": "next_zd_lt_previous_zd",
            "up": "otherwise_next_zg_gt_previous_zg",
            "expansion_conflict": "zd_down_has_priority_over_zg_up",
            "neutral": "absorbed_into_current_run_without_direction_change",
            "reversal_boundary": "pivot_center_shared_by_adjacent_trends",
        },
        "center_count": int(len(ordered)),
        "relation_counts": relation_counts,
        "trend_count": int(len(trends)),
        "trends": trends,
        "centers": ordered,
    }


def classify_l0_stateful_center_preliminary_trends(
    centers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build preliminary trends from every stateful non-overlapping center."""
    ordered = sorted(
        (dict(center) for center in centers),
        key=lambda center: (int(center["start_pos"]), int(center["center_id"])),
    )
    for center in ordered:
        center["midpoint_price"] = (float(center["zd"]) + float(center["zg"])) / 2.0

    trends: list[dict[str, Any]] = []

    def append_trend(start_pos: int, end_pos: int, direction: str) -> None:
        rows = ordered[start_pos : end_pos + 1]
        midpoints = [float(row["midpoint_price"]) for row in rows]
        trends.append(
            {
                "trend_id": int(len(trends)),
                "direction": str(direction),
                "start_center_id": int(rows[0]["center_id"]),
                "end_center_id": int(rows[-1]["center_id"]),
                "center_ids": [int(row["center_id"]) for row in rows],
                "start_center_pos": int(start_pos),
                "end_center_pos": int(end_pos),
                "start_seg_idx": int(rows[0]["start_seg_idx"]),
                "end_seg_idx": int(rows[-1]["end_seg_idx"]),
                "start_midpoint_price": float(midpoints[0]),
                "end_midpoint_price": float(midpoints[-1]),
                "midpoint_low": float(min(midpoints)),
                "midpoint_high": float(max(midpoints)),
                "center_count": int(len(rows)),
                "rule": "all_stateful_centers_zd_down_first_otherwise_zg_up",
            }
        )

    run_start = 0
    current_direction: str | None = None
    relation_counts = {"up": 0, "down": 0, "neutral": 0}
    relation_audit: list[dict[str, Any]] = []
    for pos in range(1, len(ordered)):
        current = ordered[pos]
        comparison_pos = pos - 1
        skipped_contained_center_ids: list[int] = []
        while comparison_pos > 0:
            previous = ordered[comparison_pos]
            previous_contained_by_current = (
                float(previous["zd"]) >= float(current["zd"])
                and float(previous["zg"]) <= float(current["zg"])
            )
            if not previous_contained_by_current:
                break
            skipped_contained_center_ids.append(int(previous["center_id"]))
            comparison_pos -= 1
        previous = ordered[comparison_pos]
        if float(current["zd"]) < float(previous["zd"]):
            direction: str | None = "down"
        elif float(current["zg"]) > float(previous["zg"]):
            direction = "up"
        else:
            direction = None
        relation_counts[direction or "neutral"] += 1
        relation_audit.append(
            {
                "current_center_id": int(current["center_id"]),
                "comparison_center_id": int(previous["center_id"]),
                "skipped_contained_center_ids": skipped_contained_center_ids,
                "direction": direction or "neutral",
            }
        )
        if direction is None:
            continue
        if current_direction is None:
            current_direction = direction
            continue
        if direction == current_direction:
            continue
        append_trend(run_start, pos - 1, current_direction)
        run_start = pos - 1
        current_direction = direction

    if current_direction is not None and ordered:
        append_trend(run_start, len(ordered) - 1, current_direction)

    return {
        "schema_version": "l0_stateful_center_preliminary_trends_v1",
        "rules": {
            "center_filter": "all_stateful_non_overlapping_centers",
            "center_order": "start_pos_ascending",
            "down": "next_zd_lt_previous_zd",
            "up": "otherwise_next_zg_gt_previous_zg",
            "expansion_conflict": "zd_down_has_priority_over_zg_up",
            "previous_contained_by_next": "skip_contained_previous_for_direction_comparison_but_keep_it_in_trend_members",
            "neutral": "absorbed_into_current_run_without_direction_change",
            "reversal_boundary": "pivot_center_shared_by_adjacent_trends",
        },
        "center_count": int(len(ordered)),
        "relation_counts": relation_counts,
        "relation_audit": relation_audit,
        "trend_count": int(len(trends)),
        "trends": trends,
        "centers": ordered,
    }


def refine_l0_preliminary_trends_with_main_complex_flow(
    source_segments: Sequence[Mapping[str, Any]],
    preliminary_trends: Sequence[Mapping[str, Any]],
    *,
    review_min_segment_count: int = 9,
    max_passes: int = 6,
) -> dict[str, Any]:
    """Run the existing complex-group flow independently inside each frozen parent trend."""
    from .group_box_flow import GroupBoxFlowGroup, inspect_upgrade_review_groups
    from .refinement_core import refine_groups_with_stage1_stage2_recursive

    ordered = _ordered_segments(source_segments)
    seg_by_idx = {int(segment["idx"]): segment for segment in ordered}
    parent_refinements: list[dict[str, Any]] = []

    for source_trend in sorted(
        (dict(trend) for trend in preliminary_trends),
        key=lambda trend: int(trend.get("normalized_trend_id", trend.get("trend_id", 0))),
    ):
        parent_id = int(source_trend.get("normalized_trend_id", source_trend.get("trend_id", 0)))
        start_point_pos = int(source_trend["start_point_pos"])
        end_point_pos = int(source_trend["end_point_pos"])
        parent_segments = [
            segment
            for segment in ordered
            if start_point_pos < int(segment["idx"]) <= end_point_pos
        ]
        parent_segment_indices = [int(segment["idx"]) for segment in parent_segments]
        if not parent_segment_indices:
            continue

        label = f"T{parent_id}"
        group = GroupBoxFlowGroup(
            label=label,
            direction=str(source_trend["direction"]),
            segment_indices=parent_segment_indices,
            source_labels=[label],
        ).finalize(seg_by_idx)
        review = inspect_upgrade_review_groups(
            [group],
            seg_by_idx,
            min_segment_count=max(1, int(review_min_segment_count)),
        )
        recursive = refine_groups_with_stage1_stage2_recursive(
            raw_groups=[group.to_dict()],
            upgrade_review=review,
            source_segments=parent_segments,
            max_passes=max(1, int(max_passes)),
        )
        final_groups = [dict(item) for item in recursive.get("refined_groups_for_l1") or []]
        final_flat = [
            int(segment_idx)
            for child in final_groups
            for segment_idx in child.get("segment_indices") or []
        ]
        exact_parent_coverage = final_flat == parent_segment_indices
        child_quality = [
            {
                "label": str(child.get("label") or ""),
                "start_seg_idx": int(child["start_seg_idx"]),
                "end_seg_idx": int(child["end_seg_idx"]),
                "segment_count": int(child["segment_count"]),
                "at_least_three_segments": int(child["segment_count"]) >= 3,
                "odd_segment_count": int(child["segment_count"]) % 2 == 1,
            }
            for child in final_groups
        ]
        if not exact_parent_coverage:
            final_groups = [
                {
                    **group.to_dict(),
                    "stage2_source_group_label": label,
                    "stage2_case": "parent_coverage_fallback",
                    "stage2_completion_reason": "invalid_child_coverage_fallback_to_frozen_parent",
                    "stage2_block_index": 1,
                    "stage2_block_count": 1,
                    "stage1_decision": "no_split",
                }
            ]

        parent_refinements.append(
            {
                "parent_trend_id": parent_id,
                "parent_direction": str(source_trend["direction"]),
                "parent_start_point_pos": start_point_pos,
                "parent_end_point_pos": end_point_pos,
                "parent_segment_indices": parent_segment_indices,
                "parent_unchanged": True,
                "upgrade_review": review,
                "recursive_result": recursive,
                "final_child_groups": final_groups,
                "final_child_group_count": int(len(final_groups)),
                "exact_parent_coverage": bool(exact_parent_coverage),
                "child_quality": child_quality,
            }
        )

    return {
        "schema_version": "l0_frozen_parent_main_complex_flow_v1",
        "rules": {
            "parent": "existing_preliminary_trends_are_frozen_read_only_containers",
            "candidate": "group_segment_count_gte_review_min_then_detect_distinct_centers",
            "stage1": "existing_complex_group_split_classifier",
            "stage2": "existing_stage2_operations",
            "recursive": "existing_refinement_core_recursive",
            "cross_parent": "forbidden",
            "invalid_child_coverage": "fallback_to_unsplit_frozen_parent",
        },
        "review_min_segment_count": int(review_min_segment_count),
        "max_passes": int(max_passes),
        "parent_trend_count": int(len(parent_refinements)),
        "candidate_parent_count": int(
            sum(bool(row["upgrade_review"].get("review_candidate_group_count")) for row in parent_refinements)
        ),
        "overlap_candidate_parent_count": int(
            sum(bool(row["upgrade_review"].get("overlap_center_group_count")) for row in parent_refinements)
        ),
        "effective_refined_parent_count": int(
            sum(int(row["final_child_group_count"]) > 1 for row in parent_refinements)
        ),
        "invalid_child_coverage_parent_count": int(
            sum(not bool(row["exact_parent_coverage"]) for row in parent_refinements)
        ),
        "short_child_count": int(
            sum(
                not bool(child["at_least_three_segments"])
                for row in parent_refinements
                for child in row["child_quality"]
            )
        ),
        "even_child_count": int(
            sum(
                not bool(child["odd_segment_count"])
                for row in parent_refinements
                for child in row["child_quality"]
            )
        ),
        "parent_refinements": parent_refinements,
        "preliminary_trends": [dict(trend) for trend in preliminary_trends],
        "segments": ordered,
    }


def analyze_l0_preliminary_trend_complexity(
    source_segments: Sequence[Mapping[str, Any]],
    preliminary_trends: Sequence[Mapping[str, Any]],
    *,
    review_min_segment_count: int = 9,
) -> dict[str, Any]:
    """Analyze frozen preliminary trends with the main complex-group rules, without splitting them."""
    from ..analysis.complex_group_split_classifier import classify_complex_group_split
    from .group_box_flow import GroupBoxFlowGroup, inspect_upgrade_review_groups
    from .refinement_stage1 import _build_stage1_features

    ordered = _ordered_segments(source_segments)
    seg_by_idx = {int(segment["idx"]): segment for segment in ordered}
    parent_analyses: list[dict[str, Any]] = []

    for source_trend in sorted(
        (dict(trend) for trend in preliminary_trends),
        key=lambda trend: int(trend.get("normalized_trend_id", trend.get("trend_id", 0))),
    ):
        parent_id = int(source_trend.get("normalized_trend_id", source_trend.get("trend_id", 0)))
        start_point_pos = int(source_trend["start_point_pos"])
        end_point_pos = int(source_trend["end_point_pos"])
        parent_segment_indices = [
            int(segment["idx"])
            for segment in ordered[start_point_pos:end_point_pos]
        ]
        if not parent_segment_indices:
            continue

        label = f"T{parent_id}"
        group = GroupBoxFlowGroup(
            label=label,
            direction=str(source_trend["direction"]),
            segment_indices=parent_segment_indices,
            source_labels=[label],
        ).finalize(seg_by_idx)
        review = inspect_upgrade_review_groups(
            [group],
            seg_by_idx,
            min_segment_count=max(1, int(review_min_segment_count)),
        )
        review_candidates = list(review.get("review_candidates") or [])
        review_item = dict(review_candidates[0]) if review_candidates else None
        features = _build_stage1_features(raw_group=group.to_dict(), review_item=review_item)
        stage1 = classify_complex_group_split(features)

        center_count = int(features["overlap_center_count"])
        max_center_length = int(features["max_overlap_center_length"])
        if center_count == 0:
            analysis_case = "no_center"
        elif max_center_length >= 9:
            analysis_case = "has_center_ge9"
        else:
            analysis_case = "has_center_without_gt9"

        parent_analyses.append(
            {
                "parent_trend_id": parent_id,
                "parent_direction": str(source_trend["direction"]),
                "parent_start_point_pos": start_point_pos,
                "parent_end_point_pos": end_point_pos,
                "parent_segment_indices": parent_segment_indices,
                "parent_segment_count": int(len(parent_segment_indices)),
                "parent_unchanged": True,
                "review_eligible": int(len(parent_segment_indices)) >= int(review_min_segment_count),
                "analysis_case": analysis_case,
                "stage1_prediction": stage1,
                "overlap_center_count": center_count,
                "full_overlap_chain_length": int(features["full_overlap_chain_length"]),
                "max_overlap_center_length": max_center_length,
                "independent_overlap_pair_count": int(features["independent_overlap_pair_count"]),
                "overlap_centers": list((review_item or {}).get("overlap_centers") or []),
            }
        )

    case_counts = {
        case: int(sum(row["analysis_case"] == case for row in parent_analyses))
        for case in ("no_center", "has_center_without_gt9", "has_center_ge9")
    }
    return {
        "schema_version": "l0_frozen_preliminary_complexity_analysis_v1",
        "rules": {
            "parent_boundary": "frozen_read_only",
            "candidate": "parent_segment_count_gte_review_min_segment_count",
            "center_detection": "group_box_flow.detect_distinct_centers",
            "stage1": "complex_group_split_classifier_only",
            "stage2": "not_executed",
            "recursive_refinement": "not_executed",
        },
        "review_min_segment_count": int(review_min_segment_count),
        "parent_trend_count": int(len(parent_analyses)),
        "review_eligible_parent_count": int(sum(row["review_eligible"] for row in parent_analyses)),
        "stage1_split_parent_count": int(
            sum(row["stage1_prediction"]["predicted_decision"] == "split" for row in parent_analyses)
        ),
        "case_counts": case_counts,
        "parent_analyses": parent_analyses,
        "preliminary_trends": [dict(trend) for trend in preliminary_trends],
        "segments": ordered,
    }


def split_l0_preliminary_overlap_complex_trends(
    source_segments: Sequence[Mapping[str, Any]],
    preliminary_trends: Sequence[Mapping[str, Any]],
    *,
    review_min_segment_count: int = 9,
) -> dict[str, Any]:
    """Run one Stage2 pass only for frozen parents with overlapping centers and no >=9 center."""
    from .group_box_flow import GroupBoxFlowGroup, inspect_upgrade_review_groups
    from .refinement_core import refine_groups_with_stage1_stage2

    analysis = analyze_l0_preliminary_trend_complexity(
        source_segments,
        preliminary_trends,
        review_min_segment_count=review_min_segment_count,
    )
    ordered = list(analysis["segments"])
    seg_by_idx = {int(segment["idx"]): segment for segment in ordered}
    trend_by_id = {
        int(trend.get("normalized_trend_id", trend.get("trend_id", 0))): dict(trend)
        for trend in preliminary_trends
    }
    parent_splits: list[dict[str, Any]] = []

    for parent in analysis["parent_analyses"]:
        parent_id = int(parent["parent_trend_id"])
        source_trend = trend_by_id[parent_id]
        segment_indices = [int(idx) for idx in parent["parent_segment_indices"]]
        label = f"T{parent_id}"
        eligible = (
            str(parent["analysis_case"]) == "has_center_without_gt9"
            and str(parent["stage1_prediction"]["predicted_decision"]) == "split"
        )
        group = GroupBoxFlowGroup(
            label=label,
            direction=str(source_trend["direction"]),
            segment_indices=segment_indices,
            source_labels=[label],
        ).finalize(seg_by_idx)
        child_blocks: list[dict[str, Any]]
        stage2_case = "not_executed"
        stage2_flags: dict[str, Any] = {}
        completion_signals: list[dict[str, Any]] = []

        if eligible:
            review = inspect_upgrade_review_groups(
                [group],
                seg_by_idx,
                min_segment_count=max(1, int(review_min_segment_count)),
            )
            first_pass = refine_groups_with_stage1_stage2(
                raw_groups=[group.to_dict()],
                upgrade_review=review,
                source_segments=[seg_by_idx[idx] for idx in segment_indices],
                enable_post_merge_same_direction=False,
                enable_boundary_extreme_snap=False,
            )
            group_results = list(first_pass.get("group_results") or [])
            result = dict(group_results[0]) if group_results else {}
            stage2_case = str(result.get("stage2_case") or "missing_result")
            stage2_flags = dict(result.get("stage2_flags") or {})
            completion_signals = list(result.get("completion_signals") or [])
            child_blocks = [
                {
                    **dict(block),
                    "segment_indices": list(
                        range(int(block["start_seg_idx"]), int(block["end_seg_idx"]) + 1)
                    ),
                }
                for block in result.get("blocks") or []
            ]
        else:
            child_blocks = [
                {
                    "start_seg_idx": int(segment_indices[0]),
                    "end_seg_idx": int(segment_indices[-1]),
                    "segment_indices": segment_indices,
                    "completion_reason": "frozen_parent_passthrough",
                }
            ]

        flattened = [
            int(idx)
            for block in child_blocks
            for idx in block["segment_indices"]
        ]
        exact_parent_coverage = flattened == segment_indices
        if not exact_parent_coverage:
            child_blocks = [
                {
                    "start_seg_idx": int(segment_indices[0]),
                    "end_seg_idx": int(segment_indices[-1]),
                    "segment_indices": segment_indices,
                    "completion_reason": "invalid_stage2_coverage_fallback",
                }
            ]

        parent_splits.append(
            {
                **dict(parent),
                "parent_unchanged": True,
                "split_eligible": bool(eligible),
                "stage2_case": stage2_case,
                "stage2_flags": stage2_flags,
                "completion_signals": completion_signals,
                "child_blocks": child_blocks,
                "child_block_count": int(len(child_blocks)),
                "exact_parent_coverage": bool(exact_parent_coverage),
            }
        )

    return {
        "schema_version": "l0_frozen_preliminary_overlap_complex_stage2_v1",
        "rules": {
            "parent_boundary": "frozen_read_only",
            "eligible": "has_center_without_gt9_and_stage1_split",
            "stage2": "single_existing_stage2_pass",
            "post_merge_same_direction": "disabled",
            "boundary_extreme_snap": "disabled",
            "recursive_refinement": "not_executed",
            "invalid_child_coverage": "fallback_to_frozen_parent",
        },
        "parent_trend_count": int(len(parent_splits)),
        "split_eligible_parent_count": int(sum(row["split_eligible"] for row in parent_splits)),
        "effective_split_parent_count": int(sum(row["child_block_count"] > 1 for row in parent_splits)),
        "invalid_child_coverage_parent_count": int(
            sum(not row["exact_parent_coverage"] for row in parent_splits)
        ),
        "parent_splits": parent_splits,
        "preliminary_trends": [dict(trend) for trend in preliminary_trends],
        "segments": ordered,
    }


def refine_l0_preliminary_trends_with_monotonic_main_flow(
    source_segments: Sequence[Mapping[str, Any]],
    preliminary_trends: Sequence[Mapping[str, Any]],
    *,
    review_min_segment_count: int = 9,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Apply the full main-flow analysis recursively while allowing refinement only."""
    from .group_box_flow import GroupBoxFlowGroup, inspect_upgrade_review_groups
    from .refinement_core import refine_groups_with_stage1_stage2_recursive

    ordered = _ordered_segments(source_segments)
    seg_by_idx = {int(segment["idx"]): segment for segment in ordered}
    parent_refinements: list[dict[str, Any]] = []

    def refine_node(
        *,
        label: str,
        direction: str,
        segment_indices: list[int],
        depth: int,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        group = GroupBoxFlowGroup(
            label=label,
            direction=direction,
            segment_indices=segment_indices,
            source_labels=[label],
        ).finalize(seg_by_idx)
        review = inspect_upgrade_review_groups(
            [group],
            seg_by_idx,
            min_segment_count=max(1, int(review_min_segment_count)),
        )
        recursive = refine_groups_with_stage1_stage2_recursive(
            raw_groups=[group.to_dict()],
            upgrade_review=review,
            source_segments=[seg_by_idx[idx] for idx in segment_indices],
            max_passes=max(1, int(max_depth)),
        )
        audit = {
            "label": label,
            "depth": int(depth),
            "segment_indices": segment_indices,
            "upgrade_review": review,
            "main_flow_result": recursive,
            "accepted_split": False,
            "rejection_reason": "",
        }
        if depth >= int(max_depth):
            audit["rejection_reason"] = "max_depth_reached"
            return [group.to_dict()], [audit]

        accepted_blocks: list[dict[str, Any]] = []
        for result in recursive.get("group_results") or []:
            blocks = [dict(block) for block in result.get("blocks") or []]
            if len(blocks) <= 1:
                continue
            candidate_blocks = [
                {
                    "label": f"{label}.R{pos}",
                    "direction": direction,
                    "segment_indices": list(range(int(block["start_seg_idx"]), int(block["end_seg_idx"]) + 1)),
                    "start_seg_idx": int(block["start_seg_idx"]),
                    "end_seg_idx": int(block["end_seg_idx"]),
                    "segment_count": int(block["end_seg_idx"]) - int(block["start_seg_idx"]) + 1,
                    "source_labels": [label],
                    "stage2_source_group_label": label,
                    "stage2_case": str(result.get("stage2_case") or ""),
                    "stage2_completion_reason": str(block.get("completion_reason") or ""),
                    "stage2_block_index": pos,
                    "stage2_block_count": len(blocks),
                    "stage1_decision": str(result.get("stage1_decision") or ""),
                }
                for pos, block in enumerate(blocks, start=1)
            ]
            flattened = [
                idx
                for block in candidate_blocks
                for idx in block["segment_indices"]
            ]
            all_children_valid = all(
                int(block["segment_count"]) >= 3 and int(block["segment_count"]) % 2 == 1
                for block in candidate_blocks
            )
            if flattened == segment_indices and all_children_valid:
                accepted_blocks = candidate_blocks
                break

        if not accepted_blocks:
            audit["rejection_reason"] = "no_strict_finer_exact_coverage_partition"
            return [group.to_dict()], [audit]

        audit["accepted_split"] = True
        children: list[dict[str, Any]] = []
        audits: list[dict[str, Any]] = [audit]
        for child in accepted_blocks:
            refined_children, child_audits = refine_node(
                label=str(child["label"]),
                direction=direction,
                segment_indices=list(child["segment_indices"]),
                depth=depth + 1,
            )
            children.extend(refined_children)
            audits.extend(child_audits)
        return children, audits

    for source_trend in sorted(
        (dict(trend) for trend in preliminary_trends),
        key=lambda trend: int(trend.get("normalized_trend_id", trend.get("trend_id", 0))),
    ):
        parent_id = int(source_trend.get("normalized_trend_id", source_trend.get("trend_id", 0)))
        start_point_pos = int(source_trend["start_point_pos"])
        end_point_pos = int(source_trend["end_point_pos"])
        parent_segment_indices = [
            int(segment["idx"])
            for segment in ordered[start_point_pos:end_point_pos]
        ]
        children, audits = refine_node(
            label=f"T{parent_id}",
            direction=str(source_trend["direction"]),
            segment_indices=parent_segment_indices,
            depth=0,
        )
        flattened = [
            int(idx)
            for child in children
            for idx in child.get("segment_indices") or []
        ]
        exact_parent_coverage = flattened == parent_segment_indices
        if not exact_parent_coverage:
            children = [
                GroupBoxFlowGroup(
                    label=f"T{parent_id}",
                    direction=str(source_trend["direction"]),
                    segment_indices=parent_segment_indices,
                    source_labels=[f"T{parent_id}"],
                ).finalize(seg_by_idx).to_dict()
            ]
        parent_refinements.append(
            {
                "parent_trend_id": parent_id,
                "parent_direction": str(source_trend["direction"]),
                "parent_start_point_pos": start_point_pos,
                "parent_end_point_pos": end_point_pos,
                "parent_segment_indices": parent_segment_indices,
                "parent_unchanged": True,
                "final_child_groups": children,
                "final_child_group_count": int(len(children)),
                "exact_parent_coverage": bool(exact_parent_coverage),
                "accepted_split_node_count": int(sum(row["accepted_split"] for row in audits)),
                "node_audits": audits,
            }
        )

    return {
        "schema_version": "l0_frozen_preliminary_monotonic_main_flow_v1",
        "rules": {
            "parent_boundary": "frozen_read_only",
            "main_flow": "all_existing_stage1_stage2_recursive_and_structural_repairs_execute_per_node",
            "refinement": "strictly_monotonic_split_only",
            "sibling_merge": "forbidden",
            "cross_parent": "forbidden",
            "invalid_or_coarser_result": "reject_and_keep_previous_node",
            "accepted_child_quality": "every_new_child_has_at_least_3_segments_and_odd_segment_count",
        },
        "review_min_segment_count": int(review_min_segment_count),
        "max_depth": int(max_depth),
        "parent_trend_count": int(len(parent_refinements)),
        "effective_refined_parent_count": int(
            sum(row["final_child_group_count"] > 1 for row in parent_refinements)
        ),
        "invalid_child_coverage_parent_count": int(
            sum(not row["exact_parent_coverage"] for row in parent_refinements)
        ),
        "total_final_child_group_count": int(
            sum(row["final_child_group_count"] for row in parent_refinements)
        ),
        "parent_refinements": parent_refinements,
        "preliminary_trends": [dict(trend) for trend in preliminary_trends],
        "segments": ordered,
    }


def refine_l0_preliminary_trends_with_frozen_parent_main_flow(
    source_segments: Sequence[Mapping[str, Any]],
    preliminary_trends: Sequence[Mapping[str, Any]],
    *,
    review_min_segment_count: int = 9,
    max_passes: int = 6,
) -> dict[str, Any]:
    """Run the unmodified full main refinement flow inside each frozen preliminary parent."""
    from .group_box_flow import GroupBoxFlowGroup, inspect_upgrade_review_groups
    from .refinement_core import refine_groups_with_stage1_stage2_recursive

    ordered = _ordered_segments(source_segments)
    seg_by_idx = {int(segment["idx"]): segment for segment in ordered}
    parent_refinements: list[dict[str, Any]] = []

    for source_trend in sorted(
        (dict(trend) for trend in preliminary_trends),
        key=lambda trend: int(trend.get("normalized_trend_id", trend.get("trend_id", 0))),
    ):
        parent_id = int(source_trend.get("normalized_trend_id", source_trend.get("trend_id", 0)))
        start_point_pos = int(source_trend["start_point_pos"])
        end_point_pos = int(source_trend["end_point_pos"])
        parent_segment_indices = list(range(start_point_pos + 1, end_point_pos + 1))
        parent_segments = [seg_by_idx[idx] for idx in parent_segment_indices]
        label = f"T{parent_id}"
        group = GroupBoxFlowGroup(
            label=label,
            direction=str(source_trend["direction"]),
            segment_indices=parent_segment_indices,
            source_labels=[label],
        ).finalize(seg_by_idx)
        review = inspect_upgrade_review_groups(
            [group],
            seg_by_idx,
            min_segment_count=max(1, int(review_min_segment_count)),
        )
        recursive = refine_groups_with_stage1_stage2_recursive(
            raw_groups=[group.to_dict()],
            upgrade_review=review,
            source_segments=parent_segments,
            max_passes=max(1, int(max_passes)),
        )
        final_groups = [dict(item) for item in recursive.get("refined_groups_for_l1") or []]
        flattened = [
            int(idx)
            for child in final_groups
            for idx in child.get("segment_indices") or []
        ]
        exact_parent_coverage = flattened == parent_segment_indices
        inside_parent = all(
            set(int(idx) for idx in child.get("segment_indices") or []).issubset(parent_segment_indices)
            for child in final_groups
        )
        accepted = bool(final_groups) and exact_parent_coverage and inside_parent
        if not accepted:
            final_groups = [group.to_dict()]

        parent_refinements.append(
            {
                "parent_trend_id": parent_id,
                "parent_direction": str(source_trend["direction"]),
                "parent_start_point_pos": start_point_pos,
                "parent_end_point_pos": end_point_pos,
                "parent_segment_indices": parent_segment_indices,
                "parent_unchanged": True,
                "upgrade_review": review,
                "recursive_result": recursive,
                "final_child_groups": final_groups,
                "final_child_group_count": int(len(final_groups)),
                "exact_parent_coverage": bool(exact_parent_coverage),
                "all_children_inside_parent": bool(inside_parent),
                "main_flow_result_accepted": bool(accepted),
            }
        )

    return {
        "schema_version": "l0_frozen_preliminary_full_main_flow_v1",
        "rules": {
            "parent_boundary": "frozen_read_only",
            "internal_main_flow": "unmodified_full_stage1_stage2_recursive_and_structural_repairs",
            "internal_sibling_merge": "allowed",
            "internal_boundary_snap_and_recut": "allowed",
            "cross_parent": "forbidden",
            "final_acceptance": "exact_parent_coverage_and_all_children_inside_parent",
        },
        "review_min_segment_count": int(review_min_segment_count),
        "max_passes": int(max_passes),
        "parent_trend_count": int(len(parent_refinements)),
        "effective_refined_parent_count": int(
            sum(row["final_child_group_count"] > 1 for row in parent_refinements)
        ),
        "invalid_main_flow_parent_count": int(
            sum(not row["main_flow_result_accepted"] for row in parent_refinements)
        ),
        "total_final_child_group_count": int(
            sum(row["final_child_group_count"] for row in parent_refinements)
        ),
        "parent_refinements": parent_refinements,
        "preliminary_trends": [dict(trend) for trend in preliminary_trends],
        "segments": ordered,
    }


def deduplicate_l0_centers_by_price_range(
    centers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Keep only the earliest center for each exactly equal ZD/ZG range."""
    ordered = sorted(
        (dict(center) for center in centers),
        key=lambda center: (int(center["start_pos"]), int(center["center_id"])),
    )
    kept: list[dict[str, Any]] = []
    removed_ids: list[int] = []
    first_center_id_by_range: dict[tuple[float, float], int] = {}

    for center in ordered:
        price_range = (float(center["zd"]), float(center["zg"]))
        first_center_id = first_center_id_by_range.get(price_range)
        if first_center_id is not None:
            removed_ids.append(int(center["center_id"]))
            continue
        first_center_id_by_range[price_range] = int(center["center_id"])
        kept.append(center)

    return {
        "schema_version": "l0_centers_price_range_deduplicated_v1",
        "rules": {
            "duplicate_key": "exact_zd_zg_pair",
            "keep": "earliest_center_by_start_pos",
        },
        "source_center_count": int(len(ordered)),
        "center_count": int(len(kept)),
        "duplicate_center_count": int(len(removed_ids)),
        "removed_duplicate_center_ids": removed_ids,
        "centers": kept,
    }


def collapse_l0_centers_when_previous_contains_next(
    centers: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Remove an earlier adjacent center when its ZD/ZG range contains the next."""
    ordered = sorted(
        (dict(center) for center in centers),
        key=lambda center: (int(center["start_pos"]), int(center["center_id"])),
    )
    kept: list[dict[str, Any]] = []
    removed_ids: list[int] = []

    for center in ordered:
        while kept:
            previous = kept[-1]
            previous_contains_current = (
                float(previous["zd"]) <= float(center["zd"])
                and float(previous["zg"]) >= float(center["zg"])
            )
            if not previous_contains_current:
                break
            removed_ids.append(int(previous["center_id"]))
            kept.pop()
        kept.append(center)

    return {
        "schema_version": "l0_centers_previous_contains_next_collapsed_v1",
        "rules": {
            "center_order": "start_pos_ascending",
            "remove_condition": "previous_zd_lte_next_zd_and_previous_zg_gte_next_zg",
            "keep": "next_center",
            "repeat": "recheck_new_adjacent_pair_until_stable",
        },
        "source_center_count": int(len(ordered)),
        "center_count": int(len(kept)),
        "removed_containing_center_count": int(len(removed_ids)),
        "removed_containing_center_ids": removed_ids,
        "centers": kept,
    }


def assign_l0_midpoint_trend_extreme_boundaries(
    source_segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Mapping[str, Any]],
    trends: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Anchor midpoint trends to extreme L0 segment points in their boundary centers."""
    ordered = _ordered_segments(source_segments)
    segment_by_idx = {int(segment["idx"]): segment for segment in ordered}
    segment_pos_by_idx = {int(segment["idx"]): pos for pos, segment in enumerate(ordered)}
    center_by_id = {int(center["center_id"]): dict(center) for center in centers}

    def center_extreme(center: Mapping[str, Any], extreme_type: str) -> dict[str, Any]:
        candidates: list[dict[str, Any]] = []
        for segment_idx in center.get("segment_indices") or []:
            idx = int(segment_idx)
            segment = segment_by_idx[idx]
            segment_pos = int(segment_pos_by_idx[idx])
            for endpoint_offset, endpoint_name in ((0, "p1"), (1, "p2")):
                candidates.append(
                    {
                        "seg_idx": idx,
                        "endpoint": endpoint_name,
                        "point_pos": segment_pos + endpoint_offset,
                        "price": float(segment[endpoint_name]),
                    }
                )
        if extreme_type == "high":
            extreme_price = max(row["price"] for row in candidates)
        else:
            extreme_price = min(row["price"] for row in candidates)
        return min(
            (row for row in candidates if row["price"] == extreme_price),
            key=lambda row: (int(row["point_pos"]), int(row["seg_idx"])),
        )

    bounded_trends: list[dict[str, Any]] = []
    for source_trend in trends:
        trend = dict(source_trend)
        direction = str(trend["direction"])
        start_extreme_type = "low" if direction == "up" else "high"
        end_extreme_type = "high" if direction == "up" else "low"
        start_point = center_extreme(center_by_id[int(trend["start_center_id"])], start_extreme_type)
        end_point = center_extreme(center_by_id[int(trend["end_center_id"])], end_extreme_type)
        trend.update(
            {
                "start_extreme_type": start_extreme_type,
                "start_seg_idx": int(start_point["seg_idx"]),
                "start_endpoint": str(start_point["endpoint"]),
                "start_point_pos": int(start_point["point_pos"]),
                "start_price": float(start_point["price"]),
                "end_extreme_type": end_extreme_type,
                "end_seg_idx": int(end_point["seg_idx"]),
                "end_endpoint": str(end_point["endpoint"]),
                "end_point_pos": int(end_point["point_pos"]),
                "end_price": float(end_point["price"]),
                "boundary_time_order_valid": bool(int(start_point["point_pos"]) <= int(end_point["point_pos"])),
                "boundary_rule": "up_start_center_low_to_end_center_high_down_start_center_high_to_end_center_low",
            }
        )
        bounded_trends.append(trend)

    return {
        "schema_version": "l0_midpoint_trend_extreme_boundaries_v1",
        "rules": {
            "up": "start_center_lowest_segment_point_to_end_center_highest_segment_point",
            "down": "start_center_highest_segment_point_to_end_center_lowest_segment_point",
            "tie": "earliest_extreme_point",
        },
        "trend_count": int(len(bounded_trends)),
        "trends": bounded_trends,
    }


def normalize_l0_extreme_boundary_trends(
    trends: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Remove reverse-time boundaries, then merge overlapping same-direction trends."""
    removed_reverse_ids: list[int] = []
    valid: list[dict[str, Any]] = []
    for source_trend in trends:
        trend = dict(source_trend)
        trend.setdefault("source_trend_ids", [int(trend["trend_id"])])
        if int(trend["start_point_pos"]) > int(trend["end_point_pos"]):
            removed_reverse_ids.append(int(trend["trend_id"]))
            continue
        valid.append(trend)
    valid.sort(key=lambda trend: (int(trend["start_point_pos"]), int(trend["end_point_pos"]), int(trend["trend_id"])))

    merged: list[dict[str, Any]] = []
    for trend in valid:
        if (
            merged
            and str(merged[-1]["direction"]) == str(trend["direction"])
            and int(trend["start_point_pos"]) <= int(merged[-1]["end_point_pos"])
        ):
            previous = merged[-1]
            previous["source_trend_ids"] = [
                *[int(value) for value in previous.get("source_trend_ids") or []],
                *[int(value) for value in trend.get("source_trend_ids") or []],
            ]
            if int(trend["end_point_pos"]) > int(previous["end_point_pos"]):
                for key, value in trend.items():
                    if key.startswith("end_"):
                        previous[key] = value
            previous["end_point_pos"] = max(int(previous["end_point_pos"]), int(trend["end_point_pos"]))
            previous["normalization"] = "merged_overlapping_same_direction_trends"
            continue
        merged.append(trend)

    for normalized_id, trend in enumerate(merged):
        trend["normalized_trend_id"] = int(normalized_id)

    return {
        "schema_version": "l0_extreme_boundary_trends_normalized_v1",
        "rules": {
            "remove": "start_point_pos_gt_end_point_pos",
            "sort": "start_point_pos_then_end_point_pos",
            "merge": "same_direction_and_time_overlap",
        },
        "source_trend_count": int(len(trends)),
        "removed_reverse_trend_count": int(len(removed_reverse_ids)),
        "removed_reverse_trend_ids": removed_reverse_ids,
        "trend_count": int(len(merged)),
        "trends": merged,
    }


def rescan_l0_centers_within_preliminary_trends(
    source_segments: Sequence[Mapping[str, Any]],
    preliminary_trends: Sequence[Mapping[str, Any]],
    *,
    core_segment_count: int = 3,
) -> dict[str, Any]:
    """Rescan centers inside each preliminary trend without crossing its boundary."""
    ordered = _ordered_segments(source_segments)
    position_by_idx = {int(segment["idx"]): pos for pos, segment in enumerate(ordered)}
    minimum_core_count = max(3, int(core_segment_count))
    centers: list[dict[str, Any]] = []
    parent_results: list[dict[str, Any]] = []
    annotations = [
        {
            **_make_center_detector_annotation(segment),
            "preliminary_trend_ids": [],
            "internal_center_ids": [],
            "internal_center_roles": [],
        }
        for segment in ordered
    ]

    def trend_bounds(trend: Mapping[str, Any]) -> tuple[int, int] | None:
        if trend.get("start_point_pos") is not None and trend.get("end_point_pos") is not None:
            # L0 segment idx=k spans endpoint positions k-1 -> k.  Therefore a
            # frozen parent endpoint interval [a, b] owns segments a < idx <= b.
            start_pos = position_by_idx.get(int(trend["start_point_pos"]) + 1)
            end_pos = position_by_idx.get(int(trend["end_point_pos"]))
            if start_pos is not None and end_pos is not None:
                return min(start_pos, end_pos), max(start_pos, end_pos)
        start_idx = trend.get("start_seg_idx")
        end_idx = trend.get("end_seg_idx")
        if start_idx is not None and end_idx is not None:
            start_pos = position_by_idx.get(int(start_idx))
            end_pos = position_by_idx.get(int(end_idx))
            if start_pos is not None and end_pos is not None:
                return min(start_pos, end_pos), max(start_pos, end_pos)
        return None

    def segment_direction(segment: Mapping[str, Any]) -> str:
        direction = str(segment.get("dir") or "").strip().lower()
        if direction in {"up", "down"}:
            return direction
        return "up" if float(segment.get("p2", 0.0)) >= float(segment.get("p1", 0.0)) else "down"

    def find_direction_matched_candidate(
        local_segments: Sequence[Mapping[str, Any]],
        start_pos: int,
        parent_first_segment_direction: str,
    ) -> dict[str, Any] | None:
        required_first_direction = "down" if parent_first_segment_direction == "up" else "up"
        for pos in range(max(0, int(start_pos)), len(local_segments) - minimum_core_count + 1):
            candidate = _center_candidate_at(local_segments, pos, core_segment_count=minimum_core_count)
            if candidate is not None and segment_direction(local_segments[pos]) == required_first_direction:
                return candidate
        return None

    prepared_source_parents: list[tuple[int, int, dict[str, Any], int, int]] = []
    for parent_position, source_trend in enumerate(preliminary_trends):
        trend = dict(source_trend)
        parent_id = int(trend.get("normalized_trend_id", trend.get("trend_id", parent_position)))
        bounds = trend_bounds(trend)
        if bounds is None:
            parent_results.append(
                {
                    "parent_trend_id": parent_id,
                    "direction": str(trend.get("direction") or ""),
                    "center_ids": [],
                    "center_count": 0,
                    "reason": "missing_parent_segment_bounds",
                }
            )
            continue
        parent_start_pos, parent_end_pos = bounds
        prepared_source_parents.append((parent_position, parent_id, trend, parent_start_pos, parent_end_pos))

    prepared_parents: list[tuple[int, dict[str, Any], int, int, int, int]] = []
    previous_effective_end = -1
    for _parent_position, parent_id, trend, raw_start_pos, raw_end_pos in sorted(
        prepared_source_parents,
        key=lambda row: (row[3], row[4], row[0]),
    ):
        effective_start_pos = max(int(raw_start_pos), int(previous_effective_end) + 1)
        effective_end_pos = int(raw_end_pos)
        previous_effective_end = max(int(previous_effective_end), int(raw_end_pos))
        prepared_parents.append(
            (parent_id, trend, raw_start_pos, raw_end_pos, effective_start_pos, effective_end_pos)
        )

    for parent_id, trend, raw_start_pos, raw_end_pos, parent_start_pos, parent_end_pos in prepared_parents:
        if parent_start_pos > parent_end_pos:
            parent_results.append(
                {
                    "parent_trend_id": int(parent_id),
                    "direction": str(trend.get("direction") or ""),
                    "raw_start_pos": int(raw_start_pos),
                    "raw_end_pos": int(raw_end_pos),
                    "start_pos": int(parent_start_pos),
                    "end_pos": int(parent_end_pos),
                    "center_ids": [],
                    "center_count": 0,
                    "rule": "empty_after_non_overlapping_parent_interval_cut",
                }
            )
            continue
        local_segments = ordered[parent_start_pos : parent_end_pos + 1]
        local_center_ids: list[int] = []
        parent_first_segment_direction = segment_direction(local_segments[0])
        for pos in range(parent_start_pos, parent_end_pos + 1):
            annotations[pos]["preliminary_trend_ids"].append(parent_id)

        cursor = 0
        while cursor <= len(local_segments) - minimum_core_count:
            candidate = find_direction_matched_candidate(
                local_segments,
                cursor,
                parent_first_segment_direction,
            )
            if candidate is None:
                break

            core_indices = [int(value) for value in candidate["core_segment_indices"]]
            start_local_pos = int(candidate["start_pos"])
            end_local_pos = int(candidate["end_pos"])
            extension_indices: list[int] = []
            scan_pos = end_local_pos + 1
            while scan_pos < len(local_segments):
                segment = local_segments[scan_pos]
                if not _segment_overlaps_interval(segment, zd=float(candidate["zd"]), zg=float(candidate["zg"])):
                    break
                extension_indices.append(int(segment["idx"]))
                scan_pos += 1

            segment_indices = [*core_indices, *extension_indices]
            global_start_pos = parent_start_pos + start_local_pos
            global_end_pos = parent_start_pos + scan_pos - 1

            center_id = len(centers)
            center_segments = [
                local_segments[local_pos]
                for local_pos in range(start_local_pos, scan_pos)
            ]
            center = {
                "center_id": int(center_id),
                "local_center_id": int(len(local_center_ids)),
                "parent_trend_id": int(parent_id),
                "parent_direction": str(trend.get("direction") or ""),
                "zd": float(candidate["zd"]),
                "zg": float(candidate["zg"]),
                "start_pos": int(global_start_pos),
                "end_pos": int(global_end_pos),
                "core_start_seg_idx": int(candidate["start_seg_idx"]),
                "core_end_seg_idx": int(candidate["end_seg_idx"]),
                "core_segment_indices": core_indices,
                "extension_segment_indices": extension_indices,
                "start_seg_idx": int(segment_indices[0]),
                "end_seg_idx": int(segment_indices[-1]),
                "segment_indices": segment_indices,
                "segment_count": int(len(segment_indices)),
                "range_low": float(min(_seg_low(segment) for segment in center_segments)),
                "range_high": float(max(_seg_high(segment) for segment in center_segments)),
                "leave_seg_idx": (
                    int(local_segments[scan_pos]["idx"])
                    if scan_pos < len(local_segments)
                    else None
                ),
                "rule": f"first_{minimum_core_count}_segment_core_then_extend_while_each_next_segment_overlaps_fixed_center",
            }
            centers.append(center)
            local_center_ids.append(center_id)

            for segment_idx in core_indices:
                pos = position_by_idx[int(segment_idx)]
                annotations[pos]["internal_center_ids"].append(center_id)
                annotations[pos]["internal_center_roles"].append("core")
            for segment_idx in extension_indices:
                pos = position_by_idx[int(segment_idx)]
                annotations[pos]["internal_center_ids"].append(center_id)
                annotations[pos]["internal_center_roles"].append("oscillation")

            cursor = scan_pos

        parent_results.append(
            {
                "parent_trend_id": int(parent_id),
                "direction": str(trend.get("direction") or ""),
                "first_segment_direction": str(parent_first_segment_direction),
                "raw_start_pos": int(raw_start_pos),
                "raw_end_pos": int(raw_end_pos),
                "start_pos": int(parent_start_pos),
                "end_pos": int(parent_end_pos),
                "start_seg_idx": int(ordered[parent_start_pos]["idx"]),
                "end_seg_idx": int(ordered[parent_end_pos]["idx"]),
                "center_ids": local_center_ids,
                "center_count": int(len(local_center_ids)),
                "rule": "rescan_only_inside_parent_preliminary_trend",
            }
        )

    for row in annotations:
        row["preliminary_trend_ids"] = sorted(set(int(value) for value in row["preliminary_trend_ids"]))
        row["internal_center_ids"] = sorted(set(int(value) for value in row["internal_center_ids"]))
        if row["internal_center_ids"]:
            row["center_id"] = int(row["internal_center_ids"][0])
            row["center_role"] = "core" if "core" in row["internal_center_roles"] else "oscillation"
            row["reason"] = "internal_preliminary_trend_center"

    return {
        "schema_version": "l0_preliminary_trend_internal_centers_v1",
        "rules": {
            "scope": "each_preliminary_trend_independently",
            "parent_interval": "preliminary_trends_sorted_by_time_then_cut_to_non_overlapping_segment_intervals",
            "scan_start": "first_segment_of_each_preliminary_trend",
            "core": f"first_{minimum_core_count}_consecutive_segments_with_common_overlap",
            "core_first_segment_direction": "candidate_first_seg_must_be_opposite_to_actual_first_seg_of_parent_trend",
            "oscillation": "extend_current_center_while_each_next_segment_overlaps_fixed_zd_zg",
            "new_center": "only_after_first_non_overlapping_segment_then_rescan",
            "cross_parent": "forbidden_parent_endpoint_intervals_own_mutually_exclusive_segments",
        },
        "segment_count": int(len(ordered)),
        "parent_trend_count": int(len(preliminary_trends)),
        "center_count": int(len(centers)),
        "removed_cross_parent_center_count": 0,
        "removed_cross_parent_centers": [],
        "centers": centers,
        "parent_trend_centers": parent_results,
        "segments": annotations,
    }


def classify_l0_internal_center_shapes(
    internal_center_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Classify internal centers by size and adjacent-center price overlap."""
    centers = [dict(center) for center in internal_center_payload.get("centers") or []]
    center_by_id = {int(center["center_id"]): center for center in centers}
    parent_rows = [dict(row) for row in internal_center_payload.get("parent_trend_centers") or []]
    segment_by_idx = {
        int(segment["idx"]): dict(segment) for segment in internal_center_payload.get("segments") or []
    }

    for center in centers:
        center_segments = [
            segment_by_idx[int(segment_idx)]
            for segment_idx in center.get("segment_indices") or []
            if int(segment_idx) in segment_by_idx
        ]
        center["dd"] = float(
            min(_seg_low(segment) for segment in center_segments)
            if center_segments
            else center.get("dd", center["zd"])
        )
        center["gg"] = float(
            max(_seg_high(segment) for segment in center_segments)
            if center_segments
            else center.get("gg", center["zg"])
        )
        center["base_center_type"] = (
            "upgrade_center_a" if int(center.get("segment_count") or 0) >= 9 else "l0_center"
        )
        center["upgrade_b_pair_ids"] = []
        center["upgrade_b_group_ids"] = []

    upgrade_b_pairs: list[dict[str, Any]] = []
    upgrade_b_groups: list[dict[str, Any]] = []
    parent_shape_summaries: list[dict[str, Any]] = []

    for parent in parent_rows:
        parent_id = int(parent["parent_trend_id"])
        local_centers = sorted(
            (center_by_id[int(center_id)] for center_id in parent.get("center_ids") or [] if int(center_id) in center_by_id),
            key=lambda center: (int(center["start_pos"]), int(center["end_pos"]), int(center["center_id"])),
        )
        local_pair_ids: list[int] = []
        active_group_center_ids: list[int] = []

        def finalize_group() -> None:
            nonlocal active_group_center_ids
            if len(active_group_center_ids) < 2:
                active_group_center_ids = []
                return
            unique_ids = list(dict.fromkeys(active_group_center_ids))
            rows = [center_by_id[center_id] for center_id in unique_ids]
            group_id = len(upgrade_b_groups)
            group = {
                "upgrade_b_group_id": int(group_id),
                "parent_trend_id": int(parent_id),
                "center_ids": unique_ids,
                "center_count": int(len(unique_ids)),
                "start_pos": int(rows[0]["start_pos"]),
                "end_pos": int(rows[-1]["end_pos"]),
                "dd": float(min(float(row["dd"]) for row in rows)),
                "gg": float(max(float(row["gg"]) for row in rows)),
                "rule": "transitive_chain_of_adjacent_centers_with_price_overlap",
            }
            upgrade_b_groups.append(group)
            for row in rows:
                row["upgrade_b_group_ids"].append(group_id)
            active_group_center_ids = []

        for left, right in zip(local_centers, local_centers[1:]):
            overlap_dd = max(float(left["dd"]), float(right["dd"]))
            overlap_gg = min(float(left["gg"]), float(right["gg"]))
            if overlap_dd <= overlap_gg:
                pair_id = len(upgrade_b_pairs)
                pair = {
                    "upgrade_b_pair_id": int(pair_id),
                    "parent_trend_id": int(parent_id),
                    "left_center_id": int(left["center_id"]),
                    "right_center_id": int(right["center_id"]),
                    "overlap_dd": float(overlap_dd),
                    "overlap_gg": float(overlap_gg),
                    "rule": "adjacent_internal_centers_have_any_dd_gg_price_fluctuation_overlap",
                }
                upgrade_b_pairs.append(pair)
                local_pair_ids.append(pair_id)
                left["upgrade_b_pair_ids"].append(pair_id)
                right["upgrade_b_pair_ids"].append(pair_id)
                if not active_group_center_ids:
                    active_group_center_ids = [int(left["center_id"]), int(right["center_id"])]
                else:
                    active_group_center_ids.append(int(right["center_id"]))
            else:
                finalize_group()
        finalize_group()

        local_ids = [int(center["center_id"]) for center in local_centers]
        parent_shape_summaries.append(
            {
                "parent_trend_id": int(parent_id),
                "center_ids": local_ids,
                "l0_center_ids": [
                    center_id for center_id in local_ids if center_by_id[center_id]["base_center_type"] == "l0_center"
                ],
                "upgrade_a_center_ids": [
                    center_id
                    for center_id in local_ids
                    if center_by_id[center_id]["base_center_type"] == "upgrade_center_a"
                ],
                "upgrade_b_pair_ids": local_pair_ids,
            }
        )

    return {
        "schema_version": "l0_internal_center_shapes_v1",
        "rules": {
            "l0_center": "segment_count_lt_9",
            "upgrade_center_a": "segment_count_gte_9",
            "gg_dd": "gg_is_max_high_and_dd_is_min_low_of_all_center_segments",
            "upgrade_center_b": "adjacent_centers_within_same_parent_have_any_dd_gg_price_fluctuation_overlap",
            "upgrade_b_group": "transitive_chain_of_upgrade_b_pairs",
        },
        "center_count": int(len(centers)),
        "l0_center_count": int(sum(center["base_center_type"] == "l0_center" for center in centers)),
        "upgrade_a_center_count": int(sum(center["base_center_type"] == "upgrade_center_a" for center in centers)),
        "upgrade_b_pair_count": int(len(upgrade_b_pairs)),
        "upgrade_b_group_count": int(len(upgrade_b_groups)),
        "centers": centers,
        "upgrade_b_pairs": upgrade_b_pairs,
        "upgrade_b_groups": upgrade_b_groups,
        "parent_shape_summaries": parent_shape_summaries,
        "parent_trend_centers": parent_rows,
        "segments": [dict(segment) for segment in internal_center_payload.get("segments") or []],
    }



def build_l0_stage1_same_level_trends_after_upgrade_a(
    internal_center_payload: Mapping[str, Any],
    upgrade_a_split_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Land completed >=9-seg center splits as first-stage same-level trends.

    This pass does not split GG/DD-overlap structures. It only replaces each
    successfully split upgrade-A center by its accepted simple-walk blocks, then
    keeps every remaining parent interval as a residual same-level trend.
    """
    centers = [dict(center) for center in internal_center_payload.get("centers") or []]
    center_by_id = {int(center["center_id"]): center for center in centers}
    parent_rows = [dict(row) for row in internal_center_payload.get("parent_trend_centers") or []]
    segment_by_idx = {
        int(segment["idx"]): dict(segment) for segment in internal_center_payload.get("segments") or []
    }
    if upgrade_a_split_payload is None:
        upgrade_a_split_payload = audit_l0_complex_center_simple_walk_splits(internal_center_payload)

    split_audit_by_center_id: dict[int, dict[str, Any]] = {}
    for audit in upgrade_a_split_payload.get("complex_center_audits") or []:
        if audit.get("center_id") is not None:
            split_audit_by_center_id[int(audit["center_id"])] = dict(audit)

    def present_indices(start_seg_idx: int, end_seg_idx: int) -> list[int]:
        return [idx for idx in range(int(start_seg_idx), int(end_seg_idx) + 1) if idx in segment_by_idx]

    def segment_indices_present(indices: Sequence[int]) -> list[int]:
        return [int(idx) for idx in indices if int(idx) in segment_by_idx]

    def endpoints(start_seg_idx: int, end_seg_idx: int) -> tuple[float, float]:
        start = segment_by_idx.get(int(start_seg_idx), {})
        end = segment_by_idx.get(int(end_seg_idx), {})
        return float(start.get("p1", start.get("low", 0.0))), float(end.get("p2", end.get("high", 0.0)))

    def direction_from_endpoints(start_seg_idx: int, end_seg_idx: int, fallback: str = "") -> str:
        if fallback in {"up", "down"}:
            return fallback
        start_price, end_price = endpoints(start_seg_idx, end_seg_idx)
        return "up" if end_price >= start_price else "down"

    def center_unit(center: Mapping[str, Any]) -> dict[str, Any]:
        segment_indices = segment_indices_present(center.get("segment_indices") or [])
        rows = [segment_by_idx[idx] for idx in segment_indices if idx in segment_by_idx]
        fallback_dd = float(center.get("dd", center.get("range_low", center.get("zd", 0.0))))
        fallback_gg = float(center.get("gg", center.get("range_high", center.get("zg", fallback_dd))))
        dd = float(min(_seg_low(row) for row in rows)) if rows else fallback_dd
        gg = float(max(_seg_high(row) for row in rows)) if rows else fallback_gg
        return {
            "unit_label": f"C{int(center['center_id'])}",
            "center_id": int(center["center_id"]),
            "start_seg_idx": int(center.get("start_seg_idx", center.get("start_pos", segment_indices[0] if segment_indices else 0))),
            "end_seg_idx": int(center.get("end_seg_idx", center.get("end_pos", segment_indices[-1] if segment_indices else 0))),
            "segment_indices": segment_indices,
            "dd": float(dd),
            "gg": float(gg),
            "zd": float(center.get("zd", dd)),
            "zg": float(center.get("zg", gg)),
        }

    original_center_units = {int(center["center_id"]): center_unit(center) for center in centers}
    centers_by_parent: dict[int, list[dict[str, Any]]] = {}
    for center in centers:
        centers_by_parent.setdefault(int(center.get("parent_trend_id", -1)), []).append(center)
    for rows in centers_by_parent.values():
        rows.sort(
            key=lambda row: (
                int(row.get("start_seg_idx", row.get("start_pos", 0))),
                int(row.get("end_seg_idx", row.get("end_pos", 0))),
                int(row.get("center_id", -1)),
            )
        )
    replaced_center_ids: set[int] = set()
    stage1_trends: list[dict[str, Any]] = []
    stage1_by_parent: dict[int, list[dict[str, Any]]] = {}
    pending_groups: list[dict[str, Any]] = []

    def add_stage1_trend(
        *,
        parent_id: int,
        source_type: str,
        start_seg_idx: int,
        end_seg_idx: int,
        source_center_id: int | None = None,
        source_block_id: int | None = None,
        label: str | None = None,
        direction: str = "",
        segment_indices: Sequence[int] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        indices = segment_indices_present(segment_indices or present_indices(start_seg_idx, end_seg_idx))
        if not indices:
            return None
        start_idx, end_idx = int(indices[0]), int(indices[-1])
        start_price, end_price = endpoints(start_idx, end_idx)
        row: dict[str, Any] = {
            "stage1_trend_id": int(len(stage1_trends)),
            "parent_trend_id": int(parent_id),
            "source_type": str(source_type),
            "source_center_id": int(source_center_id) if source_center_id is not None else None,
            "source_block_id": int(source_block_id) if source_block_id is not None else None,
            "label": str(label or f"P{parent_id}.{len(stage1_by_parent.get(parent_id, []))}"),
            "start_seg_idx": int(start_idx),
            "end_seg_idx": int(end_idx),
            "segment_indices": indices,
            "segment_count": int(len(indices)),
            "start_point_pos": int(start_idx) - 1,
            "end_point_pos": int(end_idx),
            "start_price": float(start_price),
            "end_price": float(end_price),
            "direction": direction_from_endpoints(start_idx, end_idx, str(direction)),
            "pending_ggdd_overlap_group_ids": [],
            "parent_boundary_unchanged": True,
            "rule": "stage1_same_level_parent_interval_after_landing_completed_upgrade_a_splits",
        }
        if extra:
            row.update(dict(extra))
        stage1_trends.append(row)
        stage1_by_parent.setdefault(int(parent_id), []).append(row)
        return row

    def attach_pending_groups(stage1_trend: dict[str, Any], units: Sequence[Mapping[str, Any]]) -> None:
        ordered = sorted(
            (dict(unit) for unit in units),
            key=lambda unit: (int(unit["start_seg_idx"]), int(unit["end_seg_idx"]), int(unit["center_id"])),
        )
        if len(ordered) < 2:
            return
        active: list[dict[str, Any]] = []

        def finalize() -> None:
            nonlocal active
            if len(active) < 2:
                active = []
                return
            group_id = len(pending_groups)
            group = {
                "pending_ggdd_overlap_group_id": int(group_id),
                "stage1_trend_id": int(stage1_trend["stage1_trend_id"]),
                "parent_trend_id": int(stage1_trend["parent_trend_id"]),
                "unit_labels": [str(unit["unit_label"]) for unit in active],
                "center_ids": [int(unit["center_id"]) for unit in active],
                "start_seg_idx": int(active[0]["start_seg_idx"]),
                "end_seg_idx": int(active[-1]["end_seg_idx"]),
                "dd": float(min(float(unit["dd"]) for unit in active)),
                "gg": float(max(float(unit["gg"]) for unit in active)),
                "rule": "pending_only_adjacent_existing_centers_with_gg_dd_overlap_inside_stage1_trend",
            }
            pending_groups.append(group)
            stage1_trend["pending_ggdd_overlap_group_ids"].append(group_id)
            active = []

        for left, right in zip(ordered, ordered[1:]):
            overlap_dd = max(float(left["dd"]), float(right["dd"]))
            overlap_gg = min(float(left["gg"]), float(right["gg"]))
            if overlap_dd <= overlap_gg:
                if not active:
                    active = [left, right]
                else:
                    active.append(right)
            else:
                finalize()
        finalize()

    allowed_rebalance_lengths = {3, 5, 7}

    def block_quality(block: Mapping[str, Any]) -> tuple[int, int]:
        return (
            int(block.get("strict_endpoint_extreme_score") or 0),
            int(block.get("endpoint_extreme_score") or 0),
        )

    def legal_rebalanced_block(
        *,
        center: Mapping[str, Any],
        original_block: Mapping[str, Any],
        segment_indices: Sequence[int],
        role: str,
    ) -> dict[str, Any] | None:
        indices = segment_indices_present(segment_indices)
        if len(indices) not in allowed_rebalance_lengths:
            return None
        candidate = _legal_simple_walk_candidate(
            center,
            indices,
            segment_by_idx,
            start_offset=0,
            segment_count=len(indices),
        )
        if candidate is None:
            return None
        if str(candidate.get("direction") or "") != str(original_block.get("direction") or ""):
            return None
        candidate["solution_block_id"] = int(original_block.get("solution_block_id", original_block.get("candidate_id", 0)))
        candidate["rebalance_applied"] = True
        candidate["rebalance_role"] = str(role)
        candidate["rebalance_original_segment_indices"] = [
            int(idx) for idx in original_block.get("segment_indices") or []
        ]
        candidate["rebalance_original_start_seg_idx"] = int(original_block.get("start_seg_idx", indices[0]))
        candidate["rebalance_original_end_seg_idx"] = int(original_block.get("end_seg_idx", indices[-1]))
        candidate["rule"] = "adjacent_upgrade_a_split_boundary_rebalanced_without_parent_boundary_change"
        return candidate

    def try_rebalance_adjacent_blocks(
        left_item: Mapping[str, Any],
        right_item: Mapping[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        if int(left_item["center_id"]) == int(right_item["center_id"]):
            return None
        left_block = dict(left_item["block"])
        right_block = dict(right_item["block"])
        left_indices = segment_indices_present(left_block.get("segment_indices") or [])
        right_indices = segment_indices_present(right_block.get("segment_indices") or [])
        if not left_indices or not right_indices or left_indices[-1] + 1 != right_indices[0]:
            return None
        if str(left_block.get("direction") or "") == str(right_block.get("direction") or ""):
            return None
        combined = [*left_indices, *right_indices]
        old_quality = tuple(
            left_value + right_value
            for left_value, right_value in zip(block_quality(left_block), block_quality(right_block))
        )
        options: list[tuple[tuple[int, int], dict[str, Any], dict[str, Any]]] = []
        left_center = center_by_id.get(int(left_item["center_id"]), {})
        right_center = center_by_id.get(int(right_item["center_id"]), {})

        # Move the first two segments of the right block into the left block:
        # 5+7 -> 7+5, 3+5 -> 5+3, etc.  This keeps both lengths odd and below
        # the upgrade threshold while letting the boundary snap to a better
        # local extreme.
        left_len = len(left_indices) + 2
        right_len = len(right_indices) - 2
        if left_len in allowed_rebalance_lengths and right_len in allowed_rebalance_lengths:
            new_left = legal_rebalanced_block(
                center=left_center,
                original_block=left_block,
                segment_indices=combined[:left_len],
                role="left_absorbed_right_prefix",
            )
            new_right = legal_rebalanced_block(
                center=right_center,
                original_block=right_block,
                segment_indices=combined[left_len:],
                role="right_donated_prefix",
            )
            if new_left is not None and new_right is not None and str(new_left["direction"]) != str(new_right["direction"]):
                new_quality = tuple(
                    left_value + right_value
                    for left_value, right_value in zip(block_quality(new_left), block_quality(new_right))
                )
                if new_quality > old_quality:
                    options.append((new_quality, new_left, new_right))

        # Symmetric case: move the last two segments of the left block into the
        # right block when that creates cleaner endpoints.
        left_len = len(left_indices) - 2
        right_len = len(right_indices) + 2
        if left_len in allowed_rebalance_lengths and right_len in allowed_rebalance_lengths:
            new_left = legal_rebalanced_block(
                center=left_center,
                original_block=left_block,
                segment_indices=combined[:left_len],
                role="left_donated_suffix",
            )
            new_right = legal_rebalanced_block(
                center=right_center,
                original_block=right_block,
                segment_indices=combined[left_len:],
                role="right_absorbed_left_suffix",
            )
            if new_left is not None and new_right is not None and str(new_left["direction"]) != str(new_right["direction"]):
                new_quality = tuple(
                    left_value + right_value
                    for left_value, right_value in zip(block_quality(new_left), block_quality(new_right))
                )
                if new_quality > old_quality:
                    options.append((new_quality, new_left, new_right))

        if not options:
            return None
        options.sort(key=lambda item: item[0], reverse=True)
        return options[0][1], options[0][2]

    def rebalance_parent_split_items(items: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        rows = [dict(item) for item in items]
        rebalance_count = 0
        for _ in range(max(1, len(rows) * 2)):
            changed = False
            pos = 0
            while pos < len(rows) - 1:
                rebalanced = try_rebalance_adjacent_blocks(rows[pos], rows[pos + 1])
                if rebalanced is None:
                    pos += 1
                    continue
                left_block, right_block = rebalanced
                rebalance_count += 1
                rows[pos]["block"] = left_block
                rows[pos + 1]["block"] = right_block
                rows[pos]["rebalance_boundary_id"] = rebalance_count
                rows[pos + 1]["rebalance_boundary_id"] = rebalance_count
                changed = True
                pos += 2
            if not changed:
                break
        return rows, rebalance_count

    rebalance_boundary_count = 0

    for parent in parent_rows:
        parent_id = int(parent["parent_trend_id"])
        local_centers = sorted(
            (center_by_id[int(center_id)] for center_id in parent.get("center_ids") or [] if int(center_id) in center_by_id),
            key=lambda center: (
                int(center.get("start_seg_idx", center.get("start_pos", 0))),
                int(center.get("end_seg_idx", center.get("end_pos", 0))),
                int(center["center_id"]),
            ),
        )
        parent_start = int(parent.get("start_seg_idx", local_centers[0].get("start_seg_idx", 0) if local_centers else 0))
        parent_end = int(parent.get("end_seg_idx", local_centers[-1].get("end_seg_idx", parent_start) if local_centers else parent_start))

        split_items: list[dict[str, Any]] = []
        for center in local_centers:
            center_id = int(center["center_id"])
            audit = split_audit_by_center_id.get(center_id)
            blocks = []
            if audit and audit.get("can_fully_split") and audit.get("best_solutions"):
                blocks = [dict(block) for block in (audit.get("best_solutions") or [{}])[0].get("blocks") or []]
            if int(center.get("segment_count") or 0) < 9 or not blocks:
                continue
            for block in sorted(blocks, key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]))):
                split_items.append({"center_id": center_id, "block": dict(block)})
        rebalanced_items, parent_rebalance_count = rebalance_parent_split_items(split_items)
        rebalance_boundary_base = int(rebalance_boundary_count)
        rebalance_boundary_count += int(parent_rebalance_count)
        adjusted_blocks_by_center_id: dict[int, list[dict[str, Any]]] = {}
        for item in rebalanced_items:
            block = dict(item["block"])
            if item.get("rebalance_boundary_id") is not None:
                block["rebalance_boundary_id"] = rebalance_boundary_base + int(item["rebalance_boundary_id"])
            adjusted_blocks_by_center_id.setdefault(int(item["center_id"]), []).append(block)

        cursor = int(parent_start)
        residual_id = 0
        for center in local_centers:
            center_id = int(center["center_id"])
            blocks = adjusted_blocks_by_center_id.get(center_id, [])
            if int(center.get("segment_count") or 0) < 9 or not blocks:
                continue

            blocks.sort(key=lambda block: (int(block["start_seg_idx"]), int(block["end_seg_idx"])))
            split_start = int(blocks[0]["start_seg_idx"])
            split_end = int(blocks[-1]["end_seg_idx"])
            if cursor <= split_start - 1:
                residual = add_stage1_trend(
                    parent_id=parent_id,
                    source_type="parent_residual",
                    start_seg_idx=cursor,
                    end_seg_idx=split_start - 1,
                    label=f"P{parent_id}.R{residual_id}",
                )
                if residual is not None:
                    residual_units = [
                        original_center_units[int(row["center_id"])]
                        for row in local_centers
                        if int(row["center_id"]) not in replaced_center_ids
                        and int(row.get("segment_count") or 0) < 9
                        and int(row.get("start_seg_idx", row.get("start_pos", 0))) >= int(residual["start_seg_idx"])
                        and int(row.get("end_seg_idx", row.get("end_pos", 0))) <= int(residual["end_seg_idx"])
                    ]
                    attach_pending_groups(residual, residual_units)
                    residual_id += 1

            for block in blocks:
                block_id = int(block.get("solution_block_id", block.get("candidate_id", 0)))
                add_stage1_trend(
                    parent_id=parent_id,
                    source_type="upgrade_a_split",
                    source_center_id=center_id,
                    source_block_id=block_id,
                    start_seg_idx=int(block["start_seg_idx"]),
                    end_seg_idx=int(block["end_seg_idx"]),
                    segment_indices=block.get("segment_indices") or [],
                    direction=str(block.get("direction") or ""),
                    label=f"C{center_id}.{block_id}",
                    extra={
                        "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
                        "strict_endpoint_extreme_level": str(block.get("strict_endpoint_extreme_level") or ""),
                        "rebalance_applied": bool(block.get("rebalance_applied")),
                        "rebalance_role": str(block.get("rebalance_role") or ""),
                        "rebalance_boundary_id": (
                            int(block["rebalance_boundary_id"]) if block.get("rebalance_boundary_id") is not None else None
                        ),
                        "rebalance_original_segment_indices": [
                            int(idx) for idx in block.get("rebalance_original_segment_indices") or []
                        ],
                    },
                )
            replaced_center_ids.add(center_id)
            cursor = split_end + 1

        if cursor <= parent_end:
            source_type = "unchanged_parent" if cursor == parent_start and not stage1_by_parent.get(parent_id) else "parent_residual"
            residual = add_stage1_trend(
                parent_id=parent_id,
                source_type=source_type,
                start_seg_idx=cursor,
                end_seg_idx=parent_end,
                label=(f"P{parent_id}" if source_type == "unchanged_parent" else f"P{parent_id}.R{residual_id}"),
            )
            if residual is not None:
                residual_units = [
                    original_center_units[int(row["center_id"])]
                    for row in local_centers
                    if int(row["center_id"]) not in replaced_center_ids
                    and int(row.get("start_seg_idx", row.get("start_pos", 0))) >= int(residual["start_seg_idx"])
                    and int(row.get("end_seg_idx", row.get("end_pos", 0))) <= int(residual["end_seg_idx"])
                ]
                attach_pending_groups(residual, residual_units)

    def center_third_bsp_in_interval(
        center: Mapping[str, Any],
        *,
        interval_start_seg_idx: int,
        interval_end_seg_idx: int,
    ) -> dict[str, Any] | None:
        zd = float(center.get("zd", 0.0))
        zg = float(center.get("zg", zd))
        scan_start = max(
            int(interval_start_seg_idx),
            int(center.get("core_end_seg_idx", center.get("start_seg_idx", interval_start_seg_idx))),
        )
        ordered_indices = present_indices(scan_start, interval_end_seg_idx)
        for offset, segment_idx in enumerate(ordered_indices[:-1]):
            segment = segment_by_idx.get(int(segment_idx))
            if segment is None:
                continue
            direction = _segment_direction_label(segment)
            endpoint = float(segment.get("p2", 0.0))

            if direction == "down" and endpoint < zd:
                for rebound_idx in ordered_indices[offset + 1 :]:
                    rebound = segment_by_idx.get(int(rebound_idx))
                    if rebound is None or _segment_direction_label(rebound) != "up":
                        continue
                    if _seg_high(rebound) < zd:
                        return {
                            "event_type": "third_bsp",
                            "bsp_type": "third_sell",
                            "center_id": int(center["center_id"]),
                            "center_zd": float(zd),
                            "center_zg": float(zg),
                            "leave_seg_idx": int(segment_idx),
                            "pivot_seg_idx": int(rebound_idx),
                            "pivot_price": float(rebound.get("p2", _seg_high(rebound))),
                            "rule": "endpoint_breaks_below_zd_then_rebound_high_stays_below_zd",
                        }
                    break

            if direction == "up" and endpoint > zg:
                for pullback_idx in ordered_indices[offset + 1 :]:
                    pullback = segment_by_idx.get(int(pullback_idx))
                    if pullback is None or _segment_direction_label(pullback) != "down":
                        continue
                    if _seg_low(pullback) > zg:
                        return {
                            "event_type": "third_bsp",
                            "bsp_type": "third_buy",
                            "center_id": int(center["center_id"]),
                            "center_zd": float(zd),
                            "center_zg": float(zg),
                            "leave_seg_idx": int(segment_idx),
                            "pivot_seg_idx": int(pullback_idx),
                            "pivot_price": float(pullback.get("p2", _seg_low(pullback))),
                            "rule": "endpoint_breaks_above_zg_then_pullback_low_stays_above_zg",
                        }
                    break
        return None

    def contradictory_third_bsp_for_stage1_trend(stage1_trend: Mapping[str, Any]) -> dict[str, Any] | None:
        if str(stage1_trend.get("source_type")) not in {"unchanged_parent", "parent_residual"}:
            return None
        direction = str(stage1_trend.get("direction") or "")
        if direction not in {"up", "down"}:
            return None
        trend_start = int(stage1_trend["start_seg_idx"])
        trend_end = int(stage1_trend["end_seg_idx"])
        parent_id = int(stage1_trend["parent_trend_id"])
        for center in centers_by_parent.get(parent_id, []):
            center_id = int(center["center_id"])
            if center_id in replaced_center_ids:
                continue
            if int(center.get("start_seg_idx", center.get("start_pos", trend_start))) < trend_start:
                continue
            if int(center.get("end_seg_idx", center.get("end_pos", trend_end))) > trend_end:
                continue
            event = center_third_bsp_in_interval(
                center,
                interval_start_seg_idx=trend_start,
                interval_end_seg_idx=trend_end,
            )
            if event is None:
                continue
            if direction == "up" and str(event["bsp_type"]) == "third_sell":
                return event
            if direction == "down" and str(event["bsp_type"]) == "third_buy":
                return event
        return None

    third_bsp_refinement_events: list[dict[str, Any]] = []

    def refine_stage1_trends_by_third_bsp(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        refined: list[dict[str, Any]] = []
        for row in rows:
            trend = dict(row)
            event = contradictory_third_bsp_for_stage1_trend(trend)
            if event is None:
                refined.append(trend)
                continue
            center = center_by_id.get(int(event["center_id"]), {})
            eval_result = _evaluate_l0_simple_walk_split_domain(
                center=center,
                domain_segment_indices=trend.get("segment_indices") or present_indices(int(trend["start_seg_idx"]), int(trend["end_seg_idx"])),
                segment_by_idx=segment_by_idx,
                allowed_block_lengths=tuple(sorted(allowed_rebalance_lengths)),
                max_solutions=1,
                mode="third_bsp_refined_stage1_trend",
            )
            if not eval_result.get("can_fully_split") or not eval_result.get("best_solutions"):
                trend["third_bsp_trigger"] = dict(event)
                trend["third_bsp_refinement_status"] = "unresolved_no_legal_full_cover"
                refined.append(trend)
                continue

            event_id = len(third_bsp_refinement_events)
            event_row = {
                **dict(event),
                "third_bsp_refinement_event_id": int(event_id),
                "parent_trend_id": int(trend["parent_trend_id"]),
                "source_stage1_label": str(trend["label"]),
                "source_stage1_start_seg_idx": int(trend["start_seg_idx"]),
                "source_stage1_end_seg_idx": int(trend["end_seg_idx"]),
                "rule": "contradictory_third_buy_sell_inside_ordinary_stage1_trend_triggers_local_simple_walk_split",
            }
            third_bsp_refinement_events.append(event_row)
            for block_id, block in enumerate((eval_result["best_solutions"][0].get("blocks") or [])):
                indices = segment_indices_present(block.get("segment_indices") or [])
                if not indices:
                    continue
                start_idx, end_idx = int(indices[0]), int(indices[-1])
                start_price, end_price = endpoints(start_idx, end_idx)
                child = {
                    **trend,
                    "source_type": "third_bsp_refined",
                    "source_stage1_type": str(trend.get("source_type") or ""),
                    "source_stage1_label": str(trend["label"]),
                    "source_block_id": int(block_id),
                    "source_center_id": None,
                    "label": f"{trend['label']}.B{block_id}",
                    "start_seg_idx": int(start_idx),
                    "end_seg_idx": int(end_idx),
                    "segment_indices": indices,
                    "segment_count": int(len(indices)),
                    "start_point_pos": int(start_idx) - 1,
                    "end_point_pos": int(end_idx),
                    "start_price": float(start_price),
                    "end_price": float(end_price),
                    "direction": str(block.get("direction") or direction_from_endpoints(start_idx, end_idx)),
                    "pending_ggdd_overlap_group_ids": [],
                    "third_bsp_trigger": dict(event_row),
                    "third_bsp_refinement_status": "split",
                    "third_bsp_refinement_event_id": int(event_id),
                    "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
                    "strict_endpoint_extreme_level": str(block.get("strict_endpoint_extreme_level") or ""),
                    "rule": "ordinary_stage1_trend_split_by_internal_contradictory_third_bsp",
                }
                refined.append(child)
        return refined

    stage1_trends = refine_stage1_trends_by_third_bsp(stage1_trends)
    pending_groups = []
    for trend_id, trend in enumerate(stage1_trends):
        trend["stage1_trend_id"] = int(trend_id)
        trend["pending_ggdd_overlap_group_ids"] = []
        if str(trend.get("source_type")) == "upgrade_a_split":
            continue
        parent_id = int(trend["parent_trend_id"])
        residual_units = [
            original_center_units[int(row["center_id"])]
            for row in centers_by_parent.get(parent_id, [])
            if int(row["center_id"]) not in replaced_center_ids
            and int(row.get("segment_count") or 0) < 9
            and int(row.get("start_seg_idx", row.get("start_pos", 0))) >= int(trend["start_seg_idx"])
            and int(row.get("end_seg_idx", row.get("end_pos", 0))) <= int(trend["end_seg_idx"])
        ]
        attach_pending_groups(trend, residual_units)

    return {
        "schema_version": "l0_stage1_same_level_after_upgrade_a_v1",
        "rules": {
            "source": "frozen_parent_internal_centers_plus_completed_upgrade_a_simple_walk_split",
            "stage1": "land_completed_segment_count_gte_9_center_splits_into_parent_intervals",
            "not_done": "do_not_split_gg_dd_overlap_structures_in_this_stage",
            "pending": "mark_stage1_residual_trends_that_still_contain_adjacent_existing_centers_with_gg_dd_overlap",
            "rebalance": "adjacent_completed_upgrade_a_blocks_may_shift_two_boundary_segments_when_both_blocks_remain_3_5_7_odd_legal_and_endpoint_extremes_improve",
            "third_bsp_refinement": "ordinary_parent_or_residual_trend_with_internal_contradictory_third_bsp_is_split_into_3_5_7_simple_walks_when_fully_coverable",
            "parent_boundary": "frozen_read_only",
            "no_rescan": "do_not_rescan_l0_segments_or_recreate_parent_trends",
        },
        "parent_trend_count": int(len(parent_rows)),
        "stage1_trend_count": int(len(stage1_trends)),
        "upgrade_a_split_trend_count": int(sum(row["source_type"] == "upgrade_a_split" for row in stage1_trends)),
        "parent_residual_trend_count": int(sum(row["source_type"] == "parent_residual" for row in stage1_trends)),
        "unchanged_parent_trend_count": int(sum(row["source_type"] == "unchanged_parent" for row in stage1_trends)),
        "third_bsp_refined_trend_count": int(sum(row["source_type"] == "third_bsp_refined" for row in stage1_trends)),
        "third_bsp_refinement_event_count": int(len(third_bsp_refinement_events)),
        "pending_ggdd_overlap_stage1_trend_count": int(
            sum(bool(row["pending_ggdd_overlap_group_ids"]) for row in stage1_trends)
        ),
        "pending_ggdd_overlap_group_count": int(len(pending_groups)),
        "rebalance_boundary_count": int(rebalance_boundary_count),
        "stage1_trends": stage1_trends,
        "third_bsp_refinement_events": third_bsp_refinement_events,
        "pending_ggdd_overlap_groups": pending_groups,
        "parent_trend_centers": parent_rows,
        "preliminary_trends": [dict(row) for row in internal_center_payload.get("preliminary_trends") or []],
        "segments": [dict(segment) for segment in internal_center_payload.get("segments") or []],
    }


def split_l0_stage1_pending_ggdd_parent_trends(
    internal_center_payload: Mapping[str, Any],
    stage1_payload: Mapping[str, Any],
    *,
    allowed_block_lengths: Sequence[int] = (3, 5, 7),
    max_solutions_per_trend: int = 3,
) -> dict[str, Any]:
    """Audit-only split for red/pending parent trends after stage1 is frozen.

    This function does not mutate the stage1 result.  It only finds stage1
    unchanged-parent / parent-residual rows marked with pending GG/DD overlap
    and tries to cover each whole row by legal 3/5/7 same-level walks.
    """
    segment_by_idx = {
        int(segment["idx"]): dict(segment) for segment in stage1_payload.get("segments") or internal_center_payload.get("segments") or []
    }
    centers = [dict(center) for center in internal_center_payload.get("centers") or []]
    center_by_id = {int(center["center_id"]): center for center in centers if center.get("center_id") is not None}
    pending_group_by_id = {
        int(group["pending_ggdd_overlap_group_id"]): dict(group)
        for group in stage1_payload.get("pending_ggdd_overlap_groups") or []
        if group.get("pending_ggdd_overlap_group_id") is not None
    }
    red_source_types = {"unchanged_parent", "parent_residual"}
    red_parent_splits: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []

    for trend in stage1_payload.get("stage1_trends") or []:
        row = dict(trend)
        pending_group_ids = [int(value) for value in row.get("pending_ggdd_overlap_group_ids") or []]
        if not pending_group_ids or str(row.get("source_type")) not in red_source_types:
            continue
        pending_groups = [pending_group_by_id[group_id] for group_id in pending_group_ids if group_id in pending_group_by_id]
        center_ids = [
            int(center_id)
            for group in pending_groups
            for center_id in group.get("center_ids") or []
            if int(center_id) in center_by_id
        ]
        representative_center = center_by_id.get(center_ids[0]) if center_ids else {}
        segment_indices = [
            int(idx)
            for idx in row.get("segment_indices") or range(int(row["start_seg_idx"]), int(row["end_seg_idx"]) + 1)
            if int(idx) in segment_by_idx
        ]
        # B-class GG/DD overlap cannot be passed by one large legal swing.
        # Stage3 is allowed to use 9-seg child walks and short residuals, but
        # it must prefer real extreme endpoints and must not let one child walk
        # swallow multiple centers from the same pending GG/DD chain.
        source_type = str(row.get("source_type") or "")
        raw_block_lengths: list[int] = [int(length) for length in allowed_block_lengths]
        if source_type == "parent_residual":
            raw_block_lengths.append(9)
        bounded_lengths = tuple(
            sorted(
                {
                    int(length)
                    for length in raw_block_lengths
                    if int(length) >= 3 and int(length) % 2 == 1
                }
            )
        )
        if not bounded_lengths:
            bounded_lengths = (3, 5, 7, 9) if source_type == "parent_residual" else (3, 5, 7)
        pending_center_groups: list[list[dict[str, Any]]] = []
        for group in pending_groups:
            group_centers = [
                center_by_id[int(center_id)]
                for center_id in group.get("center_ids") or []
                if int(center_id) in center_by_id
            ]
            if group_centers:
                pending_center_groups.append(group_centers)

        row_centers = sorted(
            [
                center
                for center in centers
                if int(center.get("parent_trend_id", -1)) == int(row.get("parent_trend_id", -1))
                if int(row["start_seg_idx"]) <= int(center.get("start_seg_idx", center.get("start_pos", 0)))
                if int(center.get("end_seg_idx", center.get("end_pos", 0))) <= int(row["end_seg_idx"])
            ],
            key=lambda center: (
                int(center.get("start_seg_idx", center.get("start_pos", 0))),
                int(center.get("end_seg_idx", center.get("end_pos", 0))),
                int(center.get("center_id", -1)),
            ),
        )

        def same_direction_escape_center_after_single_overlap_chain() -> dict[str, Any] | None:
            """Keep the parent intact when a local GG/DD overlap has already escaped.

            If one GG/DD overlap chain is followed by a later center that has
            fully escaped in the parent direction, the overlap is a local
            consolidation inside the same trend, not a reason to fragment the
            whole parent into alternating BB/GG child walks.
            """
            if source_type != "unchanged_parent" or len(pending_groups) != 1:
                return None
            group = pending_groups[0]
            group_center_ids = {int(center_id) for center_id in group.get("center_ids") or []}
            if not group_center_ids:
                return None
            group_centers = [center_by_id[center_id] for center_id in group_center_ids if center_id in center_by_id]
            if not group_centers:
                return None
            group_end = max(int(center.get("end_seg_idx", center.get("end_pos", 0))) for center in group_centers)
            group_dd = float(group.get("dd", min(float(center.get("zd", 0.0)) for center in group_centers)))
            group_gg = float(group.get("gg", max(float(center.get("zg", 0.0)) for center in group_centers)))
            source_direction = str(row.get("direction") or "")
            for later_center in row_centers:
                if int(later_center.get("center_id", -1)) in group_center_ids:
                    continue
                if int(later_center.get("start_seg_idx", later_center.get("start_pos", 0))) <= group_end:
                    continue
                if source_direction == "up" and float(later_center.get("zd", later_center.get("range_low", 0.0))) > group_gg:
                    return {
                        "escape_center_id": int(later_center.get("center_id", -1)),
                        "escape_center_start_seg_idx": int(later_center.get("start_seg_idx", later_center.get("start_pos", 0))),
                        "escape_center_end_seg_idx": int(later_center.get("end_seg_idx", later_center.get("end_pos", 0))),
                        "escape_relation": "later_center_zd_above_overlap_chain_gg",
                    }
                if source_direction == "down" and float(later_center.get("zg", later_center.get("range_high", 0.0))) < group_dd:
                    return {
                        "escape_center_id": int(later_center.get("center_id", -1)),
                        "escape_center_start_seg_idx": int(later_center.get("start_seg_idx", later_center.get("start_pos", 0))),
                        "escape_center_end_seg_idx": int(later_center.get("end_seg_idx", later_center.get("end_pos", 0))),
                        "escape_relation": "later_center_zg_below_overlap_chain_dd",
                    }
            return None

        local_overlap_escape = same_direction_escape_center_after_single_overlap_chain()

        def candidate_allowed(candidate: Mapping[str, Any]) -> bool:
            # A same-level child walk must actually move in its labeled
            # direction.  Earlier versions only required first/last segment to
            # have the same direction, which allowed ugly pseudo "down" blocks
            # whose end price was higher than their start price inside GG/DD
            # overlap parents.  Such blocks should not force a split; the
            # original parent swing is better kept intact until a real reverse
            # block appears.
            if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                return False
            for group_centers in pending_center_groups:
                covered_count = sum(
                    int(_candidate_covers_center(candidate, center))
                    for center in group_centers
                )
                if covered_count >= 2:
                    return False
            return True

        solution_limit = max(50, int(max_solutions_per_trend) * 20)
        eval_result = _evaluate_l0_simple_walk_split_domain(
            center=representative_center or {"center_id": -1, "parent_trend_id": int(row.get("parent_trend_id", -1))},
            domain_segment_indices=segment_indices,
            segment_by_idx=segment_by_idx,
            allowed_block_lengths=bounded_lengths,
            max_solutions=solution_limit,
            mode="pending_ggdd_bounded_simple_walk_split_audit",
            min_endpoint_extreme_score=0,
            candidate_filter=candidate_allowed,
        )
        base = {
            "source_stage1_trend_id": int(row["stage1_trend_id"]),
            "source_stage1_label": str(row["label"]),
            "source_stage1_type": str(row.get("source_type") or ""),
            "parent_trend_id": int(row.get("parent_trend_id", -1)),
            "source_direction": str(row.get("direction") or ""),
            "source_start_seg_idx": int(row["start_seg_idx"]),
            "source_end_seg_idx": int(row["end_seg_idx"]),
            "source_segment_count": int(row.get("segment_count") or len(segment_indices)),
            "pending_ggdd_overlap_group_ids": pending_group_ids,
            "pending_center_ids": center_ids,
            "pending_unit_labels": [
                str(label)
                for group in pending_groups
                for label in group.get("unit_labels") or []
            ],
            "parent_boundary_unchanged": True,
        }
        if local_overlap_escape is not None:
            # 旧版把“单个 GG/DD 重叠链后续已经顺势逃逸”当作直接放行理由，
            # 会导致部分 B 类复杂父段完全不拆。现在只把它作为审计信息：
            # 真正是否拆仍交给 bounded simple-walk 方案选择。这样只调整
            # GG/DD B 类逻辑，不触碰已冻结的 A 类 >=9seg 拆分。
            base["local_overlap_escape"] = local_overlap_escape
        best_solution = _select_best_bounded_ggdd_solution(
            full_domain_eval=eval_result,
            center=representative_center or {"center_id": -1, "parent_trend_id": int(row.get("parent_trend_id", -1))},
            domain_segment_indices=segment_indices,
            segment_by_idx=segment_by_idx,
            allowed_block_lengths=bounded_lengths,
            max_solutions=solution_limit,
            candidate_filter=candidate_allowed,
            max_short_residual_segments=2,
            protected_centers=[
                center_by_id[int(center_id)]
                for center_id in center_ids
                if int(center_id) in center_by_id
            ],
        )
        coverage_type = str(
            (best_solution or {}).get("coverage_type") or "full_bounded_ggdd_simple_walks"
        )
        uncovered_segment_indices = [
            int(idx) for idx in (best_solution or {}).get("uncovered_segment_indices") or []
        ]

        if best_solution is None:
            unresolved.append(
                {
                    **base,
                    "can_split": False,
                    "unresolved_reason": str(eval_result.get("unresolved_reason") or "no_legal_full_cover"),
                    "legal_simple_walk_candidate_count": int(eval_result.get("legal_simple_walk_candidate_count") or 0),
                }
            )
            continue

        split_blocks: list[dict[str, Any]] = []
        for block_id, block in enumerate(best_solution.get("blocks") or []):
            block_indices = [int(idx) for idx in block.get("segment_indices") or [] if int(idx) in segment_by_idx]
            if not block_indices:
                continue
            start_idx, end_idx = int(block_indices[0]), int(block_indices[-1])
            start_segment = segment_by_idx[start_idx]
            end_segment = segment_by_idx[end_idx]
            split_blocks.append(
                {
                    "block_id": int(block_id),
                    "label": f"{row['label']}.G{block_id}",
                    "start_seg_idx": int(start_idx),
                    "end_seg_idx": int(end_idx),
                    "segment_indices": block_indices,
                    "segment_count": int(len(block_indices)),
                    "direction": str(block.get("direction") or ""),
                    "start_price": float(start_segment.get("p1", _seg_low(start_segment))),
                    "end_price": float(end_segment.get("p2", _seg_high(end_segment))),
                    "start_is_expected_extreme": bool(block.get("start_is_expected_extreme")),
                    "end_is_expected_extreme": bool(block.get("end_is_expected_extreme")),
                    "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
                    "strict_endpoint_extreme_level": str(block.get("strict_endpoint_extreme_level") or ""),
                    "pivot_window_count": int(block.get("pivot_window_count") or 0),
                }
            )
        red_parent_splits.append(
            {
                **base,
                "can_split": True,
                "split_block_count": int(len(split_blocks)),
                "split_block_ranges": [[int(block["start_seg_idx"]), int(block["end_seg_idx"])] for block in split_blocks],
                "split_segment_counts": [int(block["segment_count"]) for block in split_blocks],
                "split_directions": [str(block["direction"]) for block in split_blocks],
                "best_solution_score": int(best_solution.get("score") or 0),
                "best_solution_strict_endpoint_extreme_score": int(best_solution.get("strict_endpoint_extreme_score") or 0),
                "legal_simple_walk_candidate_count": int(eval_result.get("legal_simple_walk_candidate_count") or 0),
                "full_solution_count": int(eval_result.get("full_solution_count") or 0),
                "coverage_type": coverage_type,
                "uncovered_segment_indices": uncovered_segment_indices,
                "weak_endpoint_segment_count": int(best_solution.get("weak_endpoint_segment_count") or 0),
                "weak_endpoint_block_count": int(best_solution.get("weak_endpoint_block_count") or 0),
                "bounded_ggdd_rank": [int(value) for value in best_solution.get("bounded_ggdd_rank") or []],
                "split_blocks": split_blocks,
                "rule": "audit_only_split_red_pending_parent_trend_by_bounded_ggdd_simple_walks",
            }
        )

    return {
        "schema_version": "l0_stage1_pending_ggdd_parent_split_audit_v1",
        "rules": {
            "source": "frozen_stage1_same_level_after_upgrade_a",
            "scope": "only_stage1_unchanged_parent_or_parent_residual_with_pending_ggdd_overlap",
            "split": "audit_only_ggdd_overlap_bounded_simple_walk_blocks",
            "block_lengths": {
                "unchanged_parent": [3, 5, 7],
                "parent_residual": [3, 5, 7, 9],
            },
            "endpoint_rule": "strict_endpoint_extremes_preferred_short_residual_allowed",
            "candidate_reject": "block_must_not_cover_multiple_centers_from_same_pending_ggdd_group_and_child_walk_favorable_move_must_be_positive",
            "local_overlap_escape": "single_ggdd_overlap_chain_followed_by_later_same_direction_escape_center_is_audit_only_not_a_split_bypass",
            "original_stage1": "not_mutated",
            "exclude": "third_bsp_refined_and_upgrade_a_split_rows_are_not_red_parent_trends",
        },
        "stage1_trend_count": int(len(stage1_payload.get("stage1_trends") or [])),
        "red_parent_trend_count": int(len(red_parent_splits) + len(unresolved)),
        "split_red_parent_trend_count": int(len(red_parent_splits)),
        "unresolved_red_parent_trend_count": int(len(unresolved)),
        "split_block_count": int(sum(int(row["split_block_count"]) for row in red_parent_splits)),
        "red_parent_splits": red_parent_splits,
        "unresolved_red_parent_trends": unresolved,
        "stage1_trends": [dict(row) for row in stage1_payload.get("stage1_trends") or []],
        "pending_ggdd_overlap_groups": [dict(row) for row in stage1_payload.get("pending_ggdd_overlap_groups") or []],
        "segments": [dict(row) for row in stage1_payload.get("segments") or internal_center_payload.get("segments") or []],
    }


def audit_l0_stage3_mixed_fragment_recomposition(
    stage3_payload: Mapping[str, Any],
    *,
    first_block_max_length: int = 13,
    child_block_lengths: Sequence[int] = (3, 5, 7),
) -> dict[str, Any]:
    """Audit-only local recomposition for non-GG/DD mixed fragments.

    This pass is deliberately after Stage3 GG/DD splitting and never mutates
    those red splits.  It only proposes a new overlay for mixed runs like:

    parent_residual -> upgrade_a_split* -> parent_residual? ->
    third_bsp_refined* -> parent_residual?

    The intent is to repair visually scattered same-level fragments by using
    actual swing extremes.  The first impulse block may be longer; subsequent
    blocks are bounded odd simple walks.
    """
    segment_by_idx = {
        int(segment["idx"]): dict(segment)
        for segment in stage3_payload.get("segments") or []
        if segment.get("idx") is not None
    }
    stage1_trends = [
        dict(row)
        for row in stage3_payload.get("stage1_trends") or []
        if row.get("stage1_trend_id") is not None
    ]
    stage1_trends.sort(key=lambda row: int(row.get("start_seg_idx", 0)))
    protected_stage1_ids = {
        int(row["source_stage1_trend_id"])
        for row in stage3_payload.get("red_parent_splits") or []
        if row.get("source_stage1_trend_id") is not None
    }

    def source_type(row: Mapping[str, Any]) -> str:
        return str(row.get("source_type") or "")

    def protected(row: Mapping[str, Any]) -> bool:
        return int(row.get("stage1_trend_id", -1)) in protected_stage1_ids

    def contiguous(rows: Sequence[Mapping[str, Any]]) -> bool:
        if not rows:
            return False
        for left, right in zip(rows, rows[1:]):
            if int(left["end_seg_idx"]) + 1 != int(right["start_seg_idx"]):
                return False
        return True

    recompositions: list[dict[str, Any]] = []
    i = 0
    while i < len(stage1_trends) - 1:
        row = stage1_trends[i]
        if source_type(row) != "parent_residual" or protected(row):
            i += 1
            continue
        next_row = stage1_trends[i + 1]
        if source_type(next_row) != "upgrade_a_split" or protected(next_row):
            i += 1
            continue

        j = i + 1
        upgrade_center_ids: set[int] = set()
        while j < len(stage1_trends) and source_type(stage1_trends[j]) == "upgrade_a_split" and not protected(stage1_trends[j]):
            if stage1_trends[j].get("source_center_id") is not None:
                upgrade_center_ids.add(int(stage1_trends[j]["source_center_id"]))
            j += 1

        if j < len(stage1_trends) and source_type(stage1_trends[j]) == "parent_residual" and not protected(stage1_trends[j]):
            j += 1

        third_bsp_count = 0
        while j < len(stage1_trends) and source_type(stage1_trends[j]) == "third_bsp_refined" and not protected(stage1_trends[j]):
            third_bsp_count += 1
            j += 1

        if third_bsp_count and j < len(stage1_trends) and source_type(stage1_trends[j]) == "parent_residual" and not protected(stage1_trends[j]):
            j += 1

        domain_rows = stage1_trends[i:j]
        if not upgrade_center_ids or not third_bsp_count or len(domain_rows) < 4 or not contiguous(domain_rows):
            i += 1
            continue

        domain_indices = [
            int(idx)
            for idx in range(int(domain_rows[0]["start_seg_idx"]), int(domain_rows[-1]["end_seg_idx"]) + 1)
            if int(idx) in segment_by_idx
        ]
        solution = _select_mixed_fragment_recomposition_solution(
            domain_segment_indices=domain_indices,
            segment_by_idx=segment_by_idx,
            first_block_max_length=first_block_max_length,
            child_block_lengths=child_block_lengths,
        )
        if solution is None:
            i += 1
            continue

        split_blocks: list[dict[str, Any]] = []
        for block_id, block in enumerate(solution.get("blocks") or []):
            block_indices = [int(idx) for idx in block.get("segment_indices") or []]
            if not block_indices:
                continue
            start_idx, end_idx = int(block_indices[0]), int(block_indices[-1])
            start_segment = segment_by_idx[start_idx]
            end_segment = segment_by_idx[end_idx]
            split_blocks.append(
                {
                    "block_id": int(block_id),
                    "label": f"M{len(recompositions)}.{block_id}",
                    "start_seg_idx": int(start_idx),
                    "end_seg_idx": int(end_idx),
                    "segment_indices": block_indices,
                    "segment_count": int(len(block_indices)),
                    "direction": str(block.get("direction") or ""),
                    "start_price": float(start_segment.get("p1", _seg_low(start_segment))),
                    "end_price": float(end_segment.get("p2", _seg_high(end_segment))),
                    "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
                    "strict_endpoint_extreme_level": str(block.get("strict_endpoint_extreme_level") or ""),
                    "pivot_window_count": int(block.get("pivot_window_count") or 0),
                }
            )

        recompositions.append(
            {
                "mixed_recomposition_id": int(len(recompositions)),
                "source_stage1_trend_ids": [int(row["stage1_trend_id"]) for row in domain_rows],
                "source_stage1_labels": [str(row["label"]) for row in domain_rows],
                "source_types": [source_type(row) for row in domain_rows],
                "start_seg_idx": int(domain_indices[0]),
                "end_seg_idx": int(domain_indices[-1]),
                "segment_indices": domain_indices,
                "segment_count": int(len(domain_indices)),
                "split_block_count": int(len(split_blocks)),
                "split_block_ranges": [[int(block["start_seg_idx"]), int(block["end_seg_idx"])] for block in split_blocks],
                "split_segment_counts": [int(block["segment_count"]) for block in split_blocks],
                "split_directions": [str(block["direction"]) for block in split_blocks],
                "best_solution_score": int(solution.get("score") or 0),
                "best_solution_strict_endpoint_extreme_score": int(solution.get("strict_endpoint_extreme_score") or 0),
                "split_blocks": split_blocks,
                "rule": "audit_only_recompose_mixed_parent_residual_upgrade_a_third_bsp_fragments",
            }
        )
        i = max(i + 1, j - 1)

    return {
        "schema_version": "l0_stage3_mixed_fragment_recomposition_audit_v1",
        "rules": {
            "scope": "non_ggdd_mixed_parent_residual_upgrade_a_third_bsp_fragments_only",
            "protected": "existing_pending_ggdd_red_parent_splits_are_not_mutated_or_recomputed",
            "first_block": f"first_impulse_may_use_odd_length_up_to_{int(first_block_max_length)}",
            "child_blocks": [int(length) for length in child_block_lengths],
            "selection": "greedy_extreme_endpoint_swing_with_lookahead",
        },
        "mixed_recomposition_count": int(len(recompositions)),
        "mixed_recomposed_block_count": int(sum(row["split_block_count"] for row in recompositions)),
        "mixed_recompositions": recompositions,
        "stage3_payload": dict(stage3_payload),
    }


def audit_l0_stage4_non_frozen_third_bsp_recomposition(
    stage4_payload: Mapping[str, Any],
    *,
    allowed_block_lengths: Sequence[int] = (3, 5, 7, 9),
    max_block_count: int = 4,
    max_prefix_residual_segments: int = 2,
) -> dict[str, Any]:
    """Audit-only recomposition for non-frozen residual + third-BSP fragments.

    This pass runs after Stage3/Stage4 and treats all existing GG/DD red split
    source rows as frozen.  It only looks for contiguous runs:

    small non-frozen residual/unchanged row -> third_bsp_refined rows...

    The goal is to repair scattered third-BSP local fragments without touching
    the already-landed BB/GG same-level split blocks.
    """
    segment_by_idx = {
        int(segment["idx"]): dict(segment)
        for segment in stage4_payload.get("segments") or []
        if segment.get("idx") is not None
    }
    stage1_trends = [
        dict(row)
        for row in stage4_payload.get("stage1_trends") or []
        if row.get("stage1_trend_id") is not None
    ]
    stage1_trends.sort(key=lambda row: int(row.get("start_seg_idx", 0)))
    protected_stage1_ids = {
        int(row["source_stage1_trend_id"])
        for row in stage4_payload.get("red_parent_splits") or []
        if row.get("source_stage1_trend_id") is not None
    }
    mixed_stage1_ids = {
        int(stage1_id)
        for row in (stage4_payload.get("mixed_recomposition") or {}).get("mixed_recompositions") or []
        for stage1_id in row.get("source_stage1_trend_ids") or []
    }

    def source_type(row: Mapping[str, Any]) -> str:
        return str(row.get("source_type") or "")

    def protected(row: Mapping[str, Any]) -> bool:
        row_id = int(row.get("stage1_trend_id", -1))
        return row_id in protected_stage1_ids or row_id in mixed_stage1_ids

    def contiguous(rows: Sequence[Mapping[str, Any]]) -> bool:
        return bool(rows) and all(
            int(left["end_seg_idx"]) + 1 == int(right["start_seg_idx"])
            for left, right in zip(rows, rows[1:])
        )

    recompositions: list[dict[str, Any]] = []
    i = 0
    while i < len(stage1_trends) - 1:
        row = stage1_trends[i]
        if protected(row):
            i += 1
            continue
        if source_type(row) not in {"unchanged_parent", "parent_residual"}:
            i += 1
            continue
        if int(row.get("segment_count") or 0) > int(max_prefix_residual_segments):
            i += 1
            continue

        j = i + 1
        third_rows: list[dict[str, Any]] = []
        while j < len(stage1_trends) and source_type(stage1_trends[j]) == "third_bsp_refined" and not protected(stage1_trends[j]):
            third_rows.append(stage1_trends[j])
            j += 1
        if len(third_rows) < 3:
            i += 1
            continue

        domain_rows = [row, *third_rows]
        if not contiguous(domain_rows):
            i += 1
            continue
        domain_indices = [
            int(idx)
            for idx in range(int(domain_rows[0]["start_seg_idx"]), int(domain_rows[-1]["end_seg_idx"]) + 1)
            if int(idx) in segment_by_idx
        ]
        solution = _select_min_block_alternating_recomposition_solution(
            domain_segment_indices=domain_indices,
            segment_by_idx=segment_by_idx,
            allowed_block_lengths=allowed_block_lengths,
            max_block_count=max_block_count,
        )
        if solution is None:
            i += 1
            continue

        split_blocks: list[dict[str, Any]] = []
        for block_id, block in enumerate(solution.get("blocks") or []):
            block_indices = [int(idx) for idx in block.get("segment_indices") or []]
            if not block_indices:
                continue
            start_idx, end_idx = int(block_indices[0]), int(block_indices[-1])
            start_segment = segment_by_idx[start_idx]
            end_segment = segment_by_idx[end_idx]
            split_blocks.append(
                {
                    "block_id": int(block_id),
                    "label": f"T{len(recompositions)}.{block_id}",
                    "start_seg_idx": int(start_idx),
                    "end_seg_idx": int(end_idx),
                    "segment_indices": block_indices,
                    "segment_count": int(len(block_indices)),
                    "direction": str(block.get("direction") or ""),
                    "start_price": float(start_segment.get("p1", _seg_low(start_segment))),
                    "end_price": float(end_segment.get("p2", _seg_high(end_segment))),
                    "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
                    "strict_endpoint_extreme_level": str(block.get("strict_endpoint_extreme_level") or ""),
                    "pivot_window_count": int(block.get("pivot_window_count") or 0),
                }
            )

        recompositions.append(
            {
                "third_bsp_recomposition_id": int(len(recompositions)),
                "source_stage1_trend_ids": [int(row["stage1_trend_id"]) for row in domain_rows],
                "source_stage1_labels": [str(row["label"]) for row in domain_rows],
                "source_types": [source_type(row) for row in domain_rows],
                "start_seg_idx": int(domain_indices[0]),
                "end_seg_idx": int(domain_indices[-1]),
                "segment_indices": domain_indices,
                "segment_count": int(len(domain_indices)),
                "split_block_count": int(len(split_blocks)),
                "split_block_ranges": [[int(block["start_seg_idx"]), int(block["end_seg_idx"])] for block in split_blocks],
                "split_segment_counts": [int(block["segment_count"]) for block in split_blocks],
                "split_directions": [str(block["direction"]) for block in split_blocks],
                "best_solution_score": int(solution.get("score") or 0),
                "best_solution_strict_endpoint_extreme_score": int(solution.get("strict_endpoint_extreme_score") or 0),
                "split_blocks": split_blocks,
                "rule": "audit_only_recompose_non_frozen_residual_plus_third_bsp_fragments",
            }
        )
        i = max(i + 1, j)

    return {
        "schema_version": "l0_stage4_non_frozen_third_bsp_recomposition_audit_v1",
        "rules": {
            "scope": "small_non_frozen_parent_residual_or_unchanged_row_followed_by_third_bsp_refined_rows",
            "protected": "existing_stage3_ggdd_red_parent_splits_and_stage4_mixed_recompositions_are_not_mutated",
            "allowed_block_lengths": [int(length) for length in allowed_block_lengths],
            "max_block_count": int(max_block_count),
            "selection": "minimum_block_count_then_extreme_endpoint_score_then_favorable_move",
        },
        "third_bsp_recomposition_count": int(len(recompositions)),
        "third_bsp_recomposed_block_count": int(sum(row["split_block_count"] for row in recompositions)),
        "third_bsp_recompositions": recompositions,
        "stage4_payload": dict(stage4_payload),
    }


def classify_l0_same_level_walks(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "L0",
    center_core_segment_count: int = 4,
    internal_center_core_segment_count: int = 3,
) -> dict[str, Any]:
    """Run the stabilized L0 same-level decomposition rule chain.

    The function is the public, reusable entrypoint for arbitrary ordered L0
    segment data.  It keeps the proven staged behavior:

    1. stateful L0 centers -> preliminary parent trends;
    2. rescan centers inside frozen parents;
    3. upgrade-A >=9-seg center split;
    4. GG/DD overlap split, then freeze those blocks;
    5. non-frozen mixed-fragment and third-BSP recomposition between frozen blocks.

    Existing GG/DD split blocks are never recomputed by later passes.
    """
    ordered_segments = _ordered_segments(l0_segments)
    center_payload = detect_non_overlapping_l0_centers(
        ordered_segments,
        symbol=symbol,
        base_level=base_level,
        core_segment_count=center_core_segment_count,
    )
    classified = classify_l0_stateful_center_preliminary_trends(center_payload["centers"])
    bounded = assign_l0_midpoint_trend_extreme_boundaries(
        center_payload["segments"],
        classified["centers"],
        classified["trends"],
    )
    normalized = normalize_l0_extreme_boundary_trends(bounded["trends"])
    preliminary_trends = [dict(row) for row in normalized.get("trends") or []]

    parent_internal = rescan_l0_centers_within_preliminary_trends(
        center_payload["segments"],
        preliminary_trends,
        core_segment_count=internal_center_core_segment_count,
    )
    parent_internal["preliminary_trends"] = preliminary_trends
    parent_internal.setdefault("rules", {})["parent_boundary"] = "frozen_read_only"

    upgrade_a_split = audit_l0_complex_center_simple_walk_splits(parent_internal)
    stage1 = build_l0_stage1_same_level_trends_after_upgrade_a(parent_internal, upgrade_a_split)
    stage3 = split_l0_stage1_pending_ggdd_parent_trends(parent_internal, stage1)
    stage3["preliminary_trends"] = preliminary_trends
    stage3["view"] = "same_level_stage3_ggdd_frozen"

    mixed = audit_l0_stage3_mixed_fragment_recomposition(stage3)
    stage4 = {
        **stage3,
        "mixed_recomposition": {
            key: value for key, value in mixed.items() if key != "stage3_payload"
        },
        "view": "same_level_stage4_mixed_recomposition",
    }
    third = audit_l0_stage4_non_frozen_third_bsp_recomposition(stage4)
    stage5 = {
        **stage4,
        "third_bsp_recomposition": {
            key: value for key, value in third.items() if key != "stage4_payload"
        },
        "view": "same_level_stage5_third_bsp_recomposition",
    }

    final_payload = _build_l0_same_level_final_units(stage5)
    validation = _validate_l0_same_level_final_units(
        final_payload["final_units"],
        segment_by_idx={int(segment["idx"]): dict(segment) for segment in stage5.get("segments") or []},
    )
    l1_confirmation = confirm_l1_segments_from_l0_same_level_walks(
        {
            "segments": [dict(row) for row in stage5.get("segments") or []],
            "final_units": final_payload["final_units"],
        }
    )

    return {
        "schema_version": "l0_same_level_walks_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "rules": {
            "center_core_segment_count": int(center_core_segment_count),
            "internal_center_core_segment_count": int(internal_center_core_segment_count),
            "frozen_boundary": "stage3_ggdd_red_parent_splits_are_immutable_for_later_recomposition",
            "final_assembly": "stage1_rows_replaced_by_ggdd_splits_then_stage4_mixed_then_stage5_third_bsp_recomposition_then_physical_boundary_residual_isolation_then_short_uncovered_gap_absorption_then_one_seg_residual_neighbor_rebalance_then_terminal_real_extreme_rebalance_then_forward_endpoint_exception_recomposition",
            "ggdd_child_walk": "labeled_direction_must_have_positive_start_to_end_favorable_move",
            "l1_confirmation": "directly_map_l0_same_level_final_units_to_l1_ranges_without_endpoint_normalization_or_recomposition",
        },
        "segment_count": int(len(stage5.get("segments") or [])),
        "center_stage": {
            "center_count": int(center_payload.get("center_count") or len(center_payload.get("centers") or [])),
            "relation_counts": classified.get("relation_counts") or {},
            "raw_preliminary_trend_count": int(classified.get("trend_count") or 0),
            "normalized_preliminary_trend_count": int(normalized.get("trend_count") or len(preliminary_trends)),
        },
        "parent_internal": {key: value for key, value in parent_internal.items() if key not in {"segments"}},
        "upgrade_a_split": upgrade_a_split,
        "stage1": stage1,
        "stage3_ggdd": {key: value for key, value in stage3.items() if key not in {"segments"}},
        "stage4_mixed": stage4.get("mixed_recomposition") or {},
        "stage5_third_bsp": stage5.get("third_bsp_recomposition") or {},
        "preliminary_trends": preliminary_trends,
        "stage1_trends": [dict(row) for row in stage5.get("stage1_trends") or []],
        "red_parent_splits": [dict(row) for row in stage5.get("red_parent_splits") or []],
        "mixed_recomposition": stage5.get("mixed_recomposition") or {},
        "third_bsp_recomposition": stage5.get("third_bsp_recomposition") or {},
        "final_units": final_payload["final_units"],
        "final_walks": final_payload["final_walks"],
        "final_residuals": final_payload["final_residuals"],
        "final_boundary_pending_units": final_payload.get("final_boundary_pending_units") or [],
        "final_assembly_policy": final_payload.get("final_assembly_policy") or {},
        "final_assembly_repairs": final_payload.get("final_assembly_repairs") or [],
        "l1_confirmation": l1_confirmation,
        "confirmed_l1_segments": l1_confirmation["confirmed_l1_segments"],
        "candidate_l1_segments": l1_confirmation["candidate_l1_segments"],
        "confirmed_l1_count": int(l1_confirmation["confirmed_l1_count"]),
        "candidate_l1_count": int(l1_confirmation["candidate_l1_count"]),
        "frozen_boundaries": final_payload["frozen_boundaries"],
        "validation": validation,
        "segments": [dict(row) for row in stage5.get("segments") or []],
    }


def _block_to_final_unit(
    *,
    unit_id: int,
    label: str,
    source_layer: str,
    source_stage1_trend_ids: Sequence[int],
    block: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    frozen: bool = False,
) -> dict[str, Any]:
    segment_indices = [int(idx) for idx in block.get("segment_indices") or []]
    if not segment_indices:
        start_idx, end_idx = int(block["start_seg_idx"]), int(block["end_seg_idx"])
        segment_indices = [idx for idx in range(start_idx, end_idx + 1) if idx in segment_by_idx]
    start_idx, end_idx = int(segment_indices[0]), int(segment_indices[-1])
    start_segment = segment_by_idx[start_idx]
    end_segment = segment_by_idx[end_idx]
    direction = str(block.get("direction") or ("up" if float(end_segment["p2"]) >= float(start_segment["p1"]) else "down"))
    segment_count = int(len(segment_indices))
    return {
        "final_unit_id": int(unit_id),
        "label": str(label),
        "source_layer": str(source_layer),
        "source_stage1_trend_ids": [int(row_id) for row_id in source_stage1_trend_ids],
        "frozen": bool(frozen),
        "unit_type": "walk" if segment_count >= 3 and segment_count % 2 == 1 else "residual",
        "start_seg_idx": int(start_idx),
        "end_seg_idx": int(end_idx),
        "segment_indices": segment_indices,
        "segment_count": int(segment_count),
        "direction": direction,
        "start_price": float(start_segment.get("p1", _seg_low(start_segment))),
        "end_price": float(end_segment.get("p2", _seg_high(end_segment))),
        "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
        "strict_endpoint_extreme_level": str(block.get("strict_endpoint_extreme_level") or ""),
        "pivot_window_count": int(block.get("pivot_window_count") or 0),
        # The final unit is the user-facing trace point for a solver decision.
        # Preserve these fields when a shared partition profile rebuilt it.
        "partition_profile": str(block.get("partition_profile") or ""),
        "partition_endpoint_status": str(block.get("partition_endpoint_status") or ""),
    }


def _refresh_final_unit_from_candidate(
    unit: dict[str, Any],
    *,
    candidate: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    source_layer: str | None = None,
) -> None:
    """Rewrite an already-built final unit from a legal simple-walk candidate.

    This is used only in the final assembly layer for short uncovered gap
    absorption.  It does not alter Stage1, upgrade-A, or GG/DD split records.
    """
    segment_indices = [int(idx) for idx in candidate.get("segment_indices") or []]
    if not segment_indices:
        return
    start_idx, end_idx = int(segment_indices[0]), int(segment_indices[-1])
    start_segment = segment_by_idx[start_idx]
    end_segment = segment_by_idx[end_idx]
    unit.update(
        {
            "unit_type": "walk" if len(segment_indices) >= 3 and len(segment_indices) % 2 == 1 else "residual",
            "start_seg_idx": int(start_idx),
            "end_seg_idx": int(end_idx),
            "segment_indices": segment_indices,
            "segment_count": int(len(segment_indices)),
            "direction": str(candidate.get("direction") or unit.get("direction") or ""),
            "start_price": float(start_segment.get("p1", _seg_low(start_segment))),
            "end_price": float(end_segment.get("p2", _seg_high(end_segment))),
            "strict_endpoint_extreme_score": int(candidate.get("strict_endpoint_extreme_score") or 0),
            "strict_endpoint_extreme_level": str(candidate.get("strict_endpoint_extreme_level") or ""),
            "pivot_window_count": int(candidate.get("pivot_window_count") or 0),
        }
    )
    if source_layer is not None:
        unit["source_layer"] = str(source_layer)


def _absorb_short_uncovered_gap_residual_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Absorb 1-2 segment uncovered gaps into adjacent already-built walks.

    The rule is intentionally narrow:
    - only final assembly gaps from ``uncovered_edge_or_gap_residual`` are
      considered;
    - only 1-2 segment gaps are eligible;
    - frozen GG/DD split blocks are normally not expanded, except when a
      preceding/following 1-2 segment uncovered gap has the same direction and
      the enlarged block is still a legal simple walk;
    - the enlarged block must still be a legal odd simple walk and keep the
      same direction as the absorbing neighbor.

    This fixes cases where a short leave/enter fragment belongs visually and
    structurally to the previous/next simple walk, while keeping parent and
    frozen split boundaries untouched.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = []
    i = 0
    while i < len(units):
        gap = units[i]
        if (
            str(gap.get("source_layer") or "") != "uncovered_edge_or_gap_residual"
            or int(gap.get("segment_count") or 0) not in {1, 2}
        ):
            i += 1
            continue

        gap_indices = [int(idx) for idx in gap.get("segment_indices") or [] if int(idx) in segment_by_idx]
        if len(gap_indices) != int(gap.get("segment_count") or 0):
            i += 1
            continue

        def legal_merge(neighbor: Mapping[str, Any], *, before_gap: bool) -> dict[str, Any] | None:
            if bool(neighbor.get("frozen")) and str(neighbor.get("source_layer") or "") != "ggdd_frozen_split":
                return None
            neighbor_indices = [
                int(idx) for idx in neighbor.get("segment_indices") or [] if int(idx) in segment_by_idx
            ]
            if not neighbor_indices:
                return None
            merged_indices = [*neighbor_indices, *gap_indices] if before_gap else [*gap_indices, *neighbor_indices]
            if merged_indices != list(range(merged_indices[0], merged_indices[-1] + 1)):
                return None
            candidate = _legal_simple_walk_candidate(
                {"center_id": -1, "parent_trend_id": -1},
                merged_indices,
                segment_by_idx,
                0,
                len(merged_indices),
            )
            if candidate is None:
                return None
            if str(candidate.get("direction") or "") != str(neighbor.get("direction") or ""):
                return None
            return candidate

        absorbed = False
        if i > 0:
            previous = units[i - 1]
            if int(previous.get("end_seg_idx", -1)) + 1 == int(gap.get("start_seg_idx", -2)):
                candidate = legal_merge(previous, before_gap=True)
                if candidate is not None:
                    previous.setdefault("absorbed_gap_segment_indices", [])
                    previous["absorbed_gap_segment_indices"] = [
                        *[int(idx) for idx in previous.get("absorbed_gap_segment_indices") or []],
                        *gap_indices,
                    ]
                    _refresh_final_unit_from_candidate(
                        previous,
                        candidate=candidate,
                        segment_by_idx=segment_by_idx,
                    )
                    previous["short_gap_absorption_rule"] = "absorbed_following_1_or_2_uncovered_gap"
                    repairs.append(
                        {
                            "absorbed_gap_start_seg_idx": int(gap_indices[0]),
                            "absorbed_gap_end_seg_idx": int(gap_indices[-1]),
                            "absorbed_into": "previous",
                            "target_label": str(previous.get("label") or ""),
                            "target_start_seg_idx": int(previous["start_seg_idx"]),
                            "target_end_seg_idx": int(previous["end_seg_idx"]),
                        }
                    )
                    units.pop(i)
                    absorbed = True
        if absorbed:
            continue

        if i + 1 < len(units):
            following = units[i + 1]
            if int(gap.get("end_seg_idx", -1)) + 1 == int(following.get("start_seg_idx", -2)):
                candidate = legal_merge(following, before_gap=False)
                if candidate is not None:
                    following.setdefault("absorbed_gap_segment_indices", [])
                    following["absorbed_gap_segment_indices"] = [
                        *gap_indices,
                        *[int(idx) for idx in following.get("absorbed_gap_segment_indices") or []],
                    ]
                    _refresh_final_unit_from_candidate(
                        following,
                        candidate=candidate,
                        segment_by_idx=segment_by_idx,
                    )
                    following["short_gap_absorption_rule"] = "absorbed_preceding_1_or_2_uncovered_gap"
                    repairs.append(
                        {
                            "absorbed_gap_start_seg_idx": int(gap_indices[0]),
                            "absorbed_gap_end_seg_idx": int(gap_indices[-1]),
                            "absorbed_into": "following",
                            "target_label": str(following.get("label") or ""),
                            "target_start_seg_idx": int(following["start_seg_idx"]),
                            "target_end_seg_idx": int(following["end_seg_idx"]),
                        }
                    )
                    units.pop(i)
                    continue
        i += 1
    return units, repairs


def _merge_same_direction_walk_residual_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    max_merged_segment_count: int = 13,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge adjacent same-direction walk + residual when the union is legal.

    This is intentionally a final-assembly repair, not a new center scan:
    it only fixes already produced adjacent fragments such as
    ``legal walk -> same-direction residual``.  The merged unit must remain an
    odd simple walk with a positive move.  Frozen GG/DD blocks are not handled
    here; 1-2 uncovered gaps next to frozen blocks are handled by
    ``_absorb_short_uncovered_gap_residual_units`` above.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = []
    i = 0
    while i < len(units) - 1:
        left = units[i]
        right = units[i + 1]
        if int(left.get("end_seg_idx", -1)) + 1 != int(right.get("start_seg_idx", -2)):
            i += 1
            continue
        if str(left.get("direction") or "") != str(right.get("direction") or ""):
            i += 1
            continue
        left_is_residual = str(left.get("unit_type") or "") != "walk"
        right_is_residual = str(right.get("unit_type") or "") != "walk"
        if left_is_residual == right_is_residual:
            i += 1
            continue
        if bool(left.get("frozen")) or bool(right.get("frozen")):
            i += 1
            continue

        target_pos = i + 1 if left_is_residual else i
        residual_pos = i if left_is_residual else i + 1
        target = units[target_pos]
        residual = units[residual_pos]
        target_indices = [int(idx) for idx in target.get("segment_indices") or [] if int(idx) in segment_by_idx]
        residual_indices = [int(idx) for idx in residual.get("segment_indices") or [] if int(idx) in segment_by_idx]
        if not target_indices or not residual_indices:
            i += 1
            continue
        merged_indices = sorted([*target_indices, *residual_indices])
        if merged_indices != list(range(merged_indices[0], merged_indices[-1] + 1)):
            i += 1
            continue
        if len(merged_indices) > int(max_merged_segment_count):
            i += 1
            continue
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            merged_indices,
            segment_by_idx,
            0,
            len(merged_indices),
        )
        if candidate is None:
            i += 1
            continue
        if str(candidate.get("direction") or "") != str(target.get("direction") or ""):
            i += 1
            continue
        if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
            i += 1
            continue

        target.setdefault("absorbed_residual_segment_indices", [])
        target["absorbed_residual_segment_indices"] = [
            *[int(idx) for idx in target.get("absorbed_residual_segment_indices") or []],
            *residual_indices,
        ]
        _refresh_final_unit_from_candidate(
            target,
            candidate=candidate,
            segment_by_idx=segment_by_idx,
        )
        target["same_direction_residual_absorption_rule"] = (
            "merged_adjacent_same_direction_residual_into_legal_simple_walk"
        )
        repairs.append(
            {
                "absorbed_residual_start_seg_idx": int(residual_indices[0]),
                "absorbed_residual_end_seg_idx": int(residual_indices[-1]),
                "absorbed_into": "following" if left_is_residual else "previous",
                "target_label": str(target.get("label") or ""),
                "target_start_seg_idx": int(target["start_seg_idx"]),
                "target_end_seg_idx": int(target["end_seg_idx"]),
            }
        )
        units.pop(residual_pos)
        if residual_pos < target_pos:
            i = max(0, i - 1)
        continue
    return units, repairs


def _solve_one_segment_residual_repartition_domain(
    *,
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int],
    split_mode: str,
) -> dict[str, Any] | None:
    """Solve one isolated-residual window through the shared partition engine.

    Structure discovery has already happened before this function.  The input
    is therefore only a contiguous final-assembly window and this helper may
    neither scan new parent trends nor mutate frozen source facts.  Its rule
    profile deliberately mirrors the previously accepted residual ordering so
    that moving the implementation to the shared solver does not move an
    already accepted L0/L1 boundary.
    """
    domain_indices = [int(idx) for idx in domain_segment_indices if int(idx) in segment_by_idx]
    if len(domain_indices) < 3:
        return None
    lengths = tuple(
        sorted({int(length) for length in allowed_block_lengths if int(length) >= 3 and int(length) % 2 == 1})
    )
    if not lengths:
        return None

    profile = PartitionRuleProfile(
        name="one_segment_residual_repartition",
        allowed_block_lengths=lengths,
        # The former residual path did not reject candidates just because the
        # directional distance was zero; preserve that contract during this
        # migration.  Simple-walk geometry and alternating directions remain
        # hard constraints in the candidate factory / shared solver.
        require_positive_favorable_move=False,
        scoring_mode="residual_rebalance_legacy",
    )

    def candidate_factory(start_offset: int, segment_count: int) -> Mapping[str, Any] | None:
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain_indices,
            segment_by_idx,
            start_offset,
            segment_count,
        )
        if candidate is None:
            return None
        row = dict(candidate)
        row["favorable_move"] = float(_candidate_favorable_move(row, segment_by_idx))
        return row

    decision = solve_partition_window(
        domain_indices,
        candidate_factory=candidate_factory,
        profile=profile,
    )
    if decision is None or not decision.blocks:
        return None

    solution = _summarize_simple_walk_solution(decision.blocks)
    solution.update(
        {
            "solution_id": 0,
            "split_mode": str(split_mode),
            "partition_profile": str(decision.profile_name),
            "partition_score": list(decision.score),
            "partition_endpoint_statuses": list(decision.block_endpoint_statuses),
        }
    )
    for block_id, block in enumerate(solution["blocks"]):
        block["solution_block_id"] = int(block_id)
        block["partition_endpoint_status"] = str(decision.block_endpoint_statuses[block_id])
        block["partition_profile"] = str(decision.profile_name)
    return solution


def _repartition_short_gap_with_adjacent_frozen_parent_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int] = (3, 5, 7, 9, 11, 13),
    max_adjacent_frozen_units: int = 5,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve an internal 1-2 seg gap at a frozen-child boundary.

    A GG/DD child split is frozen as a *structural fact*, but its child
    boundaries are deliberately soft at final assembly.  Otherwise a single
    uncovered seg immediately before such a parent can never be repaired: the
    generic residual pass correctly refuses to mutate a frozen child, yet the
    final sequence is left with an orphan.

    This rule only opens the next (or, as fallback, previous) contiguous frozen
    children from **one source Stage1 parent**.  It never crosses two parents,
    never rewrites the earlier GG/DD record, and delegates the new partition to
    the shared solver.  The smallest legal window with alternating exterior
    directions wins.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = []

    def contiguous(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return int(left.get("end_seg_idx", -1)) + 1 == int(right.get("start_seg_idx", -2))

    def unit_indices(unit: Mapping[str, Any]) -> list[int]:
        return [int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx]

    def sole_stage1_parent(unit: Mapping[str, Any]) -> int | None:
        ids = [int(value) for value in unit.get("source_stage1_trend_ids") or []]
        return ids[0] if len(ids) == 1 else None

    def solve_window(
        *,
        start_pos: int,
        end_pos: int,
        parent_id: int,
        mode: str,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        window = units[start_pos : end_pos + 1]
        domain_indices = [idx for row in window for idx in unit_indices(row)]
        if not domain_indices or domain_indices != list(range(domain_indices[0], domain_indices[-1] + 1)):
            return None
        solution = _solve_one_segment_residual_repartition_domain(
            domain_segment_indices=domain_indices,
            segment_by_idx=segment_by_idx,
            allowed_block_lengths=allowed_block_lengths,
            split_mode=mode,
        )
        if solution is None or not solution.get("blocks"):
            return None
        blocks = [dict(block) for block in solution["blocks"]]
        if start_pos > 0 and contiguous(units[start_pos - 1], units[start_pos]):
            if str(units[start_pos - 1].get("direction") or "") == str(blocks[0].get("direction") or ""):
                return None
        if end_pos + 1 < len(units) and contiguous(units[end_pos], units[end_pos + 1]):
            if str(units[end_pos + 1].get("direction") or "") == str(blocks[-1].get("direction") or ""):
                return None

        source_ids = [int(row.get("final_unit_id", -1)) for row in window]
        source_labels = [str(row.get("label") or "") for row in window]
        source_stage1_ids: list[int] = []
        for source in window:
            for value in source.get("source_stage1_trend_ids") or []:
                value = int(value)
                if value not in source_stage1_ids:
                    source_stage1_ids.append(value)
        prefix = f"{source_labels[0]}..{source_labels[-1]}" if source_labels else f"GAP{domain_indices[0]}"
        rebuilt: list[dict[str, Any]] = []
        for block_pos, block in enumerate(blocks):
            row = _block_to_final_unit(
                unit_id=0,
                label=f"{prefix}.B{block_pos}",
                source_layer="short_gap_frozen_parent_repartition",
                source_stage1_trend_ids=source_stage1_ids or [int(parent_id)],
                block=block,
                segment_by_idx=segment_by_idx,
                frozen=False,
            )
            row.update(
                {
                    "source_final_unit_ids": source_ids,
                    "source_final_unit_labels": source_labels,
                    "frozen_source_parent_stage1_id": int(parent_id),
                    "short_source_stage1_ids": [
                        int(value)
                        for source in window
                        if not bool(source.get("frozen"))
                        for value in source.get("source_stage1_trend_ids") or []
                    ],
                    "short_gap_frozen_parent_rule": (
                        "short_uncovered_gap_plus_one_adjacent_frozen_stage1_parent_repartitioned_without_crossing_parent"
                    ),
                }
            )
            rebuilt.append(row)
        return rebuilt, solution

    pos = 0
    while pos < len(units):
        gap = units[pos]
        is_short_gap = (
            not bool(gap.get("frozen"))
            and str(gap.get("unit_type") or "") != "walk"
            and int(gap.get("segment_count") or 0) in {1, 2}
        )
        if not is_short_gap:
            pos += 1
            continue

        applied = False
        # Prefer the following parent.  This matches the current rule for a
        # one-seg residual: it normally belongs to the structure entering next.
        if pos + 1 < len(units) and contiguous(gap, units[pos + 1]):
            parent_id = sole_stage1_parent(units[pos + 1])
            domain_end = pos
            if parent_id is not None:
                for candidate_end in range(pos + 1, min(len(units), pos + 1 + int(max_adjacent_frozen_units))):
                    child = units[candidate_end]
                    if (
                        not contiguous(units[candidate_end - 1], child)
                        or not bool(child.get("frozen"))
                        or sole_stage1_parent(child) != parent_id
                    ):
                        break
                    domain_end = candidate_end
                    solved = solve_window(
                        start_pos=pos,
                        end_pos=domain_end,
                        parent_id=parent_id,
                        mode="short_gap_forward_frozen_parent_repartition",
                    )
                    if solved is None:
                        continue
                    rebuilt, solution = solved
                    source_window = units[pos : domain_end + 1]
                    repairs.append(
                        {
                            "repair_type": "short_gap_forward_frozen_parent_repartition",
                            "source_final_unit_ids": [int(row.get("final_unit_id", -1)) for row in source_window],
                            "source_labels": [str(row.get("label") or "") for row in source_window],
                            "source_range": [int(source_window[0]["start_seg_idx"]), int(source_window[-1]["end_seg_idx"])],
                            "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                            "replacement_directions": [str(row.get("direction") or "") for row in rebuilt],
                            "replacement_segment_counts": [int(row.get("segment_count") or 0) for row in rebuilt],
                            "partition_profile": str(solution.get("partition_profile") or ""),
                            "frozen_source_parent_stage1_id": int(parent_id),
                            "rule": "short_gap_repartition_within_one_following_frozen_stage1_parent",
                        }
                    )
                    units[pos : domain_end + 1] = rebuilt
                    pos = max(0, pos - 1)
                    applied = True
                    break
        if applied:
            continue

        # Fallback only when the following parent cannot form a legal window.
        if pos > 0 and contiguous(units[pos - 1], gap):
            parent_id = sole_stage1_parent(units[pos - 1])
            if parent_id is not None:
                for candidate_start in range(pos - 1, max(-1, pos - 1 - int(max_adjacent_frozen_units)), -1):
                    child = units[candidate_start]
                    if (
                        (candidate_start < pos - 1 and not contiguous(child, units[candidate_start + 1]))
                        or not bool(child.get("frozen"))
                        or sole_stage1_parent(child) != parent_id
                    ):
                        break
                    solved = solve_window(
                        start_pos=candidate_start,
                        end_pos=pos,
                        parent_id=parent_id,
                        mode="short_gap_backward_frozen_parent_repartition",
                    )
                    if solved is None:
                        continue
                    rebuilt, solution = solved
                    source_window = units[candidate_start : pos + 1]
                    repairs.append(
                        {
                            "repair_type": "short_gap_backward_frozen_parent_repartition",
                            "source_final_unit_ids": [int(row.get("final_unit_id", -1)) for row in source_window],
                            "source_labels": [str(row.get("label") or "") for row in source_window],
                            "source_range": [int(source_window[0]["start_seg_idx"]), int(source_window[-1]["end_seg_idx"])],
                            "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                            "replacement_directions": [str(row.get("direction") or "") for row in rebuilt],
                            "replacement_segment_counts": [int(row.get("segment_count") or 0) for row in rebuilt],
                            "partition_profile": str(solution.get("partition_profile") or ""),
                            "frozen_source_parent_stage1_id": int(parent_id),
                            "rule": "short_gap_repartition_within_one_previous_frozen_stage1_parent",
                        }
                    )
                    units[candidate_start : pos + 1] = rebuilt
                    pos = max(0, candidate_start - 1)
                    applied = True
                    break
        if not applied:
            pos += 1
    return units, repairs


def _repartition_internal_nonwalk_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int] = (3, 5, 7, 9, 11, 13),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split an internal even/otherwise invalid final unit on its own range.

    Stage1 may emit an even-count residual even though its own contiguous L0
    range already has a legal odd simple-walk cover.  That is a final-assembly
    defect, not a reason to promote the residual to L1.  Recut only the unit's
    original range first; no neighbor, parent, or frozen source boundary is
    touched here.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    if not segment_by_idx:
        return units, []
    first_input_idx = min(int(idx) for idx in segment_by_idx)
    last_input_idx = max(int(idx) for idx in segment_by_idx)
    repairs: list[dict[str, Any]] = []

    def contiguous(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return int(left.get("end_seg_idx", -1)) + 1 == int(right.get("start_seg_idx", -2))

    for position, unit in enumerate(units):
        if (
            str(unit.get("unit_type") or "") == "walk"
            or bool(unit.get("frozen"))
            or int(unit.get("segment_count") or 0) < 3
        ):
            continue
        # Edge fragments are intentionally handled by boundary-pending logic,
        # not recut speculatively without past/future context.
        if int(unit.get("start_seg_idx", -1)) == first_input_idx or int(unit.get("end_seg_idx", -1)) == last_input_idx:
            continue
        indices = [int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx]
        if not indices or indices != list(range(indices[0], indices[-1] + 1)):
            continue
        solution = _solve_one_segment_residual_repartition_domain(
            domain_segment_indices=indices,
            segment_by_idx=segment_by_idx,
            allowed_block_lengths=allowed_block_lengths,
            split_mode="internal_nonwalk_self_repartition",
        )
        if solution is None or not solution.get("blocks"):
            continue
        blocks = [dict(block) for block in solution["blocks"]]
        if position > 0 and contiguous(units[position - 1], unit):
            if str(units[position - 1].get("direction") or "") == str(blocks[0].get("direction") or ""):
                continue
        if position + 1 < len(units) and contiguous(unit, units[position + 1]):
            if str(units[position + 1].get("direction") or "") == str(blocks[-1].get("direction") or ""):
                continue

        source_ids = [int(unit.get("final_unit_id", -1))]
        source_labels = [str(unit.get("label") or "")]
        rebuilt: list[dict[str, Any]] = []
        for block_pos, block in enumerate(blocks):
            row = _block_to_final_unit(
                unit_id=0,
                label=f"{source_labels[0]}.B{block_pos}",
                source_layer="internal_nonwalk_self_repartition",
                source_stage1_trend_ids=[int(value) for value in unit.get("source_stage1_trend_ids") or []],
                block=block,
                segment_by_idx=segment_by_idx,
                frozen=False,
            )
            row.update(
                {
                    "source_final_unit_ids": source_ids,
                    "source_final_unit_labels": source_labels,
                    "internal_nonwalk_repartition_rule": "repartition_only_the_original_invalid_final_unit_range",
                }
            )
            rebuilt.append(row)
        repairs.append(
            {
                "repair_type": "internal_nonwalk_self_repartition",
                "source_final_unit_ids": source_ids,
                "source_labels": source_labels,
                "source_range": [int(unit["start_seg_idx"]), int(unit["end_seg_idx"])],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "replacement_directions": [str(row.get("direction") or "") for row in rebuilt],
                "replacement_segment_counts": [int(row.get("segment_count") or 0) for row in rebuilt],
                "partition_profile": str(solution.get("partition_profile") or ""),
                "rule": "internal_nonwalk_unit_repartitioned_without_touching_neighbors_or_parent_boundaries",
            }
        )
        units[position : position + 1] = rebuilt
        # Re-evaluate the new rows only if another invalid unit later shifts.
        # The rebuilt blocks are legal walks by construction.
    return units, repairs


def _isolate_physical_boundary_residual_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Quarantine unresolved physical edge residuals before local repair.

    The generic final-assembly passes are intentionally allowed to recut only
    the confirmed interior.  A residual at the physical first/last input atom
    is a causal frontier, not a neighbour that may be absorbed or crossed by a
    terminal/one-segment/short-gap solver.  Keep the original row (and all of
    its provenance) aside, mark it as boundary-pending, repair the interior,
    then reattach the row unchanged apart from auditable quarantine metadata.
    """
    units = [dict(row) for row in final_units]
    units.sort(
        key=lambda row: (
            int(row.get("start_seg_idx", 0)),
            int(row.get("end_seg_idx", 0)),
            int(row.get("final_unit_id", 0)),
        )
    )
    if not units or not segment_by_idx:
        return units, [], []
    first_input_idx = min(int(idx) for idx in segment_by_idx)
    last_input_idx = max(int(idx) for idx in segment_by_idx)
    interior: list[dict[str, Any]] = []
    isolated: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for row in units:
        is_walk = str(row.get("unit_type") or "") == "walk"
        start = int(row.get("start_seg_idx", -1))
        end = int(row.get("end_seg_idx", -1))
        at_prefix = start == first_input_idx
        at_suffix = end == last_input_idx
        if is_walk or not (at_prefix or at_suffix):
            interior.append(row)
            continue
        side = "both" if at_prefix and at_suffix else ("prefix" if at_prefix else "suffix")
        original_type = str(row.get("unit_type") or "residual")
        original_reason = str(row.get("boundary_pending_reason") or "")
        row.update(
            {
                "unit_type": "boundary_pending",
                "is_sure": False,
                "boundary_pending_side": side,
                "boundary_pending_reason": (
                    original_reason
                    or "physical_boundary_residual_isolated_before_final_repair"
                ),
                "boundary_pending_original_unit_type": original_type,
                "causal_boundary_isolated": True,
                "causal_boundary_isolation_rule": (
                    "physical_prefix_suffix_non_walk_residual_excluded_from_generic_repair"
                ),
            }
        )
        isolated.append(row)
        events.append(
            {
                "repair_type": "causal_boundary_residual_isolation",
                "pending_side": side,
                "source_range": [start, end],
                "source_final_unit_id": int(row.get("final_unit_id", -1)),
                "source_unit_type": original_type,
                "rule": (
                    "physical_prefix_suffix_non_walk_residual_isolated_before_"
                    "terminal_one_segment_and_short_gap_repairs"
                ),
            }
        )
    return interior, isolated, events


def _rebalance_one_segment_residual_units_with_neighbors(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int] = (3, 5, 7, 9),
    max_domain_units: int = 6,
    max_domain_segment_count: int = 17,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Eliminate isolated 1-seg residuals by re-cutting the following local window.

    Scope is intentionally narrow and final-assembly-only:
    - only a non-frozen 1-segment residual can trigger it;
    - it first borrows from following contiguous, non-frozen units;
    - if the following side is frozen or cannot be legally repartitioned, it
      can borrow from the previous contiguous, non-frozen units as fallback;
    - frozen GG/DD split blocks are never changed or crossed;
    - the replacement must fully cover the local window with legal odd
      simple-walk blocks and alternating directions.

    This implements the current engineering rule: if a one-segment fragment
    visually belongs to the next structure, take the following local segments
    back into a small reclassification window instead of leaving a standalone
    one-segment trend.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = []
    lengths = tuple(
        sorted({int(length) for length in allowed_block_lengths if int(length) >= 3 and int(length) % 2 == 1})
    ) or (3, 5, 7, 9)

    def is_protected(unit: Mapping[str, Any]) -> bool:
        return (
            bool(unit.get("frozen"))
            or str(unit.get("source_layer") or "") == "ggdd_frozen_split"
            or (
                str(unit.get("source_layer") or "") == "terminal_extreme_rebalance"
                and int(unit.get("terminal_rebalance_depth") or 0) >= 3
            )
        )

    def unit_indices(unit: Mapping[str, Any]) -> list[int]:
        return [int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx]

    def contiguous(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return int(left.get("end_seg_idx", -1)) + 1 == int(right.get("start_seg_idx", -2))

    def source_stage1_ids(rows: Sequence[Mapping[str, Any]]) -> list[int]:
        ids: list[int] = []
        for row in rows:
            for value in row.get("source_stage1_trend_ids") or []:
                value = int(value)
                if value not in ids:
                    ids.append(value)
        return ids

    def external_same_direction_penalty(
        *,
        start_pos: int,
        end_pos: int,
        blocks: Sequence[Mapping[str, Any]],
    ) -> int:
        if not blocks:
            return 2
        penalty = 0
        if start_pos > 0 and contiguous(units[start_pos - 1], units[start_pos]):
            if str(units[start_pos - 1].get("direction") or "") == str(blocks[0].get("direction") or ""):
                penalty += 1
        if end_pos + 1 < len(units) and contiguous(units[end_pos], units[end_pos + 1]):
            if str(units[end_pos + 1].get("direction") or "") == str(blocks[-1].get("direction") or ""):
                penalty += 1
        return penalty

    def build_rebalanced_units(
        *,
        domain_units: Sequence[Mapping[str, Any]],
        solution: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        ids = source_stage1_ids(domain_units)
        source_unit_ids = [int(row.get("final_unit_id", -1)) for row in domain_units]
        source_labels = [str(row.get("label") or "") for row in domain_units]
        first_label = source_labels[0] if source_labels else "1seg"
        last_label = source_labels[-1] if source_labels else first_label
        prefix = first_label if first_label == last_label else f"{first_label}..{last_label}"
        source_layer = (
            "one_seg_residual_backward_rebalance"
            if str(solution.get("split_mode") or "") == "one_seg_residual_backward_rebalance"
            else "one_seg_residual_forward_rebalance"
        )
        rebuilt: list[dict[str, Any]] = []
        for block_pos, block in enumerate(solution.get("blocks") or []):
            row = _block_to_final_unit(
                unit_id=0,
                label=f"{prefix}.B{block_pos}",
                source_layer=source_layer,
                source_stage1_trend_ids=ids,
                block=block,
                segment_by_idx=segment_by_idx,
                frozen=False,
            )
            row.update(
                {
                    "source_final_unit_ids": source_unit_ids,
                    "source_final_unit_labels": source_labels,
                    "one_seg_residual_rebalance_rule": (
                        "local_repartition_one_seg_residual_plus_adjacent_non_frozen_units"
                    ),
                }
            )
            rebuilt.append(row)
        return rebuilt

    i = 0
    while i < len(units):
        residual = units[i]
        if (
            is_protected(residual)
            or str(residual.get("unit_type") or "") == "walk"
            or int(residual.get("segment_count") or 0) != 1
        ):
            i += 1
            continue

        best: tuple[tuple[Any, ...], int, int, dict[str, Any]] | None = None
        domain_indices: list[int] = []
        for end_pos in range(i, min(len(units), i + int(max_domain_units))):
            if end_pos > i and (not contiguous(units[end_pos - 1], units[end_pos]) or is_protected(units[end_pos])):
                break
            if end_pos == i:
                domain_indices = unit_indices(units[end_pos])
            else:
                domain_indices.extend(unit_indices(units[end_pos]))
            if end_pos == i:
                continue
            if len(domain_indices) > int(max_domain_segment_count):
                break

            solution = _solve_one_segment_residual_repartition_domain(
                domain_segment_indices=domain_indices,
                segment_by_idx=segment_by_idx,
                allowed_block_lengths=lengths,
                split_mode="one_seg_residual_forward_rebalance",
            )
            if solution is not None:
                blocks = [dict(block) for block in solution.get("blocks") or []]
                if blocks:
                    penalty = external_same_direction_penalty(start_pos=i, end_pos=end_pos, blocks=blocks)
                    score = (
                        -int(penalty),
                        -int(len(domain_indices)),
                        int(solution.get("strict_endpoint_both_count") or 0),
                        int(solution.get("strict_endpoint_extreme_score") or 0),
                        -int(solution.get("block_count") or 0),
                        int(solution.get("score") or 0),
                    )
                    if best is None or score > best[0]:
                        best = (score, i, end_pos, dict(solution))

            # If the smallest available domain already keeps outer directions
            # alternating, stop; otherwise keep looking for a slightly larger
            # local window before accepting the fallback.
            if best is not None and best[2] == end_pos and best[0][0] == 0:
                break

        # Fallback: if the next side is protected/frozen or cannot form a legal
        # repartition, try the previous contiguous non-frozen window plus this
        # one-segment residual.  This still preserves frozen blocks and parent
        # records; it only removes a final-assembly orphan segment.
        if best is None:
            domain_indices = []
            for start_pos in range(i, max(-1, i - int(max_domain_units)), -1):
                if start_pos < i and (not contiguous(units[start_pos], units[start_pos + 1]) or is_protected(units[start_pos])):
                    break
                if start_pos == i:
                    domain_indices = unit_indices(units[start_pos])
                    continue
                domain_indices = [*unit_indices(units[start_pos]), *domain_indices]
                if len(domain_indices) > int(max_domain_segment_count):
                    break

                solution = _solve_one_segment_residual_repartition_domain(
                    domain_segment_indices=domain_indices,
                    segment_by_idx=segment_by_idx,
                    allowed_block_lengths=lengths,
                    split_mode="one_seg_residual_backward_rebalance",
                )
                if solution is not None:
                    blocks = [dict(block) for block in solution.get("blocks") or []]
                    if blocks:
                        penalty = external_same_direction_penalty(start_pos=start_pos, end_pos=i, blocks=blocks)
                        score = (
                            -int(penalty),
                            -int(len(domain_indices)),
                            int(solution.get("strict_endpoint_both_count") or 0),
                            int(solution.get("strict_endpoint_extreme_score") or 0),
                            -int(solution.get("block_count") or 0),
                            int(solution.get("score") or 0),
                        )
                        if best is None or score > best[0]:
                            best = (score, start_pos, i, dict(solution))

                if best is not None and best[1] == start_pos and best[0][0] == 0:
                    break

        if best is None:
            i += 1
            continue

        _, start_pos, end_pos, solution = best
        domain_units = units[start_pos : end_pos + 1]
        rebuilt = build_rebalanced_units(domain_units=domain_units, solution=solution)
        if not rebuilt:
            i += 1
            continue
        repair_type = (
            "one_seg_residual_backward_rebalance"
            if str(solution.get("split_mode") or "") == "one_seg_residual_backward_rebalance"
            else "one_seg_residual_forward_rebalance"
        )
        repairs.append(
            {
                "repair_type": repair_type,
                "source_final_unit_ids": [int(row.get("final_unit_id", -1)) for row in domain_units],
                "source_labels": [str(row.get("label") or "") for row in domain_units],
                "source_range": [int(domain_units[0]["start_seg_idx"]), int(domain_units[-1]["end_seg_idx"])],
                "replacement_ranges": [
                    [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                    for row in rebuilt
                ],
                "replacement_directions": [str(row.get("direction") or "") for row in rebuilt],
                "replacement_segment_counts": [int(row.get("segment_count") or 0) for row in rebuilt],
                "partition_profile": str(solution.get("partition_profile") or ""),
                "rule": "one_segment_residual_plus_adjacent_non_frozen_units_recut_to_legal_odd_alternating_walks",
            }
        )
        units[start_pos : end_pos + 1] = rebuilt
        i = max(0, start_pos - 1)

    return units, repairs


def _terminal_extreme_solution_legacy_for_domain(
    *,
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int],
    preferred_first_direction: str = "",
) -> dict[str, Any] | None:
    """Find the best full-cover simple-walk partition for a local final window.

    This is the final-layer "endpoint extreme" optimizer.  It does not rescan
    centers or change any parent/complex-center records.  It only repartitions
    an already contiguous local segment window into legal odd simple walks.
    """
    domain_indices = [int(idx) for idx in domain_segment_indices if int(idx) in segment_by_idx]
    if len(domain_indices) < 3:
        return None
    lengths = tuple(
        sorted({int(length) for length in allowed_block_lengths if int(length) >= 3 and int(length) % 2 == 1})
    )
    if not lengths:
        return None

    center = {"center_id": -1, "parent_trend_id": -1}
    candidates_by_start: dict[int, list[dict[str, Any]]] = {}
    for start_offset in range(len(domain_indices)):
        for length in lengths:
            candidate = _legal_simple_walk_candidate(
                center,
                domain_indices,
                segment_by_idx,
                start_offset,
                length,
            )
            if candidate is None:
                continue
            if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                continue
            candidate = dict(candidate)
            candidate["candidate_id"] = sum(len(rows) for rows in candidates_by_start.values())
            candidate["split_mode"] = "terminal_extreme_rebalance"
            candidates_by_start.setdefault(start_offset, []).append(candidate)

    for rows in candidates_by_start.values():
        rows.sort(
            key=lambda candidate: (
                int(candidate.get("strict_endpoint_extreme_score") or 0),
                int(candidate.get("endpoint_extreme_score") or 0),
                _candidate_favorable_move(candidate, segment_by_idx),
                int(candidate.get("segment_count") or 0),
            ),
            reverse=True,
        )

    memo: dict[tuple[int, str], tuple[tuple[Any, ...], list[dict[str, Any]]] | None] = {}

    def block_score(candidate: Mapping[str, Any]) -> tuple[Any, ...]:
        segment_count = int(candidate.get("segment_count") or 0)
        strict_score = int(candidate.get("strict_endpoint_extreme_score") or 0)
        strict_both = int(str(candidate.get("strict_endpoint_extreme_level") or "") == "both_strict")
        weak_long = int(segment_count >= 5 and strict_score < 2)
        weak_any = int(strict_score < 2)
        favorable = int(round(_candidate_favorable_move(candidate, segment_by_idx) * 1_000_000_000))
        return (
            -weak_long * 1000,
            -weak_any * 100,
            strict_both * 40,
            strict_score * 20,
            int(candidate.get("endpoint_extreme_score") or 0) * 8,
            int(candidate.get("pivot_window_count") or 0),
            favorable,
            -segment_count,
        )

    def add_scores(left: tuple[Any, ...], right: tuple[Any, ...]) -> tuple[Any, ...]:
        return tuple(a + b for a, b in zip(left, right))

    zero_score = (0, 0, 0, 0, 0, 0, 0, 0)

    def solve(offset: int, previous_direction: str) -> tuple[tuple[Any, ...], list[dict[str, Any]]] | None:
        key = (int(offset), str(previous_direction))
        if key in memo:
            return memo[key]
        if offset == len(domain_indices):
            memo[key] = (zero_score, [])
            return memo[key]

        best: tuple[tuple[Any, ...], list[dict[str, Any]]] | None = None
        for candidate in candidates_by_start.get(offset, []):
            direction = str(candidate.get("direction") or "")
            if previous_direction and direction == previous_direction:
                continue
            tail = solve(int(candidate["end_offset"]) + 1, direction)
            if tail is None:
                continue
            candidate_score = add_scores(block_score(candidate), tail[0])
            path = [candidate, *tail[1]]
            # Prefer the requested first direction only as a mild tiebreaker,
            # never as a hard constraint.  This lets the optimizer repair cases
            # where the old first block direction was part of the problem.
            first_bonus = 1 if (offset == 0 and preferred_first_direction and direction == preferred_first_direction) else 0
            score = (*candidate_score, first_bonus, -len(path))
            if best is None or score > (*best[0], 0, -len(best[1])):
                best = (candidate_score, path)
        memo[key] = best
        return best

    solved = solve(0, "")
    if solved is None:
        return None
    blocks = solved[1]
    if not blocks:
        return None
    solution = _summarize_simple_walk_solution(blocks)
    solution["solution_id"] = 0
    solution["split_mode"] = "terminal_extreme_rebalance"
    for block_id, block in enumerate(solution["blocks"]):
        block["solution_block_id"] = int(block_id)
    return solution


def _terminal_extreme_solution_for_domain(
    *,
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int],
    preferred_first_direction: str = "",
    require_strict_long_endpoints: bool = True,
    max_output_blocks: int | None = None,
    allow_right_boundary_pending: bool = False,
    allowed_right_pending_lengths: Sequence[int] = (),
    pre_pending_min_endpoint_extreme_score: int = 0,
    pre_pending_min_strict_endpoint_score: int = 0,
) -> dict[str, Any] | None:
    """Solve a terminal endpoint window through the shared partition engine.

    ``terminal_legacy`` is a named scoring profile, not a second algorithm:
    it preserves the accepted lexicographic choice while the common solver
    owns candidate filtering, alternation and full-cover recursion.
    """
    domain_indices = [int(idx) for idx in domain_segment_indices if int(idx) in segment_by_idx]
    if len(domain_indices) < 3:
        return None

    profile = PartitionRuleProfile(
        name=(
            "terminal_real_extreme"
            if require_strict_long_endpoints
            else "terminal_residual_legality"
        ),
        allowed_block_lengths=tuple(int(length) for length in allowed_block_lengths),
        max_output_blocks=max_output_blocks,
        # 与旧 terminal DP 一样：长端点是否必须严格，由调用方在
        # solution 生成后针对真正的 weak-long window 再作硬判断。
        require_strict_long_endpoints=False,
        allow_first_segment_full_range_terminal_exception=False,
        scoring_mode="terminal_legacy",
        allow_right_boundary_pending=bool(allow_right_boundary_pending),
        allowed_right_pending_lengths=tuple(int(value) for value in allowed_right_pending_lengths),
        pre_pending_min_endpoint_extreme_score=int(pre_pending_min_endpoint_extreme_score),
        pre_pending_min_strict_endpoint_score=int(pre_pending_min_strict_endpoint_score),
    )

    def candidate_factory(start_offset: int, segment_count: int) -> Mapping[str, Any] | None:
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain_indices,
            segment_by_idx,
            start_offset,
            segment_count,
        )
        if candidate is None:
            return None
        row = dict(candidate)
        row["favorable_move"] = float(_candidate_favorable_move(row, segment_by_idx))
        return row

    decision = solve_partition_window(
        domain_indices,
        candidate_factory=candidate_factory,
        profile=profile,
        # Existing caller's preferred_first_direction is only a tiebreaker,
        # not an external direction constraint.
        previous_direction="",
    )
    if decision is None or not decision.blocks:
        return None
    solution = _summarize_simple_walk_solution(decision.blocks)
    solution.update(
        {
            "solution_id": 0,
            "split_mode": "terminal_extreme_rebalance",
            "partition_profile": str(decision.profile_name),
            "partition_score": list(decision.score),
            "partition_endpoint_statuses": list(decision.block_endpoint_statuses),
            "right_boundary_pending_count": int(decision.right_boundary_pending_count),
        }
    )
    for block_id, block in enumerate(solution["blocks"]):
        block["solution_block_id"] = int(block_id)
        block["partition_endpoint_status"] = str(decision.block_endpoint_statuses[block_id])
        block["partition_profile"] = str(decision.profile_name)
    return solution


def _cached_terminal_extreme_solution(
    cache: dict[tuple[Any, ...], dict[str, Any] | None],
    *,
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int],
    preferred_first_direction: str = "",
    require_strict_long_endpoints: bool = True,
    max_output_blocks: int | None = None,
    allow_right_boundary_pending: bool = False,
    allowed_right_pending_lengths: Sequence[int] = (),
    pre_pending_min_endpoint_extreme_score: int = 0,
    pre_pending_min_strict_endpoint_score: int = 0,
) -> dict[str, Any] | None:
    """Memoize immutable domain solves within one terminal-rebalance pass."""
    def clone(value: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        cloned = dict(value)
        for field, item in tuple(cloned.items()):
            if not isinstance(item, list):
                continue
            cloned[field] = [
                {
                    key: list(child) if isinstance(child, list) else child
                    for key, child in row.items()
                }
                if isinstance(row, Mapping)
                else list(row)
                if isinstance(row, list)
                else row
                for row in item
            ]
        return cloned

    key = (
        tuple(int(value) for value in domain_segment_indices),
        tuple(int(value) for value in allowed_block_lengths),
        str(preferred_first_direction or ""),
        bool(require_strict_long_endpoints),
        None if max_output_blocks is None else int(max_output_blocks),
        bool(allow_right_boundary_pending),
        tuple(int(value) for value in allowed_right_pending_lengths),
        int(pre_pending_min_endpoint_extreme_score),
        int(pre_pending_min_strict_endpoint_score),
    )
    if key not in cache:
        cache[key] = clone(_terminal_extreme_solution_for_domain(
            domain_segment_indices=domain_segment_indices,
            segment_by_idx=segment_by_idx,
            allowed_block_lengths=allowed_block_lengths,
            preferred_first_direction=preferred_first_direction,
            require_strict_long_endpoints=require_strict_long_endpoints,
            max_output_blocks=max_output_blocks,
            allow_right_boundary_pending=allow_right_boundary_pending,
            allowed_right_pending_lengths=allowed_right_pending_lengths,
            pre_pending_min_endpoint_extreme_score=pre_pending_min_endpoint_extreme_score,
            pre_pending_min_strict_endpoint_score=pre_pending_min_strict_endpoint_score,
        ))
    return clone(cache[key])


def _terminal_extreme_rebalance_final_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int] = (3, 5, 7, 9, 11, 13),
    max_window_units: int = 5,
    max_window_segment_count: int = 41,
    max_iterations: int = 20,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Final-layer long-walk extreme adjustment and adjacent endpoint regrouping.

    The two requested terminal steps are implemented together as a local window
    optimizer:

    1. if a >=5-seg walk does not start/end on the expected strict high/low
       endpoints, the containing non-frozen local window is eligible;
    2. adjacent non-frozen units in that window are repartitioned so boundaries
       can move to better high/low turning points.

    Hard constraints:
    - frozen GG/DD blocks are never crossed or mutated;
    - replacements fully cover the same local segment range;
    - every replacement is an odd legal simple walk with >=3 segments;
    - adjacent directions must alternate.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = []
    solution_cache: dict[tuple[Any, ...], dict[str, Any] | None] = {}

    def is_protected(unit: Mapping[str, Any]) -> bool:
        return (
            bool(unit.get("frozen"))
            or str(unit.get("source_layer") or "") == "ggdd_frozen_split"
            or (
                str(unit.get("source_layer") or "") == "terminal_extreme_rebalance"
                and int(unit.get("terminal_rebalance_depth") or 0) >= 3
            )
        )

    def unit_indices(unit: Mapping[str, Any]) -> list[int]:
        return [int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx]

    def contiguous(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return int(left.get("end_seg_idx", -1)) + 1 == int(right.get("start_seg_idx", -2))

    def has_trigger(window_units: Sequence[Mapping[str, Any]]) -> bool:
        if not window_units:
            return False
        for unit in window_units:
            if str(unit.get("unit_type") or "") != "walk":
                return True
            segment_count = int(unit.get("segment_count") or 0)
            if segment_count >= 5 and int(unit.get("strict_endpoint_extreme_score") or 0) < 2:
                return True
        return False

    def has_long_weak_walk(window_units: Sequence[Mapping[str, Any]]) -> bool:
        return any(
            str(unit.get("unit_type") or "") == "walk"
            and int(unit.get("segment_count") or 0) >= 5
            and int(unit.get("strict_endpoint_extreme_score") or 0) < 2
            for unit in window_units
        )

    def satisfies_real_extreme_adjustment(blocks: Sequence[Mapping[str, Any]]) -> bool:
        """Accept only real, legal replacements for a weak long walk.

        A visual endpoint is not a segment boundary.  When a >=5-segment walk
        is adjusted, every replacement block must therefore be an actual odd
        simple walk whose first/last endpoint is its own strict high/low.
        This also rejects any path which leaves a one-segment fragment instead
        of silently absorbing or drawing it away.
        """
        if not blocks:
            return False
        return all(
            int(block.get("segment_count") or 0) >= 3
            and int(block.get("segment_count") or 0) % 2 == 1
            # The stated endpoint requirement starts at 5 segments.  A 3-seg
            # simple pivot block is allowed to remain as-is; forcing its ends
            # to extremes would over-split a legal basic consolidation.
            and (
                int(block.get("segment_count") or 0) < 5
                or int(block.get("strict_endpoint_extreme_score") or 0) == 2
            )
            for block in blocks
        )

    def metrics(rows: Sequence[Mapping[str, Any]], *, candidate: bool = False) -> tuple[Any, ...]:
        one_seg = 0
        residual = 0
        even = 0
        weak_long = 0
        weak_any = 0
        strict_both = 0
        strict_score = 0
        endpoint_score = 0
        favorable = 0
        pivot_count = 0
        for row in rows:
            segment_count = int(row.get("segment_count") or 0)
            unit_type = "walk" if candidate else str(row.get("unit_type") or "")
            if segment_count == 1:
                one_seg += 1
            if unit_type != "walk":
                residual += 1
            if segment_count % 2 == 0:
                even += 1
            strict = int(row.get("strict_endpoint_extreme_score") or 0)
            strict_score += strict
            if str(row.get("strict_endpoint_extreme_level") or "") == "both_strict":
                strict_both += 1
            if segment_count >= 5 and strict < 2:
                weak_long += 1
            if strict < 2:
                weak_any += 1
            endpoint_score += int(row.get("endpoint_extreme_score") or 0)
            pivot_count += int(row.get("pivot_window_count") or 0)
            if candidate:
                favorable += int(round(_candidate_favorable_move(row, segment_by_idx) * 1_000_000_000))
        return (
            -one_seg * 10000,
            -residual * 5000,
            -even * 3000,
            -weak_long * 1000,
            -weak_any * 80,
            strict_both * 50,
            strict_score * 20,
            endpoint_score * 8,
            pivot_count,
            favorable,
            -abs(len(rows)),
        )

    def outside_penalty(start_pos: int, end_pos: int, blocks: Sequence[Mapping[str, Any]]) -> int:
        if not blocks:
            return 2
        penalty = 0
        if start_pos > 0 and contiguous(units[start_pos - 1], units[start_pos]):
            if str(units[start_pos - 1].get("direction") or "") == str(blocks[0].get("direction") or ""):
                penalty += 1
        if end_pos + 1 < len(units) and contiguous(units[end_pos], units[end_pos + 1]):
            if str(units[end_pos + 1].get("direction") or "") == str(blocks[-1].get("direction") or ""):
                penalty += 1
        return penalty

    def source_stage1_ids(rows: Sequence[Mapping[str, Any]]) -> list[int]:
        ids: list[int] = []
        for row in rows:
            for value in row.get("source_stage1_trend_ids") or []:
                value = int(value)
                if value not in ids:
                    ids.append(value)
        return ids

    def build_replacement_units(
        *,
        window_units: Sequence[Mapping[str, Any]],
        solution: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        ids = source_stage1_ids(window_units)
        source_unit_ids = [int(row.get("final_unit_id", -1)) for row in window_units]
        source_labels = [str(row.get("label") or "") for row in window_units]
        next_depth = 1 + max(int(row.get("terminal_rebalance_depth") or 0) for row in window_units)
        rebuilt: list[dict[str, Any]] = []
        for block_pos, block in enumerate(solution.get("blocks") or []):
            block_label = f"TE{int(block['start_seg_idx'])}-{int(block['end_seg_idx'])}"
            row = _block_to_final_unit(
                unit_id=0,
                label=block_label,
                source_layer="terminal_extreme_rebalance",
                source_stage1_trend_ids=ids,
                block=block,
                segment_by_idx=segment_by_idx,
                frozen=False,
            )
            row.update(
                {
                    "source_final_unit_ids": source_unit_ids,
                    "source_final_unit_labels": source_labels,
                    "terminal_extreme_rebalance_rule": (
                        "local_non_frozen_window_repartition_for_strict_extreme_endpoints_and_shared_boundaries"
                    ),
                    "terminal_rebalance_depth": int(next_depth),
                }
            )
            rebuilt.append(row)
        return rebuilt

    iteration = 0
    while iteration < int(max_iterations):
        iteration += 1
        best: tuple[tuple[Any, ...], int, int, dict[str, Any]] | None = None

        for start_pos in range(len(units)):
            if is_protected(units[start_pos]):
                continue
            domain_indices: list[int] = []
            for end_pos in range(start_pos, min(len(units), start_pos + int(max_window_units))):
                if end_pos > start_pos and (
                    is_protected(units[end_pos]) or not contiguous(units[end_pos - 1], units[end_pos])
                ):
                    break
                domain_indices.extend(unit_indices(units[end_pos]))
                if len(domain_indices) > int(max_window_segment_count):
                    break
                window_units = units[start_pos : end_pos + 1]
                if not has_trigger(window_units):
                    continue

                solution = _cached_terminal_extreme_solution(
                    solution_cache,
                    domain_segment_indices=domain_indices,
                    segment_by_idx=segment_by_idx,
                    allowed_block_lengths=allowed_block_lengths,
                    preferred_first_direction=str(window_units[0].get("direction") or ""),
                    require_strict_long_endpoints=has_long_weak_walk(window_units),
                    max_output_blocks=len(window_units) + 2,
                )
                if solution is None:
                    continue
                blocks = [dict(block) for block in solution.get("blocks") or []]
                if not blocks:
                    continue
                # This is the user's hard rule, not a scoring preference:
                # a weak >=5-seg walk may be changed only when the real
                # replacement boundaries become high/low endpoints.  If the
                # necessary move would leave a 1-seg (or any non-strict) piece,
                # reject the adjustment and retain the old walk.
                # A long weak walk is adjusted only by a real-extreme solution.
                # Residual cleanup keeps its older, separate responsibility:
                # it may restore a legal full partition, but cannot be used to
                # pretend that a weak long walk was successfully adjusted.
                if has_long_weak_walk(window_units) and not satisfies_real_extreme_adjustment(blocks):
                    continue
                # Keep the terminal pass from exploding a coarse structure into
                # many tiny fragments.  It may add at most one block while
                # removing residuals/weak endpoints.  For a single long weak
                # walk, allow a 3-block repartition because this is exactly the
                # requested "inside-walk extreme adjustment" case.
                allowed_extra_blocks = 2
                if len(blocks) > len(window_units) + allowed_extra_blocks:
                    continue
                current_metrics = metrics(window_units)
                candidate_metrics = metrics(blocks, candidate=True)
                penalty = outside_penalty(start_pos, end_pos, blocks)
                score = (
                    int(candidate_metrics > current_metrics),
                    -int(penalty),
                    *candidate_metrics,
                    -abs(len(blocks) - len(window_units)),
                    -len(domain_indices),
                    -start_pos,
                )
                if candidate_metrics <= current_metrics:
                    continue
                if best is None or score > best[0]:
                    best = (score, start_pos, end_pos, solution)

        if best is None:
            break

        _, start_pos, end_pos, solution = best
        window_units = units[start_pos : end_pos + 1]
        is_real_long_walk_adjustment = has_long_weak_walk(window_units)
        rebuilt = build_replacement_units(window_units=window_units, solution=solution)
        if not rebuilt:
            break
        repairs.append(
            {
                "repair_type": "terminal_extreme_rebalance",
                "source_final_unit_ids": [int(row.get("final_unit_id", -1)) for row in window_units],
                "source_labels": [str(row.get("label") or "") for row in window_units],
                "source_range": [int(window_units[0]["start_seg_idx"]), int(window_units[-1]["end_seg_idx"])],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "replacement_directions": [str(row.get("direction") or "") for row in rebuilt],
                "replacement_segment_counts": [int(row.get("segment_count") or 0) for row in rebuilt],
                "replacement_strict_endpoint_scores": [
                    int(row.get("strict_endpoint_extreme_score") or 0) for row in rebuilt
                ],
                "partition_profile": str(solution.get("partition_profile") or ""),
                "repair_scope": (
                    "long_walk_real_extreme_adjustment"
                    if is_real_long_walk_adjustment
                    else "residual_or_boundary_legality_repair"
                ),
                "rule": (
                    "terminal_real_boundary_repartition_for_long_walk_extremes_no_visual_endpoint_and_no_one_seg_fragment"
                    if is_real_long_walk_adjustment
                    else "terminal_residual_or_boundary_repair_preserving_odd_full_cover_without_visual_endpoint"
                ),
            }
        )
        units[start_pos : end_pos + 1] = rebuilt
        units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))

    # A finite input tail is allowed to remain pending.  Full-cover partitioning
    # must not absorb a real internal high/low merely to avoid a final 1-2 segment
    # fragment.  For the physical suffix only, prefer two or more strict,
    # alternating walks plus a short pending tail over one weak long walk.
    if units:
        suffix = units[-1]
        suffix_indices = unit_indices(suffix)
        suffix_is_weak_long_walk = (
            not is_protected(suffix)
            and str(suffix.get("unit_type") or "") == "walk"
            and len(suffix_indices) >= 7
            and int(suffix.get("strict_endpoint_extreme_score") or 0) < 2
            and suffix_indices[-1] == max(int(idx) for idx in segment_by_idx)
        )
        if suffix_is_weak_long_walk:
            previous_direction = str(units[-2].get("direction") or "") if len(units) > 1 else ""
            solution = _terminal_extreme_solution_for_domain(
                domain_segment_indices=suffix_indices,
                segment_by_idx=segment_by_idx,
                allowed_block_lengths=allowed_block_lengths,
                preferred_first_direction=str(suffix.get("direction") or ""),
                require_strict_long_endpoints=True,
                max_output_blocks=4,
                allow_right_boundary_pending=True,
                allowed_right_pending_lengths=(1, 2),
                pre_pending_min_endpoint_extreme_score=2,
                pre_pending_min_strict_endpoint_score=1,
            )
            pending_count = int((solution or {}).get("right_boundary_pending_count") or 0)
            blocks = [dict(block) for block in (solution or {}).get("blocks") or []]
            solver_split_is_usable = (
                pending_count in {1, 2}
                and len(blocks) >= 2
                and (
                    not previous_direction
                    or str(blocks[0].get("direction") or "") != previous_direction
                )
            )
            if solver_split_is_usable and solution is not None:
                rebuilt = build_replacement_units(window_units=[suffix], solution=solution)
                pending_indices = suffix_indices[-pending_count:]
                first_pending = segment_by_idx[pending_indices[0]]
                last_pending = segment_by_idx[pending_indices[-1]]
                pending_direction = (
                    "up"
                    if float(last_pending.get("p2", 0.0)) >= float(first_pending.get("p1", 0.0))
                    else "down"
                )
                pending_unit = {
                    "final_unit_id": 0,
                    "label": f"TAIL{pending_indices[0]}-{pending_indices[-1]}",
                    "source_layer": "terminal_real_extreme_boundary_pending",
                    "source_stage1_trend_ids": list(suffix.get("source_stage1_trend_ids") or []),
                    "frozen": False,
                    "unit_type": "residual",
                    "start_seg_idx": int(pending_indices[0]),
                    "end_seg_idx": int(pending_indices[-1]),
                    "segment_indices": pending_indices,
                    "segment_count": int(len(pending_indices)),
                    "direction": pending_direction,
                    "start_price": float(first_pending.get("p1", _seg_low(first_pending))),
                    "end_price": float(last_pending.get("p2", _seg_high(last_pending))),
                    "strict_endpoint_extreme_score": 0,
                    "strict_endpoint_extreme_level": "boundary_pending",
                    "pivot_window_count": 0,
                    "source_final_unit_ids": [int(suffix.get("final_unit_id", -1))],
                    "source_final_unit_labels": [str(suffix.get("label") or "")],
                    "boundary_pending_candidate_reason": (
                        "real_internal_turning_point_precedes_incomplete_input_suffix"
                    ),
                }
                repairs.append(
                    {
                        "repair_type": "terminal_real_extreme_with_boundary_pending",
                        "source_final_unit_ids": [int(suffix.get("final_unit_id", -1))],
                        "source_labels": [str(suffix.get("label") or "")],
                        "source_range": [int(suffix_indices[0]), int(suffix_indices[-1])],
                        "replacement_ranges": [
                            [int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt
                        ],
                        "boundary_pending_range": [int(pending_indices[0]), int(pending_indices[-1])],
                        "rule": (
                            "physical_suffix_may_leave_1_or_2_segments_pending_instead_of_absorbing_a_real_extreme_turn"
                        ),
                    }
                )
                units[-1:] = [*rebuilt, pending_unit]

    return units, repairs


def _forward_recompose_endpoint_exception_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int] = (3, 5, 7, 9, 11, 13),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Repair a weak long final unit only with its following final unit.

    This is deliberately a *post* assembly patch.  It never changes Stage1,
    upgrade-A, or GG/DD source records.  It creates replacement final units
    from the anomalous unit plus exactly one following unit, retaining the
    source ids for audit.  A following GG/DD child may participate as input,
    but its upstream frozen record remains untouched.

    Normal >=5-seg blocks require strict high/low endpoints.  The sole
    accepted exception is a first segment that spans the full block range:
    its high is the block high and its low is the block low.  In that case the
    directional start endpoint must still be the expected extreme, but the
    final endpoint may be non-extreme.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    lengths = tuple(sorted({int(value) for value in allowed_block_lengths if int(value) >= 3 and int(value) % 2 == 1}))
    repairs: list[dict[str, Any]] = []
    tolerance = 1e-10

    def contiguous(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return int(left.get("end_seg_idx", -1)) + 1 == int(right.get("start_seg_idx", -2))

    def indices(row: Mapping[str, Any]) -> list[int]:
        return [int(idx) for idx in row.get("segment_indices") or [] if int(idx) in segment_by_idx]

    def is_anomaly(row: Mapping[str, Any]) -> bool:
        return (
            str(row.get("unit_type") or "") == "walk"
            and int(row.get("segment_count") or 0) >= 5
            and int(row.get("strict_endpoint_extreme_score") or 0) < 2
            and not bool(row.get("forward_endpoint_exception_accepted"))
        )

    def long_block_status(block: Mapping[str, Any]) -> tuple[bool, str]:
        """Return whether a >=5 block is strict or has the narrow span exception."""
        count = int(block.get("segment_count") or 0)
        if count < 5:
            return True, "short_block"
        if int(block.get("strict_endpoint_extreme_score") or 0) == 2:
            return True, "strict_both_endpoints"

        block_indices = [int(idx) for idx in block.get("segment_indices") or [] if int(idx) in segment_by_idx]
        if not block_indices:
            return False, "missing_source_segment"
        rows = [segment_by_idx[idx] for idx in block_indices]
        first = rows[0]
        low = min(_seg_low(row) for row in rows)
        high = max(_seg_high(row) for row in rows)
        spans_full_range = (
            abs(_seg_low(first) - low) <= tolerance
            and abs(_seg_high(first) - high) <= tolerance
        )
        direction = str(block.get("direction") or "")
        if direction == "up":
            start_is_expected = abs(float(first.get("p1", 0.0)) - low) <= tolerance
        else:
            start_is_expected = abs(float(first.get("p1", 0.0)) - high) <= tolerance
        if (
            spans_full_range
            and start_is_expected
            and _candidate_favorable_move(block, segment_by_idx) > 1e-10
        ):
            return True, "first_segment_spans_full_range_terminal_exception"
        return False, "long_block_non_extreme"

    def candidate_score(blocks: Sequence[Mapping[str, Any]]) -> tuple[Any, ...] | None:
        strict_long = 0
        span_exception_long = 0
        strict_all = 0
        favorable = 0
        for block in blocks:
            valid, status = long_block_status(block)
            if not valid:
                return None
            count = int(block.get("segment_count") or 0)
            if count >= 5:
                if status == "strict_both_endpoints":
                    strict_long += 1
                elif status == "first_segment_spans_full_range_terminal_exception":
                    span_exception_long += 1
            strict_all += int(block.get("strict_endpoint_extreme_score") or 0)
            favorable += int(round(_candidate_favorable_move(block, segment_by_idx) * 1_000_000_000))
        return (
            strict_long,
            span_exception_long,
            strict_all,
            favorable,
            -len(blocks),
        )

    def best_solution(domain_indices: Sequence[int], *, previous_direction: str) -> tuple[tuple[Any, ...], list[dict[str, Any]]] | None:
        memo: dict[tuple[int, str], tuple[tuple[Any, ...], list[dict[str, Any]]] | None] = {}
        zero = (0, 0, 0, 0, 0)

        def add(left: tuple[Any, ...], right: tuple[Any, ...]) -> tuple[Any, ...]:
            return tuple(a + b for a, b in zip(left, right))

        def solve(offset: int, prior_direction: str) -> tuple[tuple[Any, ...], list[dict[str, Any]]] | None:
            key = (int(offset), str(prior_direction))
            if key in memo:
                return memo[key]
            if offset == len(domain_indices):
                memo[key] = (zero, [])
                return memo[key]
            best: tuple[tuple[Any, ...], list[dict[str, Any]]] | None = None
            for length in lengths:
                block = _legal_simple_walk_candidate(
                    {"center_id": -1, "parent_trend_id": -1},
                    domain_indices,
                    segment_by_idx,
                    offset,
                    length,
                )
                if block is None:
                    continue
                direction = str(block.get("direction") or "")
                if prior_direction and direction == prior_direction:
                    continue
                block_score = candidate_score([block])
                if block_score is None:
                    continue
                tail = solve(int(block["end_offset"]) + 1, direction)
                if tail is None:
                    continue
                score = add(block_score, tail[0])
                path = [dict(block), *tail[1]]
                if best is None or score > best[0]:
                    best = (score, path)
            memo[key] = best
            return best

        return solve(0, previous_direction)

    pos = 0
    while pos + 1 < len(units):
        anomalous = units[pos]
        following = units[pos + 1]
        if not is_anomaly(anomalous) or not contiguous(anomalous, following):
            pos += 1
            continue

        domain_indices = [*indices(anomalous), *indices(following)]
        if len(domain_indices) < 6:
            pos += 1
            continue
        previous_direction = str(units[pos - 1].get("direction") or "") if pos > 0 and contiguous(units[pos - 1], anomalous) else ""
        profile = PartitionRuleProfile(
            name="forward_one_group_endpoint_exception",
            allowed_block_lengths=lengths,
            # Preserve the accepted legacy selection behavior: first choose
            # the globally best partition, then reject it if it expands the
            # two-unit window beyond two blocks.  Do not force a weaker local
            # two-block alternative just because it happens to fit the cap.
            max_output_blocks=None,
            require_strict_long_endpoints=True,
            allow_first_segment_full_range_terminal_exception=True,
        )

        def candidate_factory(start_offset: int, segment_count: int) -> Mapping[str, Any] | None:
            candidate = _legal_simple_walk_candidate(
                {"center_id": -1, "parent_trend_id": -1},
                domain_indices,
                segment_by_idx,
                start_offset,
                segment_count,
            )
            if candidate is None:
                return None
            row = dict(candidate)
            row["favorable_move"] = float(_candidate_favorable_move(row, segment_by_idx))
            return row

        decision = solve_partition_window(
            domain_indices,
            candidate_factory=candidate_factory,
            profile=profile,
            previous_direction=previous_direction,
        )
        if decision is None:
            pos += 1
            continue
        score = decision.score
        blocks = [dict(block) for block in decision.blocks]
        # This patch only re-cuts one anomalous unit together with one next
        # unit.  It must not turn that local two-unit window into a new chain
        # of tiny walks; otherwise it merely moves the fragmentation problem.
        if not blocks or len(blocks) > 2:
            pos += 1
            continue

        # Keep alternation with the first untouched unit on the right.
        if pos + 2 < len(units) and contiguous(following, units[pos + 2]):
            if str(blocks[-1].get("direction") or "") == str(units[pos + 2].get("direction") or ""):
                pos += 1
                continue
        source_ids = [int(anomalous.get("final_unit_id", -1)), int(following.get("final_unit_id", -1))]
        source_labels = [str(anomalous.get("label") or ""), str(following.get("label") or "")]
        source_stage1_ids: list[int] = []
        for source in (anomalous, following):
            for value in source.get("source_stage1_trend_ids") or []:
                value = int(value)
                if value not in source_stage1_ids:
                    source_stage1_ids.append(value)

        rebuilt: list[dict[str, Any]] = []
        exception_statuses: list[str] = []
        for block_pos, block in enumerate(blocks):
            valid, status = long_block_status(block)
            if not valid:
                rebuilt = []
                break
            row = _block_to_final_unit(
                unit_id=0,
                label=f"FE{int(block['start_seg_idx'])}-{int(block['end_seg_idx'])}",
                source_layer="forward_endpoint_exception_recomposition",
                source_stage1_trend_ids=source_stage1_ids,
                block=block,
                segment_by_idx=segment_by_idx,
                frozen=False,
            )
            row.update(
                {
                    "partition_profile": str(decision.profile_name),
                    "partition_endpoint_status": str(decision.block_endpoint_statuses[block_pos]),
                    "source_final_unit_ids": source_ids,
                    "source_final_unit_labels": source_labels,
                    "forward_endpoint_exception_accepted": status == "first_segment_spans_full_range_terminal_exception",
                    "forward_endpoint_exception_status": status,
                    "forward_endpoint_recomposition_rule": "anomalous_long_walk_plus_exactly_one_following_final_unit_repartitioned_on_real_l0_boundaries",
                    "crosses_frozen_source_unit": bool(following.get("frozen")),
                }
            )
            rebuilt.append(row)
            exception_statuses.append(status)
        if not rebuilt:
            pos += 1
            continue

        repairs.append(
            {
                "repair_type": "forward_endpoint_exception_recomposition",
                "source_final_unit_ids": source_ids,
                "source_labels": source_labels,
                "source_range": [int(anomalous["start_seg_idx"]), int(following["end_seg_idx"])],
                "replacement_ranges": [[int(row["start_seg_idx"]), int(row["end_seg_idx"])] for row in rebuilt],
                "replacement_directions": [str(row.get("direction") or "") for row in rebuilt],
                "replacement_segment_counts": [int(row.get("segment_count") or 0) for row in rebuilt],
                "replacement_long_block_statuses": exception_statuses,
                "partition_profile": str(decision.profile_name),
                "crosses_frozen_source_unit": bool(following.get("frozen")),
                "rule": "forward_one_group_recomposition_with_first_segment_full_range_terminal_endpoint_exception",
                "candidate_score": list(score),
            }
        )
        units[pos : pos + 2] = rebuilt
        pos += len(rebuilt)

    return units, repairs


def _annotate_final_units_effective_extreme_endpoints(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Attach visual/effective high-low endpoints after hard repartition.

    Coverage boundaries remain the accepted final-unit segment ranges.  These
    fields are for drawing / L1 range visualization only, and handle the cases
    where an atomic L0 segment range cannot be cut further without producing
    a 1-seg or illegal even fragment.
    """
    rows: list[dict[str, Any]] = []
    for unit in final_units:
        row = dict(unit)
        segment_indices = [int(idx) for idx in row.get("segment_indices") or [] if int(idx) in segment_by_idx]
        if len(segment_indices) >= 2:
            effective = _select_effective_l1_extreme_endpoints(
                segment_indices,
                segment_by_idx,
                direction=str(row.get("direction") or ""),
            )
            row.update(effective)
            row["effective_endpoint_is_visual_only"] = True
        rows.append(row)
    return rows


def _merge_local_window_when_effective_extremes_are_better(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    max_window_units: int = 5,
    max_window_segment_count: int = 21,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Coarsen a local non-frozen window when one larger walk has better endpoints.

    This is deliberately after hard splitting: if several tiny legal blocks
    still leave an endpoint-weak fragment, but the whole local window is one
    legal odd walk whose effective high/low endpoints are both valid, prefer
    the coherent larger walk.  This implements the final "adjacent endpoint
    merge" intent without touching frozen GG/DD blocks.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = []

    def protected(unit: Mapping[str, Any]) -> bool:
        return bool(unit.get("frozen")) or str(unit.get("source_layer") or "") == "ggdd_frozen_split"

    def contiguous(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return int(left.get("end_seg_idx", -1)) + 1 == int(right.get("start_seg_idx", -2))

    def indices(rows: Sequence[Mapping[str, Any]]) -> list[int]:
        result: list[int] = []
        for row in rows:
            result.extend(int(idx) for idx in row.get("segment_indices") or [] if int(idx) in segment_by_idx)
        return result

    def effective_score_for(row: Mapping[str, Any]) -> int:
        inds = [int(idx) for idx in row.get("segment_indices") or [] if int(idx) in segment_by_idx]
        if len(inds) < 2:
            return 0
        return int(
            _select_effective_l1_extreme_endpoints(
                inds,
                segment_by_idx,
                direction=str(row.get("direction") or ""),
            ).get("effective_endpoint_extreme_score")
            or 0
        )

    def window_has_effective_weak(rows: Sequence[Mapping[str, Any]]) -> bool:
        return any(
            str(row.get("unit_type") or "") == "walk"
            and int(row.get("segment_count") or 0) >= 5
            and effective_score_for(row) < 2
            for row in rows
        )

    changed = True
    while changed:
        changed = False
        best: tuple[tuple[Any, ...], int, int, dict[str, Any]] | None = None
        for start in range(len(units)):
            if protected(units[start]):
                continue
            for end in range(start + 1, min(len(units), start + int(max_window_units))):
                if protected(units[end]) or not contiguous(units[end - 1], units[end]):
                    break
                rows = units[start : end + 1]
                if not window_has_effective_weak(rows):
                    continue
                domain_indices = indices(rows)
                if len(domain_indices) > int(max_window_segment_count) or len(domain_indices) < 5:
                    continue
                candidate = _legal_simple_walk_candidate(
                    {"center_id": -1, "parent_trend_id": -1},
                    domain_indices,
                    segment_by_idx,
                    0,
                    len(domain_indices),
                )
                if candidate is None:
                    continue
                if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                    continue
                effective = _select_effective_l1_extreme_endpoints(
                    domain_indices,
                    segment_by_idx,
                    direction=str(candidate.get("direction") or ""),
                )
                if int(effective.get("effective_endpoint_extreme_score") or 0) < 2:
                    continue
                # Keep direction alternation with neighbors.
                direction = str(candidate.get("direction") or "")
                if start > 0 and contiguous(units[start - 1], units[start]) and str(units[start - 1].get("direction") or "") == direction:
                    continue
                if end + 1 < len(units) and contiguous(units[end], units[end + 1]) and str(units[end + 1].get("direction") or "") == direction:
                    continue
                old_effective_weak = sum(1 for row in rows if effective_score_for(row) < 2)
                score = (
                    old_effective_weak,
                    len(domain_indices),
                    -len(rows),
                    int(candidate.get("strict_endpoint_extreme_score") or 0),
                    -start,
                )
                if best is None or score > best[0]:
                    best = (score, start, end, {**candidate, **effective})
        if best is None:
            break
        _, start, end, candidate = best
        rows = units[start : end + 1]
        source_ids = [int(row.get("final_unit_id", -1)) for row in rows]
        source_labels = [str(row.get("label") or "") for row in rows]
        block = dict(candidate)
        label = f"EM{int(block['start_seg_idx'])}-{int(block['end_seg_idx'])}"
        merged = _block_to_final_unit(
            unit_id=0,
            label=label,
            source_layer="terminal_effective_endpoint_merge",
            source_stage1_trend_ids=[
                int(value)
                for row in rows
                for value in row.get("source_stage1_trend_ids") or []
            ],
            block=block,
            segment_by_idx=segment_by_idx,
            frozen=False,
        )
        merged.update(
            {
                "source_final_unit_ids": source_ids,
                "source_final_unit_labels": source_labels,
                "terminal_effective_endpoint_merge_rule": "merge_adjacent_non_frozen_walks_when_whole_window_has_better_effective_extremes",
            }
        )
        repairs.append(
            {
                "repair_type": "terminal_effective_endpoint_merge",
                "source_final_unit_ids": source_ids,
                "source_labels": source_labels,
                "source_range": [int(rows[0]["start_seg_idx"]), int(rows[-1]["end_seg_idx"])],
                "replacement_ranges": [[int(merged["start_seg_idx"]), int(merged["end_seg_idx"])]],
                "replacement_directions": [str(merged.get("direction") or "")],
                "replacement_segment_counts": [int(merged.get("segment_count") or 0)],
                "rule": "coarsen_local_window_for_effective_high_low_endpoints",
            }
        )
        units[start : end + 1] = [merged]
        changed = True
    return units, repairs


def _build_candidate_l1_segment_from_final_unit(
    *,
    l1_id: int,
    unit: Mapping[str, Any],
    candidate: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    confirmation_status: str,
    confirmation_reasons: Sequence[str],
) -> dict[str, Any]:
    segment_indices = [int(idx) for idx in candidate.get("segment_indices") or [] if int(idx) in segment_by_idx]
    start_idx, end_idx = int(segment_indices[0]), int(segment_indices[-1])
    start_segment = segment_by_idx[start_idx]
    end_segment = segment_by_idx[end_idx]
    rows = [segment_by_idx[idx] for idx in segment_indices]
    direction = str(candidate.get("direction") or unit.get("direction") or "")
    return {
        "idx": int(l1_id),
        "name": f"L1.{int(l1_id)}",
        "source": "l0_same_level_confirmed_walk",
        "source_final_unit_id": int(unit.get("final_unit_id", -1)),
        "source_final_unit_label": str(unit.get("label") or ""),
        "source_layer": str(unit.get("source_layer") or ""),
        "source_stage1_trend_ids": [int(value) for value in unit.get("source_stage1_trend_ids") or []],
        "begin_l0_seg_idx": int(start_idx),
        "end_l0_seg_idx": int(end_idx),
        "source_l0_segment_indices": segment_indices,
        "segment_count": int(len(segment_indices)),
        "direction": direction,
        "dir": "UP" if direction == "up" else ("DOWN" if direction == "down" else "FLAT"),
        "begin_idx": int(start_segment.get("begin_idx", start_idx)),
        "end_idx": int(end_segment.get("end_idx", end_idx)),
        "t1": str(start_segment.get("t1") or ""),
        "t2": str(end_segment.get("t2") or ""),
        "p1": float(start_segment.get("p1", _seg_low(start_segment))),
        "p2": float(end_segment.get("p2", _seg_high(end_segment))),
        "high": float(max(_seg_high(row) for row in rows)),
        "low": float(min(_seg_low(row) for row in rows)),
        "is_sure": bool(all(bool(row.get("is_sure", True)) for row in rows)),
        "confirmation_status": str(confirmation_status),
        "confirmation_reasons": [str(reason) for reason in confirmation_reasons],
        "endpoint_extreme_score": int(candidate.get("endpoint_extreme_score") or 0),
        "strict_endpoint_extreme_score": int(candidate.get("strict_endpoint_extreme_score") or 0),
        "strict_endpoint_extreme_level": str(candidate.get("strict_endpoint_extreme_level") or ""),
        "pivot_window_count": int(candidate.get("pivot_window_count") or 0),
        "pivot_windows": [dict(row) for row in candidate.get("pivot_windows") or []],
        "favorable_move": float(_candidate_favorable_move(candidate, segment_by_idx)),
        "rule": "confirmed_l1_requires_legal_odd_l0_same_level_walk_positive_move_and_both_endpoint_extremes",
    }


def _l0_endpoint_points_for_indices(
    segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return ordered start/end price points of a L0 segment range."""
    points: list[dict[str, Any]] = []
    for pos, idx in enumerate(int(value) for value in segment_indices if int(value) in segment_by_idx):
        segment = segment_by_idx[idx]
        points.append(
            {
                "order": int(pos * 2),
                "x": float(idx - 1),
                "l0_seg_idx": int(idx),
                "point_side": "start",
                "price": float(segment.get("p1", _seg_low(segment))),
                "time": str(segment.get("t1") or ""),
            }
        )
        points.append(
            {
                "order": int(pos * 2 + 1),
                "x": float(idx),
                "l0_seg_idx": int(idx),
                "point_side": "end",
                "price": float(segment.get("p2", _seg_high(segment))),
                "time": str(segment.get("t2") or ""),
            }
        )
    return points


def _select_effective_l1_extreme_endpoints(
    segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    *,
    direction: str,
) -> dict[str, Any]:
    """Choose the strongest chronological internal extreme pair for L1 drawing.

    The L0 coverage range is not changed here.  This final fallback only moves
    the effective L1 line endpoints to the best available high/low turning
    points inside that accepted range.
    """
    points = _l0_endpoint_points_for_indices(segment_indices, segment_by_idx)
    if len(points) < 2:
        return {
            "effective_endpoint_rule": "fallback_raw_boundary_no_points",
            "effective_endpoint_adjusted": False,
            "effective_endpoint_extreme_score": 0,
            "effective_endpoint_extreme_level": "none",
        }

    raw_start = points[0]
    raw_end = points[-1]
    direction = str(direction or "")
    tolerance = 1e-10
    best_pair: tuple[dict[str, Any], dict[str, Any]] | None = None
    best_score: tuple[float, int, int, int] | None = None

    for left_pos, left in enumerate(points):
        for right_pos in range(left_pos + 1, len(points)):
            right = points[right_pos]
            move = (
                float(left["price"]) - float(right["price"])
                if direction == "down"
                else float(right["price"]) - float(left["price"])
            )
            if move < -tolerance:
                continue
            span = int(right["order"]) - int(left["order"])
            score = (float(move), int(span), -int(left["order"]), int(right["order"]))
            if best_score is None or score > best_score:
                best_score = score
                best_pair = (left, right)

    if best_pair is None or best_score is None or best_score[0] <= tolerance:
        best_pair = (raw_start, raw_end)
        best_score = (
            abs(float(raw_end["price"]) - float(raw_start["price"])),
            int(raw_end["order"]) - int(raw_start["order"]),
            0,
            0,
        )

    start_point, end_point = best_pair
    prices = [float(point["price"]) for point in points]
    min_price = min(prices)
    max_price = max(prices)
    if direction == "down":
        start_ok = abs(float(start_point["price"]) - max_price) <= tolerance
        end_ok = abs(float(end_point["price"]) - min_price) <= tolerance
    else:
        start_ok = abs(float(start_point["price"]) - min_price) <= tolerance
        end_ok = abs(float(end_point["price"]) - max_price) <= tolerance
    extreme_score = int(start_ok) + int(end_ok)
    if extreme_score == 2:
        extreme_level = "both_effective_extreme"
    elif extreme_score == 1:
        extreme_level = "one_effective_extreme"
    else:
        extreme_level = "chronological_best_not_global_extreme"

    adjusted = (
        int(start_point["l0_seg_idx"]) != int(raw_start["l0_seg_idx"])
        or str(start_point["point_side"]) != str(raw_start["point_side"])
        or int(end_point["l0_seg_idx"]) != int(raw_end["l0_seg_idx"])
        or str(end_point["point_side"]) != str(raw_end["point_side"])
    )
    return {
        "effective_endpoint_rule": "chronological_internal_extreme_pair",
        "effective_endpoint_adjusted": bool(adjusted),
        "effective_begin_l0_seg_idx": int(start_point["l0_seg_idx"]),
        "effective_end_l0_seg_idx": int(end_point["l0_seg_idx"]),
        "effective_begin_point_side": str(start_point["point_side"]),
        "effective_end_point_side": str(end_point["point_side"]),
        "effective_x1": float(start_point["x"]),
        "effective_x2": float(end_point["x"]),
        "effective_t1": str(start_point["time"]),
        "effective_t2": str(end_point["time"]),
        "effective_p1": float(start_point["price"]),
        "effective_p2": float(end_point["price"]),
        "effective_favorable_move": float(best_score[0]),
        "effective_endpoint_extreme_score": int(extreme_score),
        "effective_endpoint_extreme_level": str(extreme_level),
        "raw_endpoint_x1": float(raw_start["x"]),
        "raw_endpoint_x2": float(raw_end["x"]),
        "raw_endpoint_p1": float(raw_start["price"]),
        "raw_endpoint_p2": float(raw_end["price"]),
    }


def _merge_l1_unit_group_for_final_fallback(
    group: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    reason: str,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    segment_indices: list[int] = []
    source_final_unit_ids: list[int] = []
    source_labels: list[str] = []
    source_stage1_ids: list[int] = []
    for unit in group:
        segment_indices.extend(int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx)
        if unit.get("source_final_unit_ids"):
            source_final_unit_ids.extend(int(idx) for idx in unit.get("source_final_unit_ids") or [])
        else:
            source_final_unit_ids.append(int(unit.get("final_unit_id", -1)))
        if unit.get("source_final_unit_labels"):
            source_labels.extend(str(label) for label in unit.get("source_final_unit_labels") or [])
        else:
            source_labels.append(str(unit.get("label") or ""))
        for stage1_id in unit.get("source_stage1_trend_ids") or []:
            stage1_id = int(stage1_id)
            if stage1_id not in source_stage1_ids:
                source_stage1_ids.append(stage1_id)

    segment_indices = [int(idx) for idx in segment_indices]
    start_idx, end_idx = int(segment_indices[0]), int(segment_indices[-1])
    start_segment = segment_by_idx[start_idx]
    end_segment = segment_by_idx[end_idx]
    segment_count = int(len(segment_indices))
    first_label = source_labels[0] if source_labels else ""
    last_label = source_labels[-1] if source_labels else first_label
    label = first_label if first_label == last_label else f"{first_label}..{last_label}"
    return {
        "final_unit_id": int(source_final_unit_ids[0] if source_final_unit_ids else -1),
        "source_final_unit_ids": source_final_unit_ids,
        "source_final_unit_labels": source_labels,
        "label": str(label),
        "source_layer": str(reason),
        "source_stage1_trend_ids": source_stage1_ids,
        "frozen": bool(all(bool(unit.get("frozen")) for unit in group)),
        "unit_type": "walk" if segment_count >= 3 and segment_count % 2 == 1 else "residual",
        "start_seg_idx": int(start_idx),
        "end_seg_idx": int(end_idx),
        "segment_indices": segment_indices,
        "segment_count": int(segment_count),
        "direction": str(direction),
        "start_price": float(start_segment.get("p1", _seg_low(start_segment))),
        "end_price": float(end_segment.get("p2", _seg_high(end_segment))),
        "strict_endpoint_extreme_score": 0,
        "strict_endpoint_extreme_level": "",
        "pivot_window_count": 0,
        "l1_final_fallback_reason": str(reason),
    }


def _normalize_l1_units_with_final_extreme_fallback(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """L1-only final fallback after the accepted L0 same-level split."""
    units: list[dict[str, Any]] = []
    for unit in final_units:
        row = dict(unit)
        row["source_final_unit_ids"] = [int(unit.get("final_unit_id", -1))]
        row["source_final_unit_labels"] = [str(unit.get("label") or "")]
        units.append(row)
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = []

    def contiguous(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
        return int(left.get("end_seg_idx", -1)) + 1 == int(right.get("start_seg_idx", -1))

    def effective_score(unit: Mapping[str, Any], *, direction: str | None = None) -> int:
        score = _select_effective_l1_extreme_endpoints(
            [int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx],
            segment_by_idx,
            direction=str(direction or unit.get("direction") or ""),
        )
        return int(score.get("effective_endpoint_extreme_score") or 0)

    changed = True
    while changed:
        changed = False
        i = 1
        while i < len(units) - 1:
            left, mid, right = units[i - 1], units[i], units[i + 1]
            if (
                contiguous(left, mid)
                and contiguous(mid, right)
                and str(left.get("direction") or "") == str(right.get("direction") or "")
                and str(mid.get("unit_type") or "") != "walk"
            ):
                merged_count = int(left.get("segment_count") or 0) + int(mid.get("segment_count") or 0) + int(right.get("segment_count") or 0)
                if merged_count >= 3 and merged_count % 2 == 1:
                    merged = _merge_l1_unit_group_for_final_fallback(
                        [left, mid, right],
                        direction=str(left.get("direction") or ""),
                        reason="l1_final_fallback_absorb_residual_between_same_direction_units",
                        segment_by_idx=segment_by_idx,
                    )
                    repairs.append(
                        {
                            "repair_type": "absorb_residual_between_same_direction_units",
                            "source_final_unit_ids": merged["source_final_unit_ids"],
                            "merged_range": [int(merged["start_seg_idx"]), int(merged["end_seg_idx"])],
                            "direction": str(merged["direction"]),
                            "segment_count": int(merged["segment_count"]),
                        }
                    )
                    units[i - 1 : i + 2] = [merged]
                    changed = True
                    i = max(1, i - 1)
                    continue
            i += 1

        i = 1
        while i < len(units) - 1:
            left, mid, right = units[i - 1], units[i], units[i + 1]
            left_direction = str(left.get("direction") or "")
            mid_direction = str(mid.get("direction") or "")
            right_direction = str(right.get("direction") or "")
            if (
                contiguous(left, mid)
                and contiguous(mid, right)
                and left_direction
                and left_direction == right_direction
                and mid_direction
                and mid_direction != left_direction
                and (
                    effective_score(left) < 2
                    or effective_score(mid) < 2
                    or effective_score(right) < 2
                )
            ):
                merged_count = int(left.get("segment_count") or 0) + int(mid.get("segment_count") or 0) + int(right.get("segment_count") or 0)
                if merged_count >= 3 and merged_count % 2 == 1:
                    merged = _merge_l1_unit_group_for_final_fallback(
                        [left, mid, right],
                        direction=left_direction,
                        reason="l1_final_fallback_absorb_weak_reversal_triple_between_same_direction_units",
                        segment_by_idx=segment_by_idx,
                    )
                    if effective_score(merged, direction=left_direction) == 2:
                        repairs.append(
                            {
                                "repair_type": "absorb_weak_reversal_triple_between_same_direction_units",
                                "source_final_unit_ids": merged["source_final_unit_ids"],
                                "merged_range": [int(merged["start_seg_idx"]), int(merged["end_seg_idx"])],
                                "direction": str(merged["direction"]),
                                "segment_count": int(merged["segment_count"]),
                            }
                        )
                        units[i - 1 : i + 2] = [merged]
                        changed = True
                        i = max(1, i - 1)
                        continue
            i += 1

        i = 0
        while i < len(units) - 1:
            left, right = units[i], units[i + 1]
            if contiguous(left, right) and str(left.get("direction") or "") == str(right.get("direction") or ""):
                merged_count = int(left.get("segment_count") or 0) + int(right.get("segment_count") or 0)
                if merged_count >= 3 and merged_count % 2 == 1:
                    merged = _merge_l1_unit_group_for_final_fallback(
                        [left, right],
                        direction=str(left.get("direction") or ""),
                        reason="l1_final_fallback_merge_adjacent_same_direction_units",
                        segment_by_idx=segment_by_idx,
                    )
                    repairs.append(
                        {
                            "repair_type": "merge_adjacent_same_direction_units",
                            "source_final_unit_ids": merged["source_final_unit_ids"],
                            "merged_range": [int(merged["start_seg_idx"]), int(merged["end_seg_idx"])],
                            "direction": str(merged["direction"]),
                            "segment_count": int(merged["segment_count"]),
                        }
                    )
                    units[i : i + 2] = [merged]
                    changed = True
                    i = max(0, i - 1)
                    continue
            i += 1

        if len(units) >= 2:
            first, second = units[0], units[1]
            merged_count = int(first.get("segment_count") or 0) + int(second.get("segment_count") or 0)
            if (
                str(first.get("unit_type") or "") != "walk"
                and contiguous(first, second)
                and merged_count >= 3
                and merged_count % 2 == 1
            ):
                merged = _merge_l1_unit_group_for_final_fallback(
                    [first, second],
                    direction=str(second.get("direction") or first.get("direction") or ""),
                    reason="l1_final_fallback_absorb_edge_residual_into_next_unit",
                    segment_by_idx=segment_by_idx,
                )
                repairs.append(
                    {
                        "repair_type": "absorb_edge_residual_into_next_unit",
                        "source_final_unit_ids": merged["source_final_unit_ids"],
                        "merged_range": [int(merged["start_seg_idx"]), int(merged["end_seg_idx"])],
                        "direction": str(merged["direction"]),
                        "segment_count": int(merged["segment_count"]),
                    }
                )
                units[0:2] = [merged]
                changed = True

        if len(units) >= 3:
            first, second, third = units[0], units[1], units[2]
            first_direction = str(first.get("direction") or "")
            second_direction = str(second.get("direction") or "")
            third_direction = str(third.get("direction") or "")
            merged_count = (
                int(first.get("segment_count") or 0)
                + int(second.get("segment_count") or 0)
                + int(third.get("segment_count") or 0)
            )
            if (
                contiguous(first, second)
                and contiguous(second, third)
                and first_direction
                and first_direction == third_direction
                and second_direction != first_direction
                and effective_score(first) < 2
                and merged_count >= 3
                and merged_count % 2 == 1
            ):
                merged = _merge_l1_unit_group_for_final_fallback(
                    [first, second, third],
                    direction=first_direction,
                    reason="l1_final_fallback_absorb_weak_edge_reversal_triple",
                    segment_by_idx=segment_by_idx,
                )
                if effective_score(merged, direction=first_direction) == 2:
                    repairs.append(
                        {
                            "repair_type": "absorb_weak_edge_reversal_triple",
                            "source_final_unit_ids": merged["source_final_unit_ids"],
                            "merged_range": [int(merged["start_seg_idx"]), int(merged["end_seg_idx"])],
                            "direction": str(merged["direction"]),
                            "segment_count": int(merged["segment_count"]),
                        }
                    )
                    units[0:3] = [merged]
                    changed = True

        if len(units) >= 2:
            prev, last = units[-2], units[-1]
            merged_count = int(prev.get("segment_count") or 0) + int(last.get("segment_count") or 0)
            if (
                str(last.get("unit_type") or "") != "walk"
                and contiguous(prev, last)
                and merged_count >= 3
                and merged_count % 2 == 1
            ):
                merged = _merge_l1_unit_group_for_final_fallback(
                    [prev, last],
                    direction=str(prev.get("direction") or last.get("direction") or ""),
                    reason="l1_final_fallback_absorb_edge_residual_into_previous_unit",
                    segment_by_idx=segment_by_idx,
                )
                repairs.append(
                    {
                        "repair_type": "absorb_edge_residual_into_previous_unit",
                        "source_final_unit_ids": merged["source_final_unit_ids"],
                        "merged_range": [int(merged["start_seg_idx"]), int(merged["end_seg_idx"])],
                        "direction": str(merged["direction"]),
                        "segment_count": int(merged["segment_count"]),
                    }
                )
                units[-2:] = [merged]
                changed = True

        if len(units) >= 3:
            left, mid, last = units[-3], units[-2], units[-1]
            left_direction = str(left.get("direction") or "")
            mid_direction = str(mid.get("direction") or "")
            last_direction = str(last.get("direction") or "")
            merged_count = (
                int(left.get("segment_count") or 0)
                + int(mid.get("segment_count") or 0)
                + int(last.get("segment_count") or 0)
            )
            if (
                contiguous(left, mid)
                and contiguous(mid, last)
                and left_direction
                and left_direction == last_direction
                and mid_direction != left_direction
                and effective_score(last) < 2
                and merged_count >= 3
                and merged_count % 2 == 1
            ):
                merged = _merge_l1_unit_group_for_final_fallback(
                    [left, mid, last],
                    direction=left_direction,
                    reason="l1_final_fallback_absorb_weak_edge_reversal_triple",
                    segment_by_idx=segment_by_idx,
                )
                if effective_score(merged, direction=left_direction) == 2:
                    repairs.append(
                        {
                            "repair_type": "absorb_weak_edge_reversal_triple",
                            "source_final_unit_ids": merged["source_final_unit_ids"],
                            "merged_range": [int(merged["start_seg_idx"]), int(merged["end_seg_idx"])],
                            "direction": str(merged["direction"]),
                            "segment_count": int(merged["segment_count"]),
                        }
                    )
                    units[-3:] = [merged]
                    changed = True

    for normalized_id, unit in enumerate(units):
        unit["l1_normalized_unit_id"] = int(normalized_id)
    return [dict(unit) for unit in units], repairs


def _build_accepted_l1_range_from_final_unit(
    *,
    l1_id: int,
    unit: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    strict_candidate: Mapping[str, Any] | None,
    strict_audit_reasons: Sequence[str],
) -> dict[str, Any]:
    segment_indices = [int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx]
    start_idx, end_idx = int(segment_indices[0]), int(segment_indices[-1])
    start_segment = segment_by_idx[start_idx]
    end_segment = segment_by_idx[end_idx]
    rows = [segment_by_idx[idx] for idx in segment_indices]
    direction = str(unit.get("direction") or "")
    strict_status = "strict_confirmed" if not strict_audit_reasons else "strict_pending"
    raw_p1 = float(start_segment.get("p1", _seg_low(start_segment)))
    raw_p2 = float(end_segment.get("p2", _seg_high(end_segment)))
    return {
        "idx": int(l1_id),
        "name": f"L1.{int(l1_id)}",
        "source": "l0_same_level_accepted_split_range",
        "source_final_unit_id": int(unit.get("final_unit_id", -1)),
        "source_final_unit_label": str(unit.get("label") or ""),
        "source_layer": str(unit.get("source_layer") or ""),
        "source_unit_type": str(unit.get("unit_type") or ""),
        "source_stage1_trend_ids": [int(value) for value in unit.get("source_stage1_trend_ids") or []],
        "begin_l0_seg_idx": int(start_idx),
        "end_l0_seg_idx": int(end_idx),
        "source_l0_segment_indices": segment_indices,
        "segment_count": int(len(segment_indices)),
        "direction": direction,
        "dir": "UP" if direction == "up" else ("DOWN" if direction == "down" else "FLAT"),
        "begin_idx": int(start_segment.get("begin_idx", start_idx)),
        "end_idx": int(end_segment.get("end_idx", end_idx)),
        "t1": str(start_segment.get("t1") or ""),
        "t2": str(end_segment.get("t2") or ""),
        "p1": float(raw_p1),
        "p2": float(raw_p2),
        "effective_endpoint_rule": str(unit.get("effective_endpoint_rule") or ""),
        "effective_endpoint_adjusted": bool(unit.get("effective_endpoint_adjusted", False)),
        "effective_begin_l0_seg_idx": unit.get("effective_begin_l0_seg_idx"),
        "effective_end_l0_seg_idx": unit.get("effective_end_l0_seg_idx"),
        "effective_begin_point_side": str(unit.get("effective_begin_point_side") or ""),
        "effective_end_point_side": str(unit.get("effective_end_point_side") or ""),
        "effective_x1": unit.get("effective_x1"),
        "effective_x2": unit.get("effective_x2"),
        "effective_p1": unit.get("effective_p1"),
        "effective_p2": unit.get("effective_p2"),
        "effective_endpoint_extreme_score": int(unit.get("effective_endpoint_extreme_score") or 0),
        "effective_endpoint_extreme_level": str(unit.get("effective_endpoint_extreme_level") or ""),
        "high": float(max(_seg_high(row) for row in rows)),
        "low": float(min(_seg_low(row) for row in rows)),
        "is_sure": bool(all(bool(row.get("is_sure", True)) for row in rows)),
        "confirmation_status": "accepted_from_l0_same_level_split",
        "confirmation_reasons": ["user_accepted_l0_same_level_dashed_split_as_l1_range"],
        "strict_audit_status": strict_status,
        "strict_audit_reasons": [str(reason) for reason in strict_audit_reasons],
        "endpoint_extreme_score": int((strict_candidate or {}).get("endpoint_extreme_score") or 0),
        "strict_endpoint_extreme_score": int((strict_candidate or {}).get("strict_endpoint_extreme_score") or 0),
        "strict_endpoint_extreme_level": str((strict_candidate or {}).get("strict_endpoint_extreme_level") or ""),
        "pivot_window_count": int((strict_candidate or {}).get("pivot_window_count") or 0),
        "pivot_windows": [dict(row) for row in (strict_candidate or {}).get("pivot_windows") or []],
        "favorable_move": float(_candidate_favorable_move(strict_candidate, segment_by_idx)) if strict_candidate else 0.0,
        "rule": "accepted_l1_range_directly_maps_one_l0_same_level_final_unit_without_boundary_mutation",
    }

def _apply_l1_shared_turn_anchor_alignment(
    confirmed_l1_segments: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    window_size: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Make adjacent L1 lines share the same visual turning point.

    Coverage still comes from each confirmed L1 range.  This function only
    rewrites effective drawing endpoints:
    - up -> down shares a local high anchor;
    - down -> up shares a local low anchor.
    """
    rows = [
        dict(row)
        for row in sorted(
            confirmed_l1_segments,
            key=lambda item: (
                int(item.get("begin_l0_seg_idx", 0)),
                int(item.get("end_l0_seg_idx", 0)),
                int(item.get("idx", 0)),
            ),
        )
    ]
    anchors: list[dict[str, Any]] = []
    if len(rows) < 2:
        return rows, anchors

    def choose_anchor(
        *,
        left_indices: Sequence[int],
        right_indices: Sequence[int],
        anchor_kind: str,
    ) -> dict[str, Any] | None:
        left_tail = [int(idx) for idx in left_indices[-max(1, int(window_size)) :] if int(idx) in segment_by_idx]
        right_head = [int(idx) for idx in right_indices[: max(1, int(window_size))] if int(idx) in segment_by_idx]
        combined: list[int] = []
        for idx in [*left_tail, *right_head]:
            if idx not in combined:
                combined.append(idx)
        points = _l0_endpoint_points_for_indices(combined, segment_by_idx)
        if not points:
            return None
        boundary_order = max(0.0, len(left_tail) * 2 - 0.5)
        if anchor_kind == "high":
            return max(
                points,
                key=lambda point: (
                    float(point["price"]),
                    -abs(float(point["order"]) - boundary_order),
                    -float(point["order"]),
                ),
            )
        return min(
            points,
            key=lambda point: (
                float(point["price"]),
                abs(float(point["order"]) - boundary_order),
                float(point["order"]),
            ),
        )

    def write_left_end(row: dict[str, Any], anchor: Mapping[str, Any]) -> None:
        row["effective_end_l0_seg_idx"] = int(anchor["l0_seg_idx"])
        row["effective_end_point_side"] = str(anchor["point_side"])
        row["effective_x2"] = float(anchor["x"])
        row["effective_t2"] = str(anchor["time"])
        row["effective_p2"] = float(anchor["price"])
        row["p2"] = float(anchor["price"])
        row["effective_endpoint_adjusted"] = True
        row["effective_endpoint_rule"] = f"{row.get('effective_endpoint_rule', '')}+shared_turn_anchor"

    def write_right_begin(row: dict[str, Any], anchor: Mapping[str, Any]) -> None:
        row["effective_begin_l0_seg_idx"] = int(anchor["l0_seg_idx"])
        row["effective_begin_point_side"] = str(anchor["point_side"])
        row["effective_x1"] = float(anchor["x"])
        row["effective_t1"] = str(anchor["time"])
        row["effective_p1"] = float(anchor["price"])
        row["p1"] = float(anchor["price"])
        row["effective_endpoint_adjusted"] = True
        row["effective_endpoint_rule"] = f"{row.get('effective_endpoint_rule', '')}+shared_turn_anchor"

    for pair_id, (left, right) in enumerate(zip(rows, rows[1:])):
        left_direction = str(left.get("direction") or "")
        right_direction = str(right.get("direction") or "")
        if left_direction == "up" and right_direction == "down":
            anchor_kind = "high"
        elif left_direction == "down" and right_direction == "up":
            anchor_kind = "low"
        else:
            anchors.append(
                {
                    "turn_anchor_id": int(pair_id),
                    "left_l1_idx": int(left.get("idx", -1)),
                    "right_l1_idx": int(right.get("idx", -1)),
                    "status": "pending",
                    "reason": "adjacent_l1_directions_are_not_reversal_pair",
                }
            )
            continue
        anchor = choose_anchor(
            left_indices=[int(idx) for idx in left.get("source_l0_segment_indices") or []],
            right_indices=[int(idx) for idx in right.get("source_l0_segment_indices") or []],
            anchor_kind=anchor_kind,
        )
        if anchor is None:
            anchors.append(
                {
                    "turn_anchor_id": int(pair_id),
                    "left_l1_idx": int(left.get("idx", -1)),
                    "right_l1_idx": int(right.get("idx", -1)),
                    "status": "pending",
                    "reason": "no_l0_endpoint_points_in_anchor_window",
                }
            )
            continue
        write_left_end(left, anchor)
        write_right_begin(right, anchor)
        anchor_row = {
            "turn_anchor_id": int(pair_id),
            "left_l1_idx": int(left.get("idx", -1)),
            "right_l1_idx": int(right.get("idx", -1)),
            "status": "confirmed",
            "anchor_kind": str(anchor_kind),
            "anchor_l0_seg_idx": int(anchor["l0_seg_idx"]),
            "anchor_point_side": str(anchor["point_side"]),
            "anchor_x": float(anchor["x"]),
            "anchor_time": str(anchor["time"]),
            "anchor_price": float(anchor["price"]),
            "window_size": int(window_size),
            "rule": "adjacent_l1_share_local_high_low_turn_anchor_without_l0_coverage_mutation",
        }
        left["shared_turn_anchor_to_next"] = dict(anchor_row)
        right["shared_turn_anchor_from_previous"] = dict(anchor_row)
        anchors.append(anchor_row)

    return rows, anchors


def _validate_confirmed_l1_segments(
    confirmed_l1_segments: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_uncovered_l0_segment_indices: Sequence[int] = (),
) -> dict[str, Any]:
    covered_counter: dict[int, int] = {int(idx): 0 for idx in segment_by_idx}
    duplicate_segment_indices: list[int] = []
    unknown_segment_indices: list[int] = []
    direction_alternation_violations: list[list[int]] = []
    non_monotonic_pairs: list[list[int]] = []

    ordered = sorted(
        [dict(row) for row in confirmed_l1_segments],
        key=lambda row: (int(row.get("begin_l0_seg_idx", 0)), int(row.get("end_l0_seg_idx", 0)), int(row.get("idx", 0))),
    )
    for row in ordered:
        for idx in row.get("source_l0_segment_indices") or []:
            idx = int(idx)
            if idx not in covered_counter:
                unknown_segment_indices.append(idx)
                continue
            covered_counter[idx] += 1
            if covered_counter[idx] == 2:
                duplicate_segment_indices.append(idx)
    for left, right in zip(ordered, ordered[1:]):
        if int(left.get("end_l0_seg_idx", -1)) >= int(right.get("begin_l0_seg_idx", -1)):
            non_monotonic_pairs.append([int(left.get("idx", -1)), int(right.get("idx", -1))])
        if (
            int(left.get("end_l0_seg_idx", -1)) + 1 == int(right.get("begin_l0_seg_idx", -1))
            and str(left.get("direction") or "") == str(right.get("direction") or "")
        ):
            direction_alternation_violations.append([int(left.get("idx", -1)), int(right.get("idx", -1))])

    confirmed_covered_indices = [idx for idx, count in sorted(covered_counter.items()) if count > 0]
    missing_segment_indices = [idx for idx, count in sorted(covered_counter.items()) if count == 0]
    allowed_uncovered = {int(idx) for idx in allowed_uncovered_l0_segment_indices}
    unexpected_uncovered = [idx for idx in missing_segment_indices if idx not in allowed_uncovered]
    boundary_pending_uncovered = [idx for idx in missing_segment_indices if idx in allowed_uncovered]
    return {
        "confirmed_no_duplicate_l0_coverage": not duplicate_segment_indices,
        "confirmed_no_unknown_l0_segments": not unknown_segment_indices,
        "confirmed_l1_time_order_valid": not non_monotonic_pairs,
        "confirmed_contiguous_l1_directions_alternate": not direction_alternation_violations,
        "confirmed_full_l0_coverage": not missing_segment_indices,
        "confirmed_complete_or_boundary_pending_coverage": not unexpected_uncovered,
        "confirmed_covered_l0_segment_count": int(len(confirmed_covered_indices)),
        "confirmed_uncovered_l0_segment_indices": missing_segment_indices,
        "confirmed_boundary_pending_l0_segment_indices": boundary_pending_uncovered,
        "confirmed_unexpected_uncovered_l0_segment_indices": unexpected_uncovered,
        "confirmed_duplicate_l0_segment_indices": sorted(duplicate_segment_indices),
        "confirmed_unknown_l0_segment_indices": sorted(set(unknown_segment_indices)),
        "confirmed_contiguous_direction_alternation_violations": direction_alternation_violations,
        "confirmed_non_monotonic_pairs": non_monotonic_pairs,
        "confirmed_l1_count": int(len(ordered)),
        "is_valid_confirmed_l1_sequence": bool(
            not duplicate_segment_indices
            and not unknown_segment_indices
            and not non_monotonic_pairs
            and not unexpected_uncovered
        ),
    }


def _strict_audit_l1_unit(
    unit: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[dict[str, Any] | None, list[str]]:
    unit_type = str(unit.get("unit_type") or "")
    segment_indices = [int(idx) for idx in unit.get("segment_indices") or [] if int(idx) in segment_by_idx]
    strict_reasons: list[str] = []
    strict_candidate: dict[str, Any] | None = None
    if len(segment_indices) != int(unit.get("segment_count") or 0):
        strict_reasons.append("missing_l0_segment_in_source_payload")
    if unit_type != "walk":
        strict_reasons.append("final_unit_is_not_a_simple_walk")
    if not strict_reasons:
        strict_candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            segment_indices,
            segment_by_idx,
            0,
            len(segment_indices),
        )
        if strict_candidate is None:
            strict_reasons.append("not_a_legal_odd_simple_walk_with_internal_pivot")
    if strict_candidate is not None:
        favorable_move = _candidate_favorable_move(strict_candidate, segment_by_idx)
        if str(strict_candidate.get("direction") or "") != str(unit.get("direction") or ""):
            strict_reasons.append("candidate_direction_differs_from_final_unit")
        if favorable_move <= 1e-10:
            strict_reasons.append("labeled_direction_has_no_positive_favorable_move")
        if int(strict_candidate.get("endpoint_extreme_score") or 0) < 2:
            strict_reasons.append("boundary_l0_segments_are_not_both_structure_extremes")
        if int(strict_candidate.get("strict_endpoint_extreme_score") or 0) < 2:
            strict_reasons.append("boundary_l0_endpoints_are_not_both_strict_price_extremes")
    return strict_candidate, strict_reasons


def _mark_unresolved_input_boundary_units_pending(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep incomplete input edges out of L1 instead of inventing a walk.

    A finite L0 slice can begin or end in the middle of an unfinished
    same-level structure.  If the first or final uncovered unit cannot form a
    legal simple walk, it is not an internal classification failure and must
    not be mapped to L1.  Only the physical first/last input range is eligible;
    an interior residual remains a real unresolved error for later handling.
    """
    units = [dict(unit) for unit in final_units]
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    if not units or not segment_by_idx:
        return units, []
    first_input_idx = min(int(idx) for idx in segment_by_idx)
    last_input_idx = max(int(idx) for idx in segment_by_idx)
    events: list[dict[str, Any]] = []
    for position, unit in enumerate(units):
        if str(unit.get("unit_type") or "") == "walk":
            continue
        at_prefix = position == 0 and int(unit.get("start_seg_idx", -1)) == first_input_idx
        at_suffix = position == len(units) - 1 and int(unit.get("end_seg_idx", -1)) == last_input_idx
        if not at_prefix and not at_suffix:
            continue
        side = "both" if at_prefix and at_suffix else ("prefix" if at_prefix else "suffix")
        unit.update(
            {
                "unit_type": "boundary_pending",
                "boundary_pending_side": side,
                "boundary_pending_reason": "input_slice_ends_before_a_legal_same_level_simple_walk_can_be_confirmed",
            }
        )
        events.append(
            {
                "repair_type": "input_boundary_pending",
                "pending_side": side,
                "source_range": [int(unit["start_seg_idx"]), int(unit["end_seg_idx"])],
                "segment_count": int(unit.get("segment_count") or 0),
                "rule": "unresolved_prefix_or_suffix_is_not_promoted_to_l1",
            }
        )
    return units, events


def confirm_l1_segments_from_l0_same_level_walks(
    same_level_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Map accepted L0 same-level final units directly to L1 ranges.

    This is intentionally conservative: the user-accepted L0 dashed split is
    the source of truth, and this function must not perform endpoint
    normalization, residual absorption, shared-anchor alignment, or same-
    direction recomposition.
    """
    segment_by_idx = {
        int(segment["idx"]): dict(segment)
        for segment in same_level_payload.get("segments") or []
        if segment.get("idx") is not None
    }
    all_final_units = [
        dict(unit)
        for unit in same_level_payload.get("final_units") or []
        if unit.get("start_seg_idx") is not None and unit.get("end_seg_idx") is not None
    ]
    all_final_units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    # L1 is only the direct image of confirmed same-level walks.  A boundary
    # pending fragment is carried for the next input slice, never promoted to
    # a fabricated L1 segment merely to make counts look complete.
    final_units = [
        row for row in all_final_units if str(row.get("unit_type") or "") == "walk"
    ]
    unconfirmed_final_units = [
        row for row in all_final_units if str(row.get("unit_type") or "") != "walk"
    ]

    candidate_l1_segments: list[dict[str, Any]] = []
    confirmed_l1_segments: list[dict[str, Any]] = []
    strict_pending_l1_segments: list[dict[str, Any]] = []
    for unit in final_units:
        strict_candidate, strict_reasons = _strict_audit_l1_unit(unit, segment_by_idx=segment_by_idx)
        row = _build_accepted_l1_range_from_final_unit(
            l1_id=len(candidate_l1_segments),
            unit=unit,
            segment_by_idx=segment_by_idx,
            strict_candidate=strict_candidate,
            strict_audit_reasons=strict_reasons,
        )
        candidate_l1_segments.append(row)
        confirmed = dict(row)
        confirmed["idx"] = int(len(confirmed_l1_segments))
        confirmed["name"] = f"L1.{int(confirmed['idx'])}"
        confirmed_l1_segments.append(confirmed)
        if strict_reasons:
            strict_pending_l1_segments.append(dict(confirmed))

    boundary_pending_indices = [
        int(idx)
        for unit in unconfirmed_final_units
        if str(unit.get("unit_type") or "") == "boundary_pending"
        for idx in unit.get("segment_indices") or []
    ]
    validation = _validate_confirmed_l1_segments(
        confirmed_l1_segments,
        segment_by_idx=segment_by_idx,
        allowed_uncovered_l0_segment_indices=boundary_pending_indices,
    )
    return {
        "schema_version": "l0_same_level_accepted_l1_ranges_v1",
        "rules": {
            "source": "l0_same_level_walks.final_units[unit_type=walk]",
            "no_l0_boundary_mutation": True,
            "candidate": "each_confirmed_l0_same_level_walk_maps_to_one_candidate_l1_range",
            "confirmed": "user_accepted_l0_same_level_dashed_split_as_l1_range",
            "strict_audit": "legal_odd_walk_positive_move_and_endpoint_extremes_are_recorded_but_do_not_block_range_generation",
            "endpoint_policy": "use_raw_first_and_last_l0_segment_endpoints_from_each_final_unit",
            "residual_policy": "non_walk_units_are_not_mapped_to_l1_and_are_returned_as_unconfirmed_boundary_or_unresolved_units",
        },
        "source_final_unit_count": int(len(all_final_units)),
        "source_final_walk_count": int(len(final_units)),
        "candidate_l1_count": int(len(candidate_l1_segments)),
        "confirmed_l1_count": int(len(confirmed_l1_segments)),
        "unconfirmed_final_unit_count": int(len(unconfirmed_final_units)),
        "strict_pending_l1_count": int(len(strict_pending_l1_segments)),
        "confirmed_l1_segments": confirmed_l1_segments,
        "candidate_l1_segments": candidate_l1_segments,
        "accepted_l1_ranges": confirmed_l1_segments,
        "unconfirmed_final_units": unconfirmed_final_units,
        "strict_pending_l1_segments": strict_pending_l1_segments,
        "validation": validation,
    }

def _run_l0_same_level_final_assembly(
    initial_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """最终装配的唯一编排入口。

    前置阶段已经产生 A/GGDD/mixed/BSP 结构事实；本函数只按固定规则
    顺序处理最终窗口。后续迁移时，各 phase 会逐步改为同一
    ``PartitionRuleProfile`` 求解器实现，调用方无需再知道补丁细节。
    """
    units, isolated_boundary_units, boundary_isolation_repairs = (
        _isolate_physical_boundary_residual_units(
            initial_units,
            segment_by_idx=segment_by_idx,
        )
    )
    units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))
    repairs: list[dict[str, Any]] = list(boundary_isolation_repairs)
    units, short_gap_repairs = _absorb_short_uncovered_gap_residual_units(
        units,
        segment_by_idx=segment_by_idx,
    )
    repairs.extend(short_gap_repairs)
    units, same_direction_repairs = _merge_same_direction_walk_residual_units(units, segment_by_idx=segment_by_idx)
    repairs.extend(same_direction_repairs)
    units, one_segment_repairs = _rebalance_one_segment_residual_units_with_neighbors(units, segment_by_idx=segment_by_idx)
    repairs.extend(one_segment_repairs)
    units, terminal_repairs = _terminal_extreme_rebalance_final_units(units, segment_by_idx=segment_by_idx)
    repairs.extend(terminal_repairs)
    units, forward_repairs = _forward_recompose_endpoint_exception_units(units, segment_by_idx=segment_by_idx)
    repairs.extend(forward_repairs)
    # Only now handle a short gap pinned by a frozen child.  Earlier phases
    # own their accepted P21/GAP-style recuts; this final fallback must never
    # pre-empt them.
    units, frozen_parent_gap_repairs = _repartition_short_gap_with_adjacent_frozen_parent_units(
        units,
        segment_by_idx=segment_by_idx,
    )
    repairs.extend(frozen_parent_gap_repairs)
    units, internal_nonwalk_repairs = _repartition_internal_nonwalk_units(
        units,
        segment_by_idx=segment_by_idx,
    )
    repairs.extend(internal_nonwalk_repairs)
    units, boundary_pending_events = _mark_unresolved_input_boundary_units_pending(
        units,
        segment_by_idx=segment_by_idx,
    )
    repairs.extend(boundary_pending_events)
    # Reattach quarantined physical edges only after every interior repair has
    # completed.  Their original segment/provenance ranges are untouched.
    units.extend(isolated_boundary_units)
    units.sort(
        key=lambda row: (
            int(row.get("start_seg_idx", 0)),
            int(row.get("end_seg_idx", 0)),
            int(row.get("final_unit_id", 0)),
        )
    )
    return units, repairs


def _build_l0_same_level_final_units(stage5_payload: Mapping[str, Any]) -> dict[str, Any]:
    segment_by_idx = {
        int(segment["idx"]): dict(segment)
        for segment in stage5_payload.get("segments") or []
        if segment.get("idx") is not None
    }
    stage1_trends = [
        dict(row)
        for row in stage5_payload.get("stage1_trends") or []
        if row.get("stage1_trend_id") is not None
    ]
    stage1_trends.sort(key=lambda row: int(row.get("start_seg_idx", 0)))

    red_by_stage1_id = {
        int(row["source_stage1_trend_id"]): dict(row)
        for row in stage5_payload.get("red_parent_splits") or []
        if row.get("source_stage1_trend_id") is not None
    }
    mixed_rows = [dict(row) for row in (stage5_payload.get("mixed_recomposition") or {}).get("mixed_recompositions") or []]
    third_rows = [dict(row) for row in (stage5_payload.get("third_bsp_recomposition") or {}).get("third_bsp_recompositions") or []]

    replacement_by_stage1_id: dict[int, tuple[str, dict[str, Any]]] = {}
    for row in mixed_rows:
        ids = [int(stage1_id) for stage1_id in row.get("source_stage1_trend_ids") or []]
        for stage1_id in ids:
            replacement_by_stage1_id[stage1_id] = ("mixed_recomposition", row)
    for row in third_rows:
        ids = [int(stage1_id) for stage1_id in row.get("source_stage1_trend_ids") or []]
        for stage1_id in ids:
            replacement_by_stage1_id[stage1_id] = ("third_bsp_recomposition", row)

    emitted_replacements: set[tuple[str, int]] = set()
    final_units: list[dict[str, Any]] = []

    def append_unit(unit: dict[str, Any]) -> None:
        unit["final_unit_id"] = int(len(final_units))
        final_units.append(unit)

    for trend in stage1_trends:
        stage1_id = int(trend["stage1_trend_id"])
        if stage1_id in red_by_stage1_id:
            split = red_by_stage1_id[stage1_id]
            for block in split.get("split_blocks") or []:
                append_unit(
                    _block_to_final_unit(
                        unit_id=len(final_units),
                        label=str(block.get("label") or f"G{len(final_units)}"),
                        source_layer="ggdd_frozen_split",
                        source_stage1_trend_ids=[stage1_id],
                        block=block,
                        segment_by_idx=segment_by_idx,
                        frozen=True,
                    )
                )
            continue
        if stage1_id in replacement_by_stage1_id:
            layer, row = replacement_by_stage1_id[stage1_id]
            row_id_key = "mixed_recomposition_id" if layer == "mixed_recomposition" else "third_bsp_recomposition_id"
            replacement_key = (layer, int(row.get(row_id_key, -1)))
            if replacement_key in emitted_replacements:
                continue
            emitted_replacements.add(replacement_key)
            source_ids = [int(item) for item in row.get("source_stage1_trend_ids") or []]
            for block in row.get("split_blocks") or []:
                append_unit(
                    _block_to_final_unit(
                        unit_id=len(final_units),
                        label=str(block.get("label") or f"R{len(final_units)}"),
                        source_layer=layer,
                        source_stage1_trend_ids=source_ids,
                        block=block,
                        segment_by_idx=segment_by_idx,
                        frozen=False,
                    )
                )
            continue
        append_unit(
            _block_to_final_unit(
                unit_id=len(final_units),
                label=str(trend.get("label") or f"S{stage1_id}"),
                source_layer="stage1_original",
                source_stage1_trend_ids=[stage1_id],
                block=trend,
                segment_by_idx=segment_by_idx,
                frozen=False,
            )
        )

    covered_indices = {
        int(idx)
        for unit in final_units
        for idx in unit.get("segment_indices") or []
    }
    ordered_segment_indices = sorted(segment_by_idx)
    gap_start: int | None = None
    previous_idx: int | None = None

    def flush_gap(end_idx: int) -> None:
        nonlocal gap_start
        if gap_start is None:
            return
        gap_indices = [idx for idx in range(int(gap_start), int(end_idx) + 1) if idx in segment_by_idx]
        if not gap_indices:
            gap_start = None
            return
        start_segment = segment_by_idx[gap_indices[0]]
        end_segment = segment_by_idx[gap_indices[-1]]
        direction = "up" if float(end_segment.get("p2", 0.0)) >= float(start_segment.get("p1", 0.0)) else "down"
        final_units.append(
            {
                "final_unit_id": int(len(final_units)),
                "label": f"GAP{len(final_units)}",
                "source_layer": "uncovered_edge_or_gap_residual",
                "source_stage1_trend_ids": [],
                "frozen": False,
                "unit_type": "residual",
                "start_seg_idx": int(gap_indices[0]),
                "end_seg_idx": int(gap_indices[-1]),
                "segment_indices": gap_indices,
                "segment_count": int(len(gap_indices)),
                "direction": direction,
                "start_price": float(start_segment.get("p1", _seg_low(start_segment))),
                "end_price": float(end_segment.get("p2", _seg_high(end_segment))),
                "strict_endpoint_extreme_score": 0,
                "strict_endpoint_extreme_level": "gap_residual",
                "pivot_window_count": 0,
            }
        )
        gap_start = None

    for idx in ordered_segment_indices:
        if idx in covered_indices:
            if gap_start is not None and previous_idx is not None:
                flush_gap(previous_idx)
            previous_idx = idx
            continue
        if gap_start is None:
            gap_start = idx
        previous_idx = idx
    if gap_start is not None and previous_idx is not None:
        flush_gap(previous_idx)

    final_units, final_assembly_repairs = _run_l0_same_level_final_assembly(
        final_units,
        segment_by_idx=segment_by_idx,
    )
    final_units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row["final_unit_id"])))
    for unit_id, unit in enumerate(final_units):
        unit["final_unit_id"] = int(unit_id)
    # Do not annotate effective/visual endpoints here.  The same-level walk
    # and its L1 range must use the real first/last L0 segment boundaries.

    frozen_boundaries = [
        {
            "source_stage1_trend_id": int(row["source_stage1_trend_id"]),
            "source_stage1_label": str(row.get("source_stage1_label") or ""),
            "split_block_ranges": [[int(block["start_seg_idx"]), int(block["end_seg_idx"])] for block in row.get("split_blocks") or []],
        }
        for row in stage5_payload.get("red_parent_splits") or []
    ]
    return {
        "final_assembly_policy": {
            "schema_version": "l0_same_level_final_assembly_v3",
            "parent_boundaries": "hard_frozen",
            "source_child_boundaries": "traceable_recomposable_within_parent",
            "ordered_rules": [
                "isolate_physical_prefix_suffix_nonwalk_residual_before_generic_repair_and_reattach_by_provenance",
                "absorb_short_uncovered_gap_if_result_is_legal_simple_walk",
                "merge_adjacent_same_direction_residual_if_result_is_legal_simple_walk",
                "one_segment_residual_repartition_via_shared_solver",
                "terminal_long_walk_extreme_repartition_via_shared_solver",
                "forward_one_group_terminal_exception_via_shared_solver",
                "short_gap_repartition_within_one_adjacent_frozen_stage1_parent_via_shared_solver",
                "internal_nonwalk_unit_self_repartition_via_shared_solver",
                "mark_unresolved_input_prefix_suffix_boundary_pending_without_l1",
            ],
            "shared_solver_profiles": [
                "one_segment_residual_repartition",
                "terminal_real_extreme",
                "terminal_residual_legality",
                "forward_one_group_endpoint_exception",
            ],
        },
        "final_units": final_units,
        "final_walks": [dict(row) for row in final_units if row.get("unit_type") == "walk"],
        "final_residuals": [dict(row) for row in final_units if row.get("unit_type") == "residual"],
        "final_boundary_pending_units": [
            dict(row) for row in final_units if row.get("unit_type") == "boundary_pending"
        ],
        "frozen_boundaries": frozen_boundaries,
        "final_assembly_repairs": final_assembly_repairs,
    }


def _validate_l0_same_level_final_units(
    final_units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    segment_counter: dict[int, int] = {int(idx): 0 for idx in segment_by_idx}
    duplicate_segment_indices: list[int] = []
    unknown_segment_indices: list[int] = []
    even_unit_ids: list[int] = []
    short_residual_unit_ids: list[int] = []
    boundary_pending_unit_ids: list[int] = []
    same_direction_adjacent_pairs: list[list[int]] = []
    endpoint_weak_unit_ids: list[int] = []

    for unit in final_units:
        unit_id = int(unit.get("final_unit_id", -1))
        indices = [int(idx) for idx in unit.get("segment_indices") or []]
        if (
            str(unit.get("unit_type") or "") != "boundary_pending"
            and int(unit.get("segment_count") or 0) % 2 == 0
        ):
            even_unit_ids.append(unit_id)
        if str(unit.get("unit_type") or "") == "residual":
            short_residual_unit_ids.append(unit_id)
        if str(unit.get("unit_type") or "") == "boundary_pending":
            boundary_pending_unit_ids.append(unit_id)
        if str(unit.get("unit_type") or "") == "walk" and int(unit.get("strict_endpoint_extreme_score") or 0) == 0:
            endpoint_weak_unit_ids.append(unit_id)
        for idx in indices:
            if idx not in segment_counter:
                unknown_segment_indices.append(idx)
                continue
            segment_counter[idx] += 1
            if segment_counter[idx] == 2:
                duplicate_segment_indices.append(idx)

    ordered_units = sorted(final_units, key=lambda row: (int(row.get("start_seg_idx", 0)), int(row.get("end_seg_idx", 0))))
    for left, right in zip(ordered_units, ordered_units[1:]):
        if str(left.get("unit_type") or "") != "walk" or str(right.get("unit_type") or "") != "walk":
            continue
        if str(left.get("direction") or "") == str(right.get("direction") or ""):
            same_direction_adjacent_pairs.append([int(left.get("final_unit_id", -1)), int(right.get("final_unit_id", -1))])

    missing_segment_indices = [int(idx) for idx, count in sorted(segment_counter.items()) if count == 0]
    return {
        "all_known_segments_covered": not missing_segment_indices,
        "no_duplicate_segment_coverage": not duplicate_segment_indices,
        "missing_segment_indices": missing_segment_indices,
        "duplicate_segment_indices": sorted(duplicate_segment_indices),
        "unknown_segment_indices": sorted(set(unknown_segment_indices)),
        "even_unit_ids": even_unit_ids,
        "short_residual_unit_ids": short_residual_unit_ids,
        "boundary_pending_unit_ids": boundary_pending_unit_ids,
        "same_direction_adjacent_pairs": same_direction_adjacent_pairs,
        "endpoint_weak_unit_ids": endpoint_weak_unit_ids,
        "final_unit_count": int(len(final_units)),
        "final_walk_count": int(sum(str(unit.get("unit_type") or "") == "walk" for unit in final_units)),
        "final_residual_count": int(sum(str(unit.get("unit_type") or "") == "residual" for unit in final_units)),
        "final_boundary_pending_count": int(
            sum(str(unit.get("unit_type") or "") == "boundary_pending" for unit in final_units)
        ),
        "is_valid_complete_walk_cover": bool(
            not missing_segment_indices
            and not duplicate_segment_indices
            and not unknown_segment_indices
            and not short_residual_unit_ids
            and not boundary_pending_unit_ids
        ),
        "is_valid_full_cover": bool(not missing_segment_indices and not duplicate_segment_indices and not unknown_segment_indices),
    }



def _candidate_favorable_move(candidate: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> float:
    start_segment = segment_by_idx[int(candidate["start_seg_idx"])]
    end_segment = segment_by_idx[int(candidate["end_seg_idx"])]
    start_price = float(start_segment.get("p1", _seg_high(start_segment)))
    end_price = float(end_segment.get("p2", _seg_low(end_segment)))
    if str(candidate.get("direction") or "") == "up":
        return float(end_price - start_price)
    return float(start_price - end_price)


def _select_mixed_fragment_recomposition_solution(
    *,
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    first_block_max_length: int,
    child_block_lengths: Sequence[int],
) -> dict[str, Any] | None:
    domain_indices = [int(idx) for idx in domain_segment_indices if int(idx) in segment_by_idx]
    if len(domain_indices) < 9 or len(domain_indices) % 2 == 0:
        return None

    allowed_child_lengths = tuple(
        sorted({int(length) for length in child_block_lengths if int(length) >= 3 and int(length) % 2 == 1})
    )
    if not allowed_child_lengths:
        allowed_child_lengths = (3, 5, 7)
    max_first = int(first_block_max_length)
    first_lengths = tuple(
        length for length in range(3, max_first + 1, 2)
        if length <= len(domain_indices)
    )
    center = {"center_id": -1, "parent_trend_id": -1}
    first_direction = _segment_direction_label(segment_by_idx[domain_indices[0]])
    first_candidates = [
        _legal_simple_walk_candidate(center, domain_indices, segment_by_idx, 0, length)
        for length in first_lengths
    ]
    first_candidates = [
        candidate
        for candidate in first_candidates
        if candidate is not None
        if str(candidate.get("direction") or "") == first_direction
        if int(candidate.get("strict_endpoint_extreme_score") or 0) >= 2
    ]
    if not first_candidates:
        return None
    first_candidates.sort(
        key=lambda candidate: (
            int(candidate.get("segment_count") or 0),
            _candidate_favorable_move(candidate, segment_by_idx),
            int(candidate.get("pivot_window_count") or 0),
        ),
        reverse=True,
    )
    first = first_candidates[0]
    if int(first.get("segment_count") or 0) < 9:
        return None

    memo: dict[tuple[int, str], list[dict[str, Any]] | None] = {}

    def choose_tail(start_offset: int, previous_direction: str) -> list[dict[str, Any]] | None:
        key = (int(start_offset), str(previous_direction))
        if key in memo:
            return memo[key]
        if start_offset == len(domain_indices):
            memo[key] = []
            return []
        rows: list[dict[str, Any]] = []
        for length in allowed_child_lengths:
            candidate = _legal_simple_walk_candidate(center, domain_indices, segment_by_idx, start_offset, length)
            if candidate is None:
                continue
            if str(candidate.get("direction") or "") == str(previous_direction):
                continue
            if int(candidate.get("strict_endpoint_extreme_score") or 0) <= 0:
                continue
            rest = choose_tail(int(candidate["end_offset"]) + 1, str(candidate["direction"]))
            if rest is None:
                continue
            rows.append(candidate)
        if not rows:
            memo[key] = None
            return None
        rows.sort(
            key=lambda candidate: (
                int(candidate.get("strict_endpoint_extreme_score") or 0),
                _candidate_favorable_move(candidate, segment_by_idx),
                int(candidate.get("pivot_window_count") or 0),
                int(candidate.get("segment_count") or 0),
            ),
            reverse=True,
        )
        best = rows[0]
        rest = choose_tail(int(best["end_offset"]) + 1, str(best["direction"]))
        memo[key] = [best, *(rest or [])]
        return memo[key]

    tail = choose_tail(int(first["end_offset"]) + 1, str(first["direction"]))
    if tail is None:
        return None
    solution = _summarize_simple_walk_solution([first, *tail])
    solution["solution_id"] = 0
    solution["split_mode"] = "mixed_fragment_extreme_recomposition"
    for block_id, block in enumerate(solution["blocks"]):
        block["solution_block_id"] = int(block_id)
    return solution


def _select_min_block_alternating_recomposition_solution(
    *,
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int],
    max_block_count: int,
) -> dict[str, Any] | None:
    domain_indices = [int(idx) for idx in domain_segment_indices if int(idx) in segment_by_idx]
    if len(domain_indices) < 3:
        return None
    allowed_lengths = tuple(
        sorted({int(length) for length in allowed_block_lengths if int(length) >= 3 and int(length) % 2 == 1})
    )
    if not allowed_lengths:
        return None

    center = {"center_id": -1, "parent_trend_id": -1}
    first_direction = _segment_direction_label(segment_by_idx[domain_indices[0]])
    solutions: list[dict[str, Any]] = []

    def search(offset: int, blocks: list[dict[str, Any]]) -> None:
        if len(blocks) > int(max_block_count):
            return
        if offset == len(domain_indices):
            if not blocks:
                return
            summary = _summarize_simple_walk_solution(blocks)
            summary["solution_id"] = int(len(solutions))
            summary["split_mode"] = "min_block_alternating_third_bsp_recomposition"
            for block_id, block in enumerate(summary["blocks"]):
                block["solution_block_id"] = int(block_id)
            solutions.append(summary)
            return
        if len(blocks) == int(max_block_count):
            return
        previous_direction = str(blocks[-1]["direction"]) if blocks else ""
        for length in allowed_lengths:
            candidate = _legal_simple_walk_candidate(center, domain_indices, segment_by_idx, offset, length)
            if candidate is None:
                continue
            direction = str(candidate.get("direction") or "")
            if not blocks and direction != first_direction:
                continue
            if blocks and direction == previous_direction:
                continue
            search(int(candidate["end_offset"]) + 1, [*blocks, candidate])

    search(0, [])
    if not solutions:
        return None

    min_block_count = min(int(solution["block_count"]) for solution in solutions)
    candidates = [solution for solution in solutions if int(solution["block_count"]) == min_block_count]

    def solution_key(solution: Mapping[str, Any]) -> tuple[int, float, int, int]:
        favorable_move = sum(_candidate_favorable_move(block, segment_by_idx) for block in solution.get("blocks") or [])
        return (
            int(solution.get("strict_endpoint_extreme_score") or 0),
            float(favorable_move),
            int(solution.get("pivot_window_count") or 0),
            -int(solution.get("strict_endpoint_none_count") or 0),
        )

    return max(candidates, key=solution_key)


def classify_l0_post_upgrade_a_split_ggdd_overlaps(
    internal_center_payload: Mapping[str, Any],
    upgrade_a_split_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Find GG/DD overlap after replacing >=9-seg complex centers by their split blocks.

    This is an audit-only pass. It keeps frozen parent trends and existing
    internal centers as the source of truth, but changes the *analysis order*:
    an upgrade-A center that has already been split is replaced by its ordered
    simple-walk blocks before adjacent GG/DD overlap is checked.
    """
    centers = [dict(center) for center in internal_center_payload.get("centers") or []]
    center_by_id = {int(center["center_id"]): center for center in centers}
    parent_rows = [dict(row) for row in internal_center_payload.get("parent_trend_centers") or []]
    segment_by_idx = {
        int(segment["idx"]): dict(segment) for segment in internal_center_payload.get("segments") or []
    }
    if upgrade_a_split_payload is None:
        upgrade_a_split_payload = audit_l0_complex_center_simple_walk_splits(internal_center_payload)

    split_audit_by_center_id: dict[int, dict[str, Any]] = {}
    for audit in upgrade_a_split_payload.get("complex_center_audits") or []:
        if audit.get("center_id") is None:
            continue
        split_audit_by_center_id[int(audit["center_id"])] = dict(audit)

    def seg_indices_present(indices: Sequence[int]) -> list[int]:
        return [int(idx) for idx in indices if int(idx) in segment_by_idx]

    def dd_gg_from_indices(indices: Sequence[int], *, fallback_dd: float, fallback_gg: float) -> tuple[float, float]:
        rows = [segment_by_idx[int(idx)] for idx in indices if int(idx) in segment_by_idx]
        if not rows:
            return float(fallback_dd), float(fallback_gg)
        return float(min(_seg_low(row) for row in rows)), float(max(_seg_high(row) for row in rows))

    post_a_units: list[dict[str, Any]] = []
    units_by_parent: dict[int, list[dict[str, Any]]] = {}

    def append_original_center_unit(parent_id: int, center: Mapping[str, Any]) -> None:
        segment_indices = seg_indices_present(center.get("segment_indices") or [])
        fallback_dd = float(center.get("dd", center.get("range_low", center.get("zd", 0.0))))
        fallback_gg = float(center.get("gg", center.get("range_high", center.get("zg", fallback_dd))))
        dd, gg = dd_gg_from_indices(segment_indices, fallback_dd=fallback_dd, fallback_gg=fallback_gg)
        unit_id = len(post_a_units)
        unit = {
            "unit_id": int(unit_id),
            "unit_type": "original_center",
            "parent_trend_id": int(parent_id),
            "source_center_id": int(center["center_id"]),
            "source_block_id": None,
            "label": f"C{int(center['center_id'])}",
            "start_seg_idx": int(center.get("start_seg_idx", center.get("start_pos", segment_indices[0] if segment_indices else 0))),
            "end_seg_idx": int(center.get("end_seg_idx", center.get("end_pos", segment_indices[-1] if segment_indices else 0))),
            "segment_indices": segment_indices,
            "segment_count": int(len(segment_indices) or int(center.get("segment_count") or 0)),
            "dd": float(dd),
            "gg": float(gg),
            "zd": float(center.get("zd", dd)),
            "zg": float(center.get("zg", gg)),
            "dd_gg_source": "existing_center_segment_indices",
            "base_center_type": "upgrade_center_a" if int(center.get("segment_count") or 0) >= 9 else "l0_center",
        }
        post_a_units.append(unit)
        units_by_parent.setdefault(int(parent_id), []).append(unit)

    def append_split_block_units(parent_id: int, center: Mapping[str, Any], audit: Mapping[str, Any]) -> bool:
        if not audit.get("can_fully_split") or not audit.get("best_solutions"):
            return False
        solution = dict((audit.get("best_solutions") or [])[0])
        blocks = [dict(block) for block in solution.get("blocks") or []]
        if not blocks:
            return False
        for block in sorted(blocks, key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]))):
            segment_indices = seg_indices_present(block.get("segment_indices") or [])
            pivot_segment_indices: list[int] = []
            for pivot in block.get("pivot_windows") or []:
                pivot_segment_indices.extend(seg_indices_present(pivot.get("segment_indices") or []))
            pivot_segment_indices = list(dict.fromkeys(pivot_segment_indices))
            dd_source_indices = pivot_segment_indices or segment_indices
            fallback_dd = float(center.get("dd", center.get("range_low", center.get("zd", 0.0))))
            fallback_gg = float(center.get("gg", center.get("range_high", center.get("zg", fallback_dd))))
            dd, gg = dd_gg_from_indices(dd_source_indices, fallback_dd=fallback_dd, fallback_gg=fallback_gg)
            block_dd, block_gg = dd_gg_from_indices(segment_indices, fallback_dd=dd, fallback_gg=gg)
            pivot_windows = [dict(pivot) for pivot in block.get("pivot_windows") or []]
            first_pivot = pivot_windows[0] if pivot_windows else {}
            source_block_id = int(block.get("solution_block_id", block.get("candidate_id", 0)))
            unit_id = len(post_a_units)
            unit = {
                "unit_id": int(unit_id),
                "unit_type": "upgrade_a_split_block",
                "parent_trend_id": int(parent_id),
                "source_center_id": int(center["center_id"]),
                "source_block_id": int(source_block_id),
                "label": f"C{int(center['center_id'])}.{source_block_id}",
                "direction": str(block.get("direction", "")),
                "start_seg_idx": int(block["start_seg_idx"]),
                "end_seg_idx": int(block["end_seg_idx"]),
                "segment_indices": segment_indices,
                "pivot_segment_indices": dd_source_indices,
                "segment_count": int(len(segment_indices)),
                "dd": float(dd),
                "gg": float(gg),
                "block_dd": float(block_dd),
                "block_gg": float(block_gg),
                "zd": float(first_pivot.get("zd", dd)),
                "zg": float(first_pivot.get("zg", gg)),
                "pivot_windows": pivot_windows,
                "dd_gg_source": "upgrade_a_split_block_pivot_window_union",
                "base_center_type": "upgrade_a_split_block",
                "endpoint_extreme_score": int(block.get("endpoint_extreme_score") or 0),
                "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
                "strict_endpoint_extreme_level": str(block.get("strict_endpoint_extreme_level", "")),
            }
            post_a_units.append(unit)
            units_by_parent.setdefault(int(parent_id), []).append(unit)
        return True

    for parent in parent_rows:
        parent_id = int(parent["parent_trend_id"])
        local_centers = sorted(
            (center_by_id[int(center_id)] for center_id in parent.get("center_ids") or [] if int(center_id) in center_by_id),
            key=lambda center: (
                int(center.get("start_seg_idx", center.get("start_pos", 0))),
                int(center.get("end_seg_idx", center.get("end_pos", 0))),
                int(center["center_id"]),
            ),
        )
        for center in local_centers:
            audit = split_audit_by_center_id.get(int(center["center_id"]))
            if audit is not None and append_split_block_units(parent_id, center, audit):
                continue
            append_original_center_unit(parent_id, center)

    upgrade_b_pairs: list[dict[str, Any]] = []
    upgrade_b_groups: list[dict[str, Any]] = []
    parent_shape_summaries: list[dict[str, Any]] = []
    skipped_same_upgrade_a_split_pair_count = 0

    for parent in parent_rows:
        parent_id = int(parent["parent_trend_id"])
        local_units = sorted(
            units_by_parent.get(parent_id, []),
            key=lambda unit: (int(unit["start_seg_idx"]), int(unit["end_seg_idx"]), int(unit["unit_id"])),
        )
        active_group_unit_ids: list[int] = []
        local_pair_ids: list[int] = []

        def finalize_group() -> None:
            nonlocal active_group_unit_ids
            if len(active_group_unit_ids) < 2:
                active_group_unit_ids = []
                return
            unique_ids = list(dict.fromkeys(active_group_unit_ids))
            rows = [post_a_units[unit_id] for unit_id in unique_ids]
            group_id = len(upgrade_b_groups)
            group = {
                "upgrade_b_group_id": int(group_id),
                "parent_trend_id": int(parent_id),
                "unit_ids": unique_ids,
                "unit_labels": [str(row["label"]) for row in rows],
                "source_center_ids": list(dict.fromkeys(int(row["source_center_id"]) for row in rows)),
                "unit_count": int(len(unique_ids)),
                "start_seg_idx": int(rows[0]["start_seg_idx"]),
                "end_seg_idx": int(rows[-1]["end_seg_idx"]),
                "dd": float(min(float(row["dd"]) for row in rows)),
                "gg": float(max(float(row["gg"]) for row in rows)),
                "rule": "transitive_chain_of_post_upgrade_a_adjacent_units_with_gg_dd_overlap",
            }
            upgrade_b_groups.append(group)
            active_group_unit_ids = []

        for left, right in zip(local_units, local_units[1:]):
            same_completed_upgrade_a_split = (
                str(left.get("unit_type")) == "upgrade_a_split_block"
                and str(right.get("unit_type")) == "upgrade_a_split_block"
                and int(left["source_center_id"]) == int(right["source_center_id"])
            )
            if same_completed_upgrade_a_split:
                skipped_same_upgrade_a_split_pair_count += 1
                finalize_group()
                continue
            overlap_dd = max(float(left["dd"]), float(right["dd"]))
            overlap_gg = min(float(left["gg"]), float(right["gg"]))
            if overlap_dd <= overlap_gg:
                pair_id = len(upgrade_b_pairs)
                pair = {
                    "upgrade_b_pair_id": int(pair_id),
                    "parent_trend_id": int(parent_id),
                    "left_unit_id": int(left["unit_id"]),
                    "right_unit_id": int(right["unit_id"]),
                    "left_label": str(left["label"]),
                    "right_label": str(right["label"]),
                    "left_source_center_id": int(left["source_center_id"]),
                    "right_source_center_id": int(right["source_center_id"]),
                    "left_unit_type": str(left["unit_type"]),
                    "right_unit_type": str(right["unit_type"]),
                    "overlap_dd": float(overlap_dd),
                    "overlap_gg": float(overlap_gg),
                    "rule": "adjacent_post_upgrade_a_units_have_any_gg_dd_price_fluctuation_overlap",
                }
                upgrade_b_pairs.append(pair)
                local_pair_ids.append(pair_id)
                if not active_group_unit_ids:
                    active_group_unit_ids = [int(left["unit_id"]), int(right["unit_id"])]
                else:
                    active_group_unit_ids.append(int(right["unit_id"]))
            else:
                finalize_group()
        finalize_group()

        parent_shape_summaries.append(
            {
                "parent_trend_id": int(parent_id),
                "unit_ids": [int(unit["unit_id"]) for unit in local_units],
                "unit_labels": [str(unit["label"]) for unit in local_units],
                "upgrade_b_pair_ids": local_pair_ids,
            }
        )

    return {
        "schema_version": "l0_post_upgrade_a_split_ggdd_overlap_audit_v1",
        "rules": {
            "source": "frozen_parent_internal_centers_plus_completed_upgrade_a_simple_walk_split",
            "post_a_sequence": "replace_each_splittable_segment_count_gte_9_center_by_its_ordered_simple_walk_blocks",
            "gg_dd": "for_original_centers_use_existing_center_segment_indices;for_split_blocks_use_union_of_block_pivot_window_segments",
            "upgrade_center_b": "adjacent_post_upgrade_a_units_with_any_gg_dd_price_fluctuation_overlap",
            "skip_completed_upgrade_a_internal_pairs": "do_not_check_gg_dd_overlap_between_split_blocks_from_the_same_completed_segment_count_gte_9_center",
            "parent_boundary": "frozen_read_only",
            "no_rescan": "do_not_rescan_l0_segments_or_recreate_parent_trends",
        },
        "source_center_count": int(len(centers)),
        "post_a_unit_count": int(len(post_a_units)),
        "upgrade_a_split_unit_count": int(sum(unit["unit_type"] == "upgrade_a_split_block" for unit in post_a_units)),
        "original_center_unit_count": int(sum(unit["unit_type"] == "original_center" for unit in post_a_units)),
        "skipped_same_upgrade_a_split_pair_count": int(skipped_same_upgrade_a_split_pair_count),
        "upgrade_b_pair_count": int(len(upgrade_b_pairs)),
        "upgrade_b_group_count": int(len(upgrade_b_groups)),
        "post_a_units": post_a_units,
        "post_a_units_by_id": {str(unit["unit_id"]): unit for unit in post_a_units},
        "upgrade_b_pairs": upgrade_b_pairs,
        "upgrade_b_groups": upgrade_b_groups,
        "parent_shape_summaries": parent_shape_summaries,
        "parent_trend_centers": parent_rows,
        "preliminary_trends": [dict(row) for row in internal_center_payload.get("preliminary_trends") or []],
        "segments": [dict(segment) for segment in internal_center_payload.get("segments") or []],
    }


def _candidate_covers_center(
    candidate: Mapping[str, Any],
    center: Mapping[str, Any],
) -> bool:
    return int(candidate["start_seg_idx"]) <= int(center["start_seg_idx"]) and int(candidate["end_seg_idx"]) >= int(center["end_seg_idx"])


def _bounded_ggdd_solution_weak_segment_count(solution: Mapping[str, Any]) -> int:
    return int(
        sum(
            int(block.get("segment_count") or 0)
            for block in solution.get("blocks") or []
            if int(block.get("strict_endpoint_extreme_score") or 0) < 2
        )
    )


def _bounded_ggdd_solution_weak_block_count(solution: Mapping[str, Any]) -> int:
    return int(
        sum(
            int(block.get("strict_endpoint_extreme_score") or 0) < 2
            for block in solution.get("blocks") or []
        )
    )


def _rank_bounded_ggdd_solution(solution: Mapping[str, Any]) -> tuple[int, ...]:
    """Rank B 类 GG/DD splits by Chan-like endpoint quality, not raw coverage only."""
    weak_segment_count = _bounded_ggdd_solution_weak_segment_count(solution)
    weak_block_count = _bounded_ggdd_solution_weak_block_count(solution)
    uncovered_count = int(len(solution.get("uncovered_segment_indices") or []))
    segment_counts = [int(count) for count in solution.get("segment_counts") or []]
    balance_penalty = int(sum(abs(count - 7) for count in segment_counts))
    # Higher tuple is better.  For B-class GG/DD overlap, "not scattered" and
    # "boundary on real extremes" are more important than squeezing out one
    # extra endpoint point by cutting into many tiny 3-seg blocks.
    return (
        -weak_segment_count,
        -weak_block_count,
        int(solution.get("strict_endpoint_both_count") or 0),
        -balance_penalty,
        -int(solution.get("block_count") or 0),
        int(solution.get("strict_endpoint_extreme_score") or 0),
        -uncovered_count,
        int(solution.get("total_segment_count") or 0),
        int(solution.get("endpoint_extreme_score") or 0),
        int(solution.get("pivot_window_count") or 0),
    )


def _annotate_bounded_ggdd_solution(
    solution: Mapping[str, Any],
    *,
    domain_segment_indices: Sequence[int],
    coverage_type: str,
) -> dict[str, Any]:
    row = dict(solution)
    covered = {
        int(idx)
        for block in row.get("blocks") or []
        for idx in block.get("segment_indices") or []
    }
    row["coverage_type"] = str(coverage_type)
    row["uncovered_segment_indices"] = [
        int(idx) for idx in domain_segment_indices if int(idx) not in covered
    ]
    row["weak_endpoint_segment_count"] = _bounded_ggdd_solution_weak_segment_count(row)
    row["weak_endpoint_block_count"] = _bounded_ggdd_solution_weak_block_count(row)
    return row


def _select_best_bounded_ggdd_solution(
    *,
    full_domain_eval: Mapping[str, Any],
    center: Mapping[str, Any],
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int],
    max_solutions: int,
    candidate_filter: Callable[[Mapping[str, Any]], bool],
    max_short_residual_segments: int = 2,
    protected_centers: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any] | None:
    domain_indices = [int(idx) for idx in domain_segment_indices if int(idx) in segment_by_idx]
    if not domain_indices:
        return None
    choices: list[dict[str, Any]] = []
    for solution in full_domain_eval.get("best_solutions") or []:
        choices.append(
            _annotate_bounded_ggdd_solution(
                solution,
                domain_segment_indices=domain_indices,
                coverage_type="full_bounded_ggdd_simple_walks",
            )
        )

    # 允许最多 2 根短残段留给相邻已落地结构；这解决“端点不是极值时硬塞进
    # GG/DD 子走势”的问题，同时不跨父段改边界。
    n = len(domain_indices)
    residual_limit = max(0, int(max_short_residual_segments))
    protected_center_segment_indices: set[int] = set()
    for protected_center in protected_centers:
        explicit_indices = [
            int(idx)
            for idx in protected_center.get("segment_indices") or []
            if int(idx) in segment_by_idx
        ]
        if explicit_indices:
            protected_center_segment_indices.update(explicit_indices)
            continue
        if protected_center.get("start_seg_idx") is None or protected_center.get("end_seg_idx") is None:
            continue
        protected_center_segment_indices.update(
            int(idx)
            for idx in range(int(protected_center["start_seg_idx"]), int(protected_center["end_seg_idx"]) + 1)
            if int(idx) in segment_by_idx
        )
    def append_partial_choices(*, allow_center_edge_residual: bool, coverage_type: str) -> None:
        for start_offset in range(n):
            for end_offset in range(start_offset + 2, n):
                if start_offset == 0 and end_offset == n - 1:
                    continue
                uncovered_indices = [
                    *domain_indices[:start_offset],
                    *domain_indices[end_offset + 1 :],
                ]
                uncovered_count = len(uncovered_indices)
                if uncovered_count <= 0 or uncovered_count > residual_limit:
                    continue
                # B 类 GG/DD 允许 1-2 根边缘残段，但优先不把已识别中枢本体切残。
                # 如果完全没有安全方案，才允许作为兜底暴露出来，避免整段完全不拆。
                if (
                    not allow_center_edge_residual
                    and protected_center_segment_indices
                    and any(int(idx) in protected_center_segment_indices for idx in uncovered_indices)
                ):
                    continue
                segment_count = end_offset - start_offset + 1
                if segment_count < 3 or segment_count % 2 == 0:
                    continue
                subdomain = domain_indices[start_offset : end_offset + 1]
                sub_eval = _evaluate_l0_simple_walk_split_domain(
                    center=center,
                    domain_segment_indices=subdomain,
                    segment_by_idx=segment_by_idx,
                    allowed_block_lengths=allowed_block_lengths,
                    max_solutions=max_solutions,
                    mode="pending_ggdd_bounded_simple_walk_short_residual",
                    min_endpoint_extreme_score=0,
                    candidate_filter=candidate_filter,
                )
                for solution in sub_eval.get("best_solutions") or []:
                    choices.append(
                        _annotate_bounded_ggdd_solution(
                            solution,
                            domain_segment_indices=domain_indices,
                            coverage_type=coverage_type,
                        )
                    )

    append_partial_choices(
        allow_center_edge_residual=False,
        coverage_type="partial_bounded_ggdd_simple_walk_with_short_residual",
    )
    if not choices and protected_center_segment_indices:
        append_partial_choices(
            allow_center_edge_residual=True,
            coverage_type="partial_bounded_ggdd_simple_walk_with_center_edge_residual_fallback",
        )

    if not choices:
        return None
    choices.sort(key=_rank_bounded_ggdd_solution, reverse=True)
    best = dict(choices[0])
    best["bounded_ggdd_rank"] = list(_rank_bounded_ggdd_solution(best))
    return best


def _fixed_center_edge_phase(segment: Mapping[str, Any], *, zd: float, zg: float) -> str:
    below_zd = _seg_low(segment) < float(zd)
    above_zg = _seg_high(segment) > float(zg)
    if below_zd and above_zg:
        return "span_zd_zg"
    if below_zd:
        return "below_zd"
    if above_zg:
        return "above_zg"
    return "inside_zd_zg"


def _segment_direction_label(segment: Mapping[str, Any]) -> str:
    direction = str(segment.get("dir") or "").strip().lower()
    if direction in {"up", "down"}:
        return direction
    return "up" if float(segment.get("p2", 0.0)) >= float(segment.get("p1", 0.0)) else "down"


def split_l0_complex_internal_centers_by_fixed_edges(
    internal_center_payload: Mapping[str, Any],
    *,
    min_segment_count: int = 9,
) -> dict[str, Any]:
    """Split only complex internal centers into fixed-ZD/ZG edge phase runs.

    This is an additive diagnostic split: it does not recalculate centers, does
    not move parent or center boundaries, and does not promote the fine blocks
    into replacement trends.
    """
    centers = [dict(center) for center in internal_center_payload.get("centers") or []]
    segment_by_idx = {
        int(segment["idx"]): dict(segment) for segment in internal_center_payload.get("segments") or []
    }
    threshold = max(1, int(min_segment_count))
    complex_splits: list[dict[str, Any]] = []

    for center in centers:
        if int(center.get("segment_count") or 0) < threshold:
            continue
        source_segment_indices = [
            int(segment_idx)
            for segment_idx in center.get("segment_indices") or []
            if int(segment_idx) in segment_by_idx
        ]
        fine_blocks: list[dict[str, Any]] = []
        active_phase: str | None = None
        active_indices: list[int] = []

        def flush_block() -> None:
            nonlocal active_phase, active_indices
            if active_phase is None or not active_indices:
                return
            block_segments = [segment_by_idx[idx] for idx in active_indices]
            direction_sequence = [_segment_direction_label(segment) for segment in block_segments]
            fine_blocks.append(
                {
                    "block_id": int(len(fine_blocks)),
                    "center_id": int(center["center_id"]),
                    "parent_trend_id": int(center.get("parent_trend_id", -1)),
                    "phase": str(active_phase),
                    "start_seg_idx": int(active_indices[0]),
                    "end_seg_idx": int(active_indices[-1]),
                    "segment_indices": [int(idx) for idx in active_indices],
                    "segment_count": int(len(active_indices)),
                    "direction_sequence": direction_sequence,
                    "first_segment_direction": direction_sequence[0],
                    "last_segment_direction": direction_sequence[-1],
                    "range_low": float(min(_seg_low(segment) for segment in block_segments)),
                    "range_high": float(max(_seg_high(segment) for segment in block_segments)),
                    "touches_zd": bool(any(_seg_low(segment) <= float(center["zd"]) for segment in block_segments)),
                    "touches_zg": bool(any(_seg_high(segment) >= float(center["zg"]) for segment in block_segments)),
                    "rule": "maximal_consecutive_segments_with_same_relation_to_fixed_center_edges",
                }
            )
            active_phase = None
            active_indices = []

        for segment_idx in source_segment_indices:
            phase = _fixed_center_edge_phase(
                segment_by_idx[segment_idx],
                zd=float(center["zd"]),
                zg=float(center["zg"]),
            )
            if active_phase is None:
                active_phase = phase
                active_indices = [segment_idx]
                continue
            if phase != active_phase:
                flush_block()
                active_phase = phase
                active_indices = [segment_idx]
            else:
                active_indices.append(segment_idx)
        flush_block()

        complex_splits.append(
            {
                "center_id": int(center["center_id"]),
                "local_center_id": int(center.get("local_center_id", -1)),
                "parent_trend_id": int(center.get("parent_trend_id", -1)),
                "source_start_seg_idx": int(center["start_seg_idx"]),
                "source_end_seg_idx": int(center["end_seg_idx"]),
                "source_segment_count": int(center.get("segment_count") or len(source_segment_indices)),
                "source_segment_indices": source_segment_indices,
                "zd": float(center["zd"]),
                "zg": float(center["zg"]),
                "fine_block_count": int(len(fine_blocks)),
                "fine_blocks": fine_blocks,
                "all_source_segments_accounted": bool(
                    [
                        idx
                        for block in fine_blocks
                        for idx in block["segment_indices"]
                    ]
                    == source_segment_indices
                ),
                "parent_boundary_unchanged": True,
                "center_boundary_unchanged": True,
                "rule": "complex_center_segment_count_gte_threshold_split_by_fixed_zd_zg_edge_phase_runs",
            }
        )

    phase_counts = {
        phase: int(
            sum(
                block["phase"] == phase
                for split in complex_splits
                for block in split["fine_blocks"]
            )
        )
        for phase in ("below_zd", "inside_zd_zg", "above_zg", "span_zd_zg")
    }
    return {
        "schema_version": "l0_complex_internal_center_fixed_edge_splits_v1",
        "rules": {
            "source": "existing_l0_parent_internal_centers_payload_only",
            "parent_boundary": "frozen_read_only",
            "center_boundary": "frozen_read_only",
            "eligible_center": f"segment_count_gte_{threshold}",
            "phase": "compare_each_segment_low_high_to_fixed_center_zd_zg",
            "split": "maximal_consecutive_segments_with_same_phase",
            "not_used": "no_dp_no_extreme_candidate_no_main_flow_refinement",
        },
        "min_segment_count": int(threshold),
        "source_center_count": int(len(centers)),
        "complex_center_count": int(len(complex_splits)),
        "fine_block_count": int(sum(split["fine_block_count"] for split in complex_splits)),
        "multi_block_complex_center_count": int(sum(split["fine_block_count"] > 1 for split in complex_splits)),
        "phase_counts": phase_counts,
        "complex_center_splits": complex_splits,
        "parent_trend_centers": [dict(row) for row in internal_center_payload.get("parent_trend_centers") or []],
        "preliminary_trends": [dict(row) for row in internal_center_payload.get("preliminary_trends") or []],
        "segments": [dict(segment) for segment in internal_center_payload.get("segments") or []],
    }


def _simple_walk_endpoint_extreme_flags(
    block_segments: Sequence[Mapping[str, Any]],
    *,
    direction: str,
) -> tuple[bool, bool, int]:
    if not block_segments:
        return False, False, 0
    lows = [_seg_low(segment) for segment in block_segments]
    highs = [_seg_high(segment) for segment in block_segments]
    tolerance = 1e-10
    if direction == "up":
        start_ok = abs(_seg_low(block_segments[0]) - min(lows)) <= tolerance
        end_ok = abs(_seg_high(block_segments[-1]) - max(highs)) <= tolerance
    else:
        start_ok = abs(_seg_high(block_segments[0]) - max(highs)) <= tolerance
        end_ok = abs(_seg_low(block_segments[-1]) - min(lows)) <= tolerance
    return bool(start_ok), bool(end_ok), int(start_ok) + int(end_ok)


def _simple_walk_strict_endpoint_extreme_flags(
    block_segments: Sequence[Mapping[str, Any]],
    *,
    direction: str,
) -> tuple[bool, bool, int, str]:
    """Check whether actual boundary endpoints are the block high/low extremes."""
    if not block_segments:
        return False, False, 0, "none_strict"
    lows = [_seg_low(segment) for segment in block_segments]
    highs = [_seg_high(segment) for segment in block_segments]
    start_price = float(block_segments[0].get("p1", 0.0))
    end_price = float(block_segments[-1].get("p2", 0.0))
    tolerance = 1e-10
    if direction == "up":
        start_ok = abs(start_price - min(lows)) <= tolerance
        end_ok = abs(end_price - max(highs)) <= tolerance
    else:
        start_ok = abs(start_price - max(highs)) <= tolerance
        end_ok = abs(end_price - min(lows)) <= tolerance
    score = int(start_ok) + int(end_ok)
    if score == 2:
        level = "both_strict"
    elif score == 1:
        level = "one_strict"
    else:
        level = "none_strict"
    return bool(start_ok), bool(end_ok), int(score), level


def _legal_simple_walk_candidate(
    center: Mapping[str, Any],
    source_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    start_offset: int,
    segment_count: int,
) -> dict[str, Any] | None:
    end_offset = int(start_offset) + int(segment_count) - 1
    if int(segment_count) < 3 or int(segment_count) % 2 == 0:
        return None
    if int(start_offset) < 0 or end_offset >= len(source_segment_indices):
        return None
    block_indices = [int(idx) for idx in source_segment_indices[int(start_offset) : end_offset + 1]]
    block_segments = [segment_by_idx[idx] for idx in block_indices if idx in segment_by_idx]
    if len(block_segments) != len(block_indices):
        return None
    first_direction = _segment_direction_label(block_segments[0])
    last_direction = _segment_direction_label(block_segments[-1])
    if first_direction != last_direction:
        return None

    pivot_windows: list[dict[str, Any]] = []
    for local_pos in range(0, len(block_segments) - 2):
        bounds = _overlap_bounds(block_segments[local_pos : local_pos + 3])
        if bounds is None:
            continue
        zd, zg = bounds
        pivot_windows.append(
            {
                "local_start_offset": int(local_pos),
                "local_end_offset": int(local_pos + 2),
                "segment_indices": [int(segment["idx"]) for segment in block_segments[local_pos : local_pos + 3]],
                "zd": float(zd),
                "zg": float(zg),
            }
        )
    if not pivot_windows:
        return None

    start_extreme, end_extreme, endpoint_extreme_score = _simple_walk_endpoint_extreme_flags(
        block_segments,
        direction=first_direction,
    )
    (
        strict_start_extreme,
        strict_end_extreme,
        strict_endpoint_extreme_score,
        strict_endpoint_extreme_level,
    ) = _simple_walk_strict_endpoint_extreme_flags(
        block_segments,
        direction=first_direction,
    )
    block_low = min(_seg_low(segment) for segment in block_segments)
    block_high = max(_seg_high(segment) for segment in block_segments)
    first_segment_spans_full_range = bool(
        abs(_seg_low(block_segments[0]) - block_low) <= 1e-10
        and abs(_seg_high(block_segments[0]) - block_high) <= 1e-10
    )
    return {
        "candidate_id": -1,
        "center_id": int(center["center_id"]),
        "parent_trend_id": int(center.get("parent_trend_id", -1)),
        "start_offset": int(start_offset),
        "end_offset": int(end_offset),
        "start_seg_idx": int(block_indices[0]),
        "end_seg_idx": int(block_indices[-1]),
        "segment_indices": block_indices,
        "segment_count": int(segment_count),
        "direction": str(first_direction),
        "first_segment_direction": str(first_direction),
        "last_segment_direction": str(last_direction),
        "has_three_segment_pivot": True,
        "pivot_window_count": int(len(pivot_windows)),
        "pivot_windows": pivot_windows,
        "start_is_expected_extreme": bool(start_extreme),
        "end_is_expected_extreme": bool(end_extreme),
        "endpoint_extreme_score": int(endpoint_extreme_score),
        "strict_start_endpoint_is_extreme": bool(strict_start_extreme),
        "strict_end_endpoint_is_extreme": bool(strict_end_extreme),
        "start_is_expected_strict_extreme": bool(strict_start_extreme),
        "strict_endpoint_extreme_score": int(strict_endpoint_extreme_score),
        "strict_endpoint_extreme_level": str(strict_endpoint_extreme_level),
        "first_segment_spans_full_range": bool(first_segment_spans_full_range),
        "rule": "odd_length_first_last_same_direction_and_contains_at_least_one_three_segment_overlap_pivot",
    }


def _summarize_simple_walk_solution(blocks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    block_rows = [dict(block) for block in blocks]
    block_count = len(block_rows)
    endpoint_extreme_score = int(sum(int(block.get("endpoint_extreme_score") or 0) for block in block_rows))
    strict_endpoint_extreme_score = int(
        sum(int(block.get("strict_endpoint_extreme_score") or 0) for block in block_rows)
    )
    pivot_window_count = int(sum(int(block.get("pivot_window_count") or 0) for block in block_rows))
    total_segment_count = int(sum(int(block.get("segment_count") or 0) for block in block_rows))
    # Higher is better.  The negative block_count term intentionally prefers a
    # coarser same-level decomposition when all hard constraints are satisfied.
    score = (
        total_segment_count * 100
        - block_count * 20
        + endpoint_extreme_score * 5
        + pivot_window_count
    )
    return {
        "solution_id": -1,
        "score": int(score),
        "block_count": int(block_count),
        "total_segment_count": int(total_segment_count),
        "endpoint_extreme_score": int(endpoint_extreme_score),
        "strict_endpoint_extreme_score": int(strict_endpoint_extreme_score),
        "strict_endpoint_both_count": int(
            sum(str(block.get("strict_endpoint_extreme_level")) == "both_strict" for block in block_rows)
        ),
        "strict_endpoint_one_count": int(
            sum(str(block.get("strict_endpoint_extreme_level")) == "one_strict" for block in block_rows)
        ),
        "strict_endpoint_none_count": int(
            sum(str(block.get("strict_endpoint_extreme_level")) == "none_strict" for block in block_rows)
        ),
        "pivot_window_count": int(pivot_window_count),
        "directions": [str(block["direction"]) for block in block_rows],
        "segment_counts": [int(block["segment_count"]) for block in block_rows],
        "block_ranges": [[int(block["start_seg_idx"]), int(block["end_seg_idx"])] for block in block_rows],
        "blocks": block_rows,
        "rule": "full_cover_with_adjacent_simple_walk_directions_alternating",
    }


def _select_partial_extreme_swing_solution(
    candidates: Sequence[Mapping[str, Any]],
    *,
    domain_segment_indices: Sequence[int],
    preferred_direction: str,
) -> dict[str, Any] | None:
    """Pick the strongest extreme-to-extreme swing when full coverage is impossible.

    GG/DD overlap red rows often contain a short prefix/suffix inherited from
    adjacent Stage1 rows.  We do not move those parent boundaries here; instead
    we expose the largest valid extreme swing and leave the rest as residual.
    """
    domain_set = {int(idx) for idx in domain_segment_indices}
    rows = [
        dict(candidate)
        for candidate in candidates
        if int(candidate.get("endpoint_extreme_score") or 0) >= 2
        if all(int(idx) in domain_set for idx in candidate.get("segment_indices") or [])
    ]
    if not rows:
        return None
    preferred = str(preferred_direction or "").strip().lower()

    def candidate_key(candidate: Mapping[str, Any]) -> tuple[int, int, int, int, int]:
        return (
            int(candidate.get("segment_count") or 0),
            int(str(candidate.get("direction") or "") == preferred),
            int(candidate.get("strict_endpoint_extreme_score") or 0),
            int(candidate.get("pivot_window_count") or 0),
            -int(candidate.get("start_offset") or 0),
        )

    best = max(rows, key=candidate_key)
    solution = _summarize_simple_walk_solution([best])
    solution["solution_id"] = 0
    solution["split_mode"] = "partial_extreme_swing_with_residual"
    solution["coverage_type"] = "partial_extreme_swing_with_residual"
    solution["uncovered_segment_indices"] = [
        int(idx)
        for idx in domain_segment_indices
        if int(idx) not in {int(value) for value in best.get("segment_indices") or []}
    ]
    for block_id, block in enumerate(solution["blocks"]):
        block["solution_block_id"] = int(block_id)
    return solution


def _evaluate_l0_simple_walk_split_domain(
    *,
    center: Mapping[str, Any],
    domain_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    allowed_block_lengths: Sequence[int],
    max_solutions: int,
    mode: str,
    prefer_balanced_tail_blocks: bool = False,
    min_endpoint_extreme_score: int = 0,
    candidate_filter: Callable[[Mapping[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    domain_indices = [int(idx) for idx in domain_segment_indices if int(idx) in segment_by_idx]
    n = len(domain_indices)
    candidates: list[dict[str, Any]] = []
    candidates_by_start: dict[int, list[dict[str, Any]]] = {}
    for start_offset in range(n):
        for length in allowed_block_lengths:
            candidate = _legal_simple_walk_candidate(
                center,
                domain_indices,
                segment_by_idx,
                start_offset,
                int(length),
            )
            if candidate is None:
                continue
            if int(candidate.get("endpoint_extreme_score") or 0) < int(min_endpoint_extreme_score):
                continue
            if candidate_filter is not None and not candidate_filter(candidate):
                continue
            candidate["candidate_id"] = int(len(candidates))
            candidate["split_mode"] = str(mode)
            candidates.append(candidate)
            candidates_by_start.setdefault(int(start_offset), []).append(candidate)

    for rows in candidates_by_start.values():
        rows.sort(
            key=lambda item: (
                -int(item["segment_count"]),
                -int(item["endpoint_extreme_score"]),
                int(item["end_offset"]),
            )
        )

    count_cache: dict[tuple[int, str], int] = {}

    def count_solutions(start_offset: int, previous_direction: str) -> int:
        key = (int(start_offset), previous_direction)
        if key in count_cache:
            return count_cache[key]
        if start_offset == n:
            return 1
        total = 0
        for candidate in candidates_by_start.get(int(start_offset), []):
            direction = str(candidate["direction"])
            if previous_direction and direction == previous_direction:
                continue
            total += count_solutions(int(candidate["end_offset"]) + 1, direction)
        count_cache[key] = int(total)
        return int(total)

    full_solution_count = count_solutions(0, "")
    collected: list[dict[str, Any]] = []

    def collect_solutions(start_offset: int, previous_direction: str, path: list[dict[str, Any]]) -> None:
        if len(collected) >= max(1, int(max_solutions)) * 20:
            return
        if start_offset == n:
            collected.append(_summarize_simple_walk_solution(path))
            return
        for candidate in candidates_by_start.get(int(start_offset), []):
            direction = str(candidate["direction"])
            if previous_direction and direction == previous_direction:
                continue
            collect_solutions(int(candidate["end_offset"]) + 1, direction, [*path, candidate])

    if full_solution_count:
        collect_solutions(0, "", [])
        min_allowed_length = min(int(length) for length in allowed_block_lengths) if allowed_block_lengths else 3
        balance_target = 5 if 5 in {int(length) for length in allowed_block_lengths} else min_allowed_length

        def solution_sort_key(item: Mapping[str, Any]) -> tuple[Any, ...]:
            segment_counts = [int(count) for count in item.get("segment_counts") or []]
            if not prefer_balanced_tail_blocks:
                return (
                    -int(item["score"]),
                    int(item["block_count"]),
                    [-count for count in segment_counts],
                    item["block_ranges"],
                )
            final_tiny_stub = int(bool(segment_counts) and segment_counts[-1] == min_allowed_length)
            balance_penalty = int(sum(abs(count - balance_target) for count in segment_counts))
            return (
                -int(item["score"]),
                int(item["block_count"]),
                final_tiny_stub,
                balance_penalty,
                [-count for count in segment_counts],
                item["block_ranges"],
            )

        collected.sort(key=solution_sort_key)
        collected = collected[: max(1, int(max_solutions))]
        for solution_id, solution in enumerate(collected):
            solution["solution_id"] = int(solution_id)
            solution["split_mode"] = str(mode)
            for block_id, block in enumerate(solution["blocks"]):
                block["solution_block_id"] = int(block_id)

    uncovered_start_offsets = [
        int(offset)
        for offset in range(n)
        if offset not in candidates_by_start
    ]
    unresolved_reason = "none"
    if not full_solution_count:
        unresolved_reason = (
            "no_legal_simple_walk_candidates"
            if not candidates
            else "no_full_cover_with_alternating_directions"
        )
    return {
        "mode": str(mode),
        "prefer_balanced_tail_blocks": bool(prefer_balanced_tail_blocks),
        "min_endpoint_extreme_score": int(min_endpoint_extreme_score),
        "split_domain_start_seg_idx": int(domain_indices[0]) if domain_indices else None,
        "split_domain_end_seg_idx": int(domain_indices[-1]) if domain_indices else None,
        "split_domain_segment_indices": domain_indices,
        "split_domain_segment_count": int(n),
        "legal_simple_walk_candidate_count": int(len(candidates)),
        "legal_simple_walk_candidates": candidates,
        "full_solution_count": int(full_solution_count),
        "best_solution_count": int(len(collected)),
        "best_solutions": collected,
        "can_fully_split": bool(full_solution_count > 0),
        "unresolved_reason": unresolved_reason,
        "uncovered_start_offsets": uncovered_start_offsets,
    }


def audit_l0_complex_center_simple_walk_splits(
    internal_center_payload: Mapping[str, Any],
    *,
    min_segment_count: int = 9,
    allowed_block_lengths: Sequence[int] = (3, 5, 7),
    max_solutions_per_center: int = 5,
) -> dict[str, Any]:
    """Audit whether complex centers can be fully split into alternating simple walks.

    The function is read-only: it uses the existing parent/internal-center
    payload, does not recalculate centers, and does not apply the split back to
    the parent trend result.
    """
    centers = [dict(center) for center in internal_center_payload.get("centers") or []]
    segment_by_idx = {
        int(segment["idx"]): dict(segment) for segment in internal_center_payload.get("segments") or []
    }
    threshold = max(3, int(min_segment_count))
    lengths = sorted({int(length) for length in allowed_block_lengths if int(length) >= 3 and int(length) % 2 == 1})
    if not lengths:
        lengths = [3, 5, 7]
    max_solutions = max(1, int(max_solutions_per_center))
    complex_audits: list[dict[str, Any]] = []
    parent_rows = [dict(row) for row in internal_center_payload.get("parent_trend_centers") or []]
    parent_by_id = {int(row["parent_trend_id"]): row for row in parent_rows if row.get("parent_trend_id") is not None}
    centers_by_parent: dict[int, list[dict[str, Any]]] = {}
    for row in centers:
        centers_by_parent.setdefault(int(row.get("parent_trend_id", -1)), []).append(row)
    for rows in centers_by_parent.values():
        rows.sort(
            key=lambda item: (
                int(item.get("start_seg_idx", item.get("start_pos", 0))),
                int(item.get("end_seg_idx", item.get("end_pos", 0))),
                int(item.get("center_id", -1)),
            )
        )
    center_order_by_id = {
        int(center["center_id"]): position
        for rows in centers_by_parent.values()
        for position, center in enumerate(rows)
        if center.get("center_id") is not None
    }

    for center in centers:
        if int(center.get("segment_count") or 0) < threshold:
            continue
        source_segment_indices = [
            int(segment_idx)
            for segment_idx in center.get("segment_indices") or []
            if int(segment_idx) in segment_by_idx
        ]
        parent_id = int(center.get("parent_trend_id", -1))
        sibling_centers = centers_by_parent.get(parent_id, [])
        center_position = center_order_by_id.get(int(center["center_id"]), -1)
        parent = parent_by_id.get(parent_id, {})
        parent_start_seg_idx = int(parent.get("start_seg_idx", source_segment_indices[0] if source_segment_indices else center["start_seg_idx"]))
        parent_end_seg_idx = int(parent.get("end_seg_idx", source_segment_indices[-1] if source_segment_indices else center["end_seg_idx"]))

        previous_end_seg_idx = parent_start_seg_idx - 1
        next_start_seg_idx = parent_end_seg_idx + 1
        if 0 <= center_position < len(sibling_centers):
            if center_position > 0:
                previous_end_seg_idx = int(sibling_centers[center_position - 1].get("end_seg_idx", previous_end_seg_idx))
            if center_position + 1 < len(sibling_centers):
                next_start_seg_idx = int(sibling_centers[center_position + 1].get("start_seg_idx", next_start_seg_idx))

        prefix_gap = list(range(previous_end_seg_idx + 1, int(center["start_seg_idx"])))
        suffix_gap = list(range(int(center["end_seg_idx"]) + 1, next_start_seg_idx))
        short_gap_prefix_candidate_segment_indices = (
            [int(idx) for idx in prefix_gap]
            if 1 <= len(prefix_gap) <= 2 and all(int(idx) in segment_by_idx for idx in prefix_gap)
            else []
        )
        short_gap_suffix_candidate_segment_indices = (
            [int(idx) for idx in suffix_gap]
            if 1 <= len(suffix_gap) <= 2 and all(int(idx) in segment_by_idx for idx in suffix_gap)
            else []
        )

        # 先只按复杂中枢本体拆。短残段吸收只能作为兜底，不能为了覆盖残段牺牲
        # 复杂中枢本身的极值起点/终点结构。
        source_eval = _evaluate_l0_simple_walk_split_domain(
            center=center,
            domain_segment_indices=source_segment_indices,
            segment_by_idx=segment_by_idx,
            allowed_block_lengths=lengths,
            max_solutions=max_solutions,
            mode="center_only",
        )
        short_gap_eval: dict[str, Any] | None = None
        selected_eval = source_eval
        absorbed_prefix_segment_indices: list[int] = []
        absorbed_suffix_segment_indices: list[int] = []

        if not source_eval.get("can_fully_split") and (
            short_gap_prefix_candidate_segment_indices or short_gap_suffix_candidate_segment_indices
        ):
            short_gap_domain = [
                *short_gap_prefix_candidate_segment_indices,
                *source_segment_indices,
                *short_gap_suffix_candidate_segment_indices,
            ]
            short_gap_eval = _evaluate_l0_simple_walk_split_domain(
                center=center,
                domain_segment_indices=short_gap_domain,
                segment_by_idx=segment_by_idx,
                allowed_block_lengths=lengths,
                max_solutions=max_solutions,
                mode="short_gap_absorbed",
            )
            selected_eval = short_gap_eval
            absorbed_prefix_segment_indices = short_gap_prefix_candidate_segment_indices
            absorbed_suffix_segment_indices = short_gap_suffix_candidate_segment_indices
        elif short_gap_suffix_candidate_segment_indices:
            # When the complex center body can already be split, still allow a
            # 1-2 segment suffix to be absorbed if the enlarged domain remains
            # fully decomposable.  This removes dangling leave/continuation
            # fragments such as C26.R1 without changing the frozen parent
            # boundary or allowing >=9 segment child walks.
            short_gap_domain = [
                *source_segment_indices,
                *short_gap_suffix_candidate_segment_indices,
            ]
            short_gap_eval = _evaluate_l0_simple_walk_split_domain(
                center=center,
                domain_segment_indices=short_gap_domain,
                segment_by_idx=segment_by_idx,
                allowed_block_lengths=lengths,
                max_solutions=max_solutions,
                mode="short_suffix_absorbed",
            )
            if short_gap_eval.get("can_fully_split"):
                selected_eval = short_gap_eval
                absorbed_suffix_segment_indices = short_gap_suffix_candidate_segment_indices

        split_domain_segment_indices = [int(idx) for idx in selected_eval["split_domain_segment_indices"]]
        base_split_domain_segment_indices = list(split_domain_segment_indices)
        base_mode = str(selected_eval["mode"])
        candidates = selected_eval["legal_simple_walk_candidates"]
        full_solution_count = int(selected_eval["full_solution_count"])
        collected = selected_eval["best_solutions"]
        unresolved_reason = str(selected_eval["unresolved_reason"])
        uncovered_start_offsets = selected_eval["uncovered_start_offsets"]
        complex_audits.append(
            {
                "center_id": int(center["center_id"]),
                "local_center_id": int(center.get("local_center_id", -1)),
                "parent_trend_id": int(center.get("parent_trend_id", -1)),
                "source_start_seg_idx": int(center["start_seg_idx"]),
                "source_end_seg_idx": int(center["end_seg_idx"]),
                "source_segment_indices": source_segment_indices,
                "source_segment_count": int(len(source_segment_indices)),
                "split_domain_start_seg_idx": int(split_domain_segment_indices[0]) if split_domain_segment_indices else int(center["start_seg_idx"]),
                "split_domain_end_seg_idx": int(split_domain_segment_indices[-1]) if split_domain_segment_indices else int(center["end_seg_idx"]),
                "split_domain_segment_indices": split_domain_segment_indices,
                "split_domain_segment_count": int(len(split_domain_segment_indices)),
                "base_split_mode": base_mode,
                "base_split_domain_segment_indices": base_split_domain_segment_indices,
                "source_domain_can_fully_split": bool(source_eval.get("can_fully_split")),
                "source_split_domain_segment_indices": [int(idx) for idx in source_eval["split_domain_segment_indices"]],
                "short_gap_absorption_candidate_prefix_segment_indices": short_gap_prefix_candidate_segment_indices,
                "short_gap_absorption_candidate_suffix_segment_indices": short_gap_suffix_candidate_segment_indices,
                "short_gap_absorption_attempted": bool(short_gap_eval is not None),
                "absorbed_prefix_segment_indices": absorbed_prefix_segment_indices,
                "absorbed_suffix_segment_indices": absorbed_suffix_segment_indices,
                "absorbed_short_gap_segment_count": int(
                    len(absorbed_prefix_segment_indices) + len(absorbed_suffix_segment_indices)
                ),
                "short_gap_absorption_applied": bool(absorbed_prefix_segment_indices or absorbed_suffix_segment_indices),
                "zd": float(center["zd"]),
                "zg": float(center["zg"]),
                "allowed_block_lengths": [int(length) for length in lengths],
                "legal_simple_walk_candidate_count": int(len(candidates)),
                "legal_simple_walk_candidates": candidates,
                "full_solution_count": int(full_solution_count),
                "best_solution_count": int(len(collected)),
                "best_solutions": collected,
                "best_solution_strict_endpoint_extreme_score": int(
                    collected[0].get("strict_endpoint_extreme_score") if collected else 0
                ),
                "best_solution_strict_endpoint_both_count": int(
                    collected[0].get("strict_endpoint_both_count") if collected else 0
                ),
                "best_solution_strict_endpoint_one_count": int(
                    collected[0].get("strict_endpoint_one_count") if collected else 0
                ),
                "best_solution_strict_endpoint_none_count": int(
                    collected[0].get("strict_endpoint_none_count") if collected else 0
                ),
                "can_fully_split": bool(full_solution_count > 0),
                "unresolved_reason": unresolved_reason,
                "uncovered_start_offsets": uncovered_start_offsets,
                "parent_boundary_unchanged": True,
                "center_boundary_unchanged": True,
                "rule": "audit_only_full_cover_by_odd_simple_walks_with_alternating_directions",
            }
        )

    return {
        "schema_version": "l0_complex_center_simple_walk_split_audit_v1",
        "rules": {
            "source": "existing_l0_parent_internal_centers_payload_only",
            "parent_boundary": "frozen_read_only",
            "center_boundary": "frozen_read_only",
            "eligible_center": f"segment_count_gte_{threshold}",
            "simple_walk": "odd_segment_count_first_and_last_segment_same_direction_contains_three_segment_overlap_pivot",
            "split": "prefer_full_cover_of_complex_center_source_segments_then_absorb_valid_short_suffix_residual",
            "short_residual_absorption": "prefix_only_as_fallback_suffix_can_be_absorbed_if_enlarged_domain_fully_splits",
            "adjacent": "neighbor_simple_walk_directions_must_alternate",
            "scoring": "prefer_fewer_blocks_then_endpoint_extremes_after_hard_constraints",
            "not_used": "no_dp_applied_to_parent_no_main_flow_refinement_no_boundary_change",
        },
        "min_segment_count": int(threshold),
        "allowed_block_lengths": [int(length) for length in lengths],
        "source_center_count": int(len(centers)),
        "complex_center_count": int(len(complex_audits)),
        "fully_splittable_complex_center_count": int(sum(row["can_fully_split"] for row in complex_audits)),
        "unresolved_complex_center_count": int(sum(not row["can_fully_split"] for row in complex_audits)),
        "short_gap_absorbed_complex_center_count": int(sum(row["short_gap_absorption_applied"] for row in complex_audits)),
        "absorbed_short_gap_segment_count": int(sum(row["absorbed_short_gap_segment_count"] for row in complex_audits)),
        "best_solution_block_count": int(
            sum((row["best_solutions"][0]["block_count"] if row.get("best_solutions") else 0) for row in complex_audits)
        ),
        "best_solution_strict_endpoint_extreme_score": int(
            sum(row["best_solution_strict_endpoint_extreme_score"] for row in complex_audits)
        ),
        "best_solution_strict_endpoint_both_count": int(
            sum(row["best_solution_strict_endpoint_both_count"] for row in complex_audits)
        ),
        "best_solution_strict_endpoint_one_count": int(
            sum(row["best_solution_strict_endpoint_one_count"] for row in complex_audits)
        ),
        "best_solution_strict_endpoint_none_count": int(
            sum(row["best_solution_strict_endpoint_none_count"] for row in complex_audits)
        ),
        "legal_simple_walk_candidate_count": int(sum(row["legal_simple_walk_candidate_count"] for row in complex_audits)),
        "complex_center_audits": complex_audits,
        "parent_trend_centers": [dict(row) for row in internal_center_payload.get("parent_trend_centers") or []],
        "preliminary_trends": [dict(row) for row in internal_center_payload.get("preliminary_trends") or []],
        "segments": [dict(segment) for segment in internal_center_payload.get("segments") or []],
    }

def detect_l0_centers(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "",
    core_segment_count: int = 4,
) -> dict[str, Any]:
    ordered = _ordered_segments(source_segments)
    annotations = [_make_center_detector_annotation(segment) for segment in ordered]
    idx_to_pos = {int(row["idx"]): pos for pos, row in enumerate(ordered)}
    centers: list[dict[str, Any]] = []

    cursor = 0
    minimum_core_count = max(3, int(core_segment_count))
    while cursor <= len(ordered) - minimum_core_count:
        candidate = _find_detector_center_candidate(
            ordered,
            cursor,
            core_segment_count=minimum_core_count,
        )
        if candidate is None:
            break

        previous_center = centers[-1] if centers else None
        candidate_range_low, candidate_range_high = _candidate_price_range(ordered, candidate)
        candidate["range_low"] = candidate_range_low
        candidate["range_high"] = candidate_range_high
        center = _detected_center_from_candidate(
            center_id=len(centers),
            candidate=candidate,
            previous_center=previous_center,
        )
        centers.append(center)
        for segment_idx in center["core_segment_indices"]:
            _mark_center_detector_segment(
                annotations,
                idx_to_pos,
                segment_idx=segment_idx,
                center_id=int(center["center_id"]),
                role="core",
                reason="initial_three_segment_center_core",
            )

        scan_pos = int(candidate["end_pos"]) + 1
        while scan_pos < len(ordered):
            next_candidate = _center_candidate_at(
                ordered,
                scan_pos,
                core_segment_count=minimum_core_count,
            )
            if next_candidate is not None:
                relation = _classify_center_relation(center, next_candidate)
                candidate_range_low, candidate_range_high = _candidate_price_range(ordered, next_candidate)
                has_price_range_overlap = _price_ranges_overlap(
                    left_low=float(center["range_low"]),
                    left_high=float(center["range_high"]),
                    right_low=candidate_range_low,
                    right_high=candidate_range_high,
                )
                if relation in {RELATION_UP_NON_OVERLAP, RELATION_DOWN_NON_OVERLAP} and not has_price_range_overlap:
                    next_candidate["range_low"] = candidate_range_low
                    next_candidate["range_high"] = candidate_range_high
                    center["end_seg_idx"] = int(ordered[scan_pos - 1]["idx"]) if scan_pos > int(candidate["end_pos"]) + 1 else int(center["core_end_seg_idx"])
                    _finalize_detected_center_type(center)
                    cursor = int(next_candidate["start_pos"])
                    break
                _record_extension_candidate(center, next_candidate)

            segment = ordered[scan_pos]
            role, reason = _center_detector_role(segment, center=center)
            segment_idx = int(segment["idx"])
            _mark_center_detector_segment(
                annotations,
                idx_to_pos,
                segment_idx=segment_idx,
                center_id=int(center["center_id"]),
                role=role,
                reason=reason,
            )
            center["segment_indices"].append(segment_idx)
            if role == "inside":
                center["inside_segment_indices"].append(segment_idx)
                center["range_low"] = min(float(center["range_low"]), _seg_low(segment))
                center["range_high"] = max(float(center["range_high"]), _seg_high(segment))
            elif role == "expand":
                center["expand_segment_indices"].append(segment_idx)
                center["range_low"] = min(float(center["range_low"]), _seg_low(segment))
                center["range_high"] = max(float(center["range_high"]), _seg_high(segment))
            elif role == "leave":
                center["leave_segment_indices"].append(segment_idx)
            center["end_seg_idx"] = segment_idx
            center["segment_count"] = int(len(center["segment_indices"]))
            scan_pos += 1
        else:
            _finalize_detected_center_type(center)
            break

    return {
        "schema_version": "l0_centers_v1",
        "symbol": str(symbol),
        "base_level": str(base_level).upper(),
        "rules": {
            "center_core_rule": "first_n_consecutive_l0_segments_with_common_overlap",
            "core_segment_count": int(minimum_core_count),
            "zd_zg_rule": "zd_max_low_zg_min_high_fixed_after_core",
            "new_center_rule": "next_n_segment_center_must_be_non_overlap_with_current_center",
            "segment_roles": ["core", "inside", "expand", "leave", "none"],
        },
        "segment_count": int(len(ordered)),
        "center_count": int(len(centers)),
        "centers": centers,
        "segments": annotations,
    }


def _direction_from_center_relation(relation: str) -> str | None:
    if relation == RELATION_UP_NON_OVERLAP:
        return "up"
    if relation == RELATION_DOWN_NON_OVERLAP:
        return "down"
    return None


def _make_center_link(
    *,
    link_id: int,
    previous_center: Mapping[str, Any],
    current_center: Mapping[str, Any],
    ordered: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    relation = str(current_center.get("relation_to_previous") or "")
    direction = _direction_from_center_relation(relation)
    if direction is None:
        relation = _classify_center_relation(previous_center, current_center)
        direction = _direction_from_center_relation(relation)
    if direction is None:
        return None

    previous_end = int(previous_center["end_seg_idx"])
    current_start = int(current_center["start_seg_idx"])
    segment_indices = [
        int(row["idx"])
        for row in ordered
        if previous_end <= int(row["idx"]) <= current_start
    ]
    if not segment_indices:
        segment_indices = [previous_end, current_start]

    return {
        "link_id": int(link_id),
        "from_center_id": int(previous_center["center_id"]),
        "to_center_id": int(current_center["center_id"]),
        "direction": direction,
        "relation": relation,
        "start_seg_idx": int(segment_indices[0]),
        "end_seg_idx": int(segment_indices[-1]),
        "segment_indices": segment_indices,
        "rule": "adjacent_detected_centers_non_overlap_relation",
    }


def _build_center_links(
    *,
    centers: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    for position in range(1, len(centers)):
        link = _make_center_link(
            link_id=len(links),
            previous_center=centers[position - 1],
            current_center=centers[position],
            ordered=ordered,
        )
        if link is not None:
            links.append(link)
    return links


def _trend_type_for_direction(
    *,
    direction: str,
    center_count: int,
    min_trend_center_count: int,
) -> tuple[str, bool]:
    is_confirmed = int(center_count) >= int(min_trend_center_count)
    if is_confirmed:
        return f"{direction}trend", True
    if direction in {"up", "down"}:
        return f"pending_{direction}", False
    return "pending", False


def _make_center_trend(
    *,
    trend_id: int,
    center_ids: Sequence[int],
    links: Sequence[Mapping[str, Any]],
    centers_by_id: Mapping[int, Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
    trend_type: str,
    direction: str,
    is_confirmed: bool,
    role: str,
    absorb_exit: bool = True,
) -> dict[str, Any]:
    center_id_rows = [int(value) for value in center_ids]
    link_rows = [dict(link) for link in links]
    first_center = centers_by_id[center_id_rows[0]]
    last_center = centers_by_id[center_id_rows[-1]]
    segment_indices: list[int] = []
    for center_id in center_id_rows:
        segment_indices.extend(int(value) for value in centers_by_id[center_id].get("segment_indices") or [])
    for link in link_rows:
        segment_indices.extend(int(value) for value in link.get("segment_indices") or [])
    segment_indices = sorted(set(segment_indices))
    if not segment_indices:
        segment_indices = [int(first_center["start_seg_idx"]), int(last_center["end_seg_idx"])]
    boundary = _center_trend_boundary(
        center_ids=center_id_rows,
        links=link_rows,
        centers_by_id=centers_by_id,
        ordered=ordered,
        direction=direction,
        absorb_exit=absorb_exit,
    )
    segment_indices = _dedupe_sorted([*segment_indices, *boundary["entry_segment_indices"]])
    effective_start = int(boundary["effective_start_seg_idx"])
    effective_end = int(boundary["effective_end_seg_idx"])
    if bool(absorb_exit):
        segment_indices = [idx for idx in segment_indices if effective_start <= idx <= effective_end]
    else:
        segment_indices = _dedupe_sorted(
            [
                *boundary["entry_segment_indices"],
                *boundary["center_core_segment_indices"],
                *boundary["connector_segment_indices"],
            ]
        )
    walk_type = _walk_type_for_trend_type(trend_type)
    walk_status = _walk_status_for_trend_type(trend_type, bool(is_confirmed))
    tail_status = _tail_status_for_trend_boundary(boundary)

    return {
        "trend_id": int(trend_id),
        "walk_id": int(trend_id),
        "trend_type": str(trend_type),
        "walk_type": walk_type,
        "status": walk_status,
        "tail_status": tail_status,
        "sideways_type": _sideways_type_for_trend(
            trend_type=trend_type,
            role=role,
            center_count=len(center_id_rows),
            relation_count=len(link_rows),
        ),
        "direction": str(direction),
        "is_confirmed": bool(is_confirmed),
        "role": str(role),
        "center_ids": center_id_rows,
        "link_ids": [int(link["link_id"]) for link in link_rows],
        "start_center_id": int(center_id_rows[0]),
        "end_center_id": int(center_id_rows[-1]),
        "start_seg_idx": effective_start,
        "end_seg_idx": effective_end,
        "confirmed_end_seg_idx": int(boundary["confirmed_end_seg_idx"]),
        "segment_indices": segment_indices,
        "boundary": boundary,
        "entry_status": str(boundary["entry_status"]),
        "exit_status": str(boundary["exit_status"]),
        "center_count": int(len(center_id_rows)),
        "relation_count": int(len(link_rows)),
        "center_relations": [
            {
                "from_center_id": int(link["from_center_id"]),
                "to_center_id": int(link["to_center_id"]),
                "relation": str(link["relation"]),
                "direction": str(link["direction"]),
            }
            for link in link_rows
        ],
        "rule": "state_machine_center_walk_pending_cutoff_confirmed_trend_absorbs_exit",
    }


def _dedupe_sorted(values: Sequence[int]) -> list[int]:
    return sorted(set(int(value) for value in values))


def _center_trend_boundary(
    *,
    center_ids: Sequence[int],
    links: Sequence[Mapping[str, Any]],
    centers_by_id: Mapping[int, Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
    direction: str,
    absorb_exit: bool = True,
) -> dict[str, Any]:
    first_center = centers_by_id[int(center_ids[0])]
    last_center = centers_by_id[int(center_ids[-1])]
    entry_segment_indices = _detect_entry_segment_indices(
        ordered=ordered,
        first_center=first_center,
        direction=direction,
    )
    center_core_segment_indices: list[int] = []
    center_evolution_segment_indices: list[int] = []
    for center_id in center_ids:
        center = centers_by_id[int(center_id)]
        core_indices = [int(value) for value in center.get("core_segment_indices") or []]
        center_core_segment_indices.extend(core_indices)
        core_set = set(core_indices)
        center_evolution_segment_indices.extend(
            int(value)
            for value in center.get("segment_indices") or []
            if int(value) not in core_set
        )

    link_segment_indices = _dedupe_sorted(
        [
            int(value)
            for link in links
            for value in (link.get("segment_indices") or [])
        ]
    )
    core_set = set(center_core_segment_indices)
    connector_segment_indices = [idx for idx in link_segment_indices if idx not in core_set]
    exit_segment_indices = [
        int(value)
        for value in last_center.get("segment_indices") or []
        if int(value) > int(last_center["core_end_seg_idx"])
    ]
    effective_start = min(entry_segment_indices) if entry_segment_indices else int(first_center["core_start_seg_idx"])
    confirmed_end = int(last_center["core_end_seg_idx"])
    all_effective_parts = [
        *center_core_segment_indices,
        *center_evolution_segment_indices,
        *connector_segment_indices,
    ]
    if not bool(absorb_exit):
        all_effective_parts = [
            *center_core_segment_indices,
            *[
                idx
                for idx in connector_segment_indices
                if idx <= int(last_center["core_end_seg_idx"])
            ],
        ]
    all_effective = _dedupe_sorted(
        [
            *all_effective_parts,
        ]
    )
    effective_end = max(all_effective) if all_effective else confirmed_end
    exit_status = _exit_status_for_center(last_center, exit_segment_indices)
    return {
        "effective_start_seg_idx": effective_start,
        "confirmed_end_seg_idx": confirmed_end,
        "effective_end_seg_idx": int(effective_end),
        "first_center_core_segment_indices": [int(value) for value in first_center.get("core_segment_indices") or []],
        "last_center_core_segment_indices": [int(value) for value in last_center.get("core_segment_indices") or []],
        "entry_segment_indices": _dedupe_sorted(entry_segment_indices),
        "entry_status": "detected" if entry_segment_indices else "none",
        "center_core_segment_indices": _dedupe_sorted(center_core_segment_indices),
        "center_evolution_segment_indices": _dedupe_sorted(center_evolution_segment_indices),
        "connector_segment_indices": connector_segment_indices,
        "exit_segment_indices": _dedupe_sorted(exit_segment_indices),
        "exit_status": exit_status,
        "absorbs_exit": bool(absorb_exit),
        "boundary_rule": "pending_cuts_at_last_center_core_confirmed_trend_may_absorb_exit",
    }


def _walk_type_for_trend_type(trend_type: str) -> str:
    if trend_type == "uptrend":
        return "up"
    if trend_type == "downtrend":
        return "down"
    if trend_type == "sideways":
        return "sideways"
    if trend_type.startswith("pending"):
        return "pending"
    if trend_type == "unresolved_tail":
        return "unresolved"
    return "unknown"


def _walk_status_for_trend_type(trend_type: str, is_confirmed: bool) -> str:
    if trend_type == "unresolved_tail":
        return "unresolved"
    if trend_type == "sideways":
        return "confirmed"
    if trend_type.startswith("pending"):
        return "pending"
    if is_confirmed:
        return "confirmed"
    return "pending"


def _tail_status_for_trend_boundary(boundary: Mapping[str, Any]) -> str:
    exit_status = str(boundary.get("exit_status") or "none")
    if exit_status == "none":
        return "none"
    if exit_status == "failed":
        return "failed_exit"
    if exit_status == "confirmed":
        return "confirmed_exit"
    return "unresolved_tail"


def _sideways_type_for_trend(
    *,
    trend_type: str,
    role: str,
    center_count: int,
    relation_count: int,
) -> str | None:
    if trend_type != "sideways":
        return None
    if role == "isolated_center_sideways" and int(center_count) == 1:
        return "single_center_sideways"
    if int(center_count) > 1 and int(relation_count) == 0:
        return "multi_center_overlap_sideways"
    if role == "failed_trend_sideways":
        return "failed_trend_sideways"
    return "transition_sideways"


def _exit_status_for_center(center: Mapping[str, Any], exit_segment_indices: Sequence[int]) -> str:
    if not exit_segment_indices:
        return "none"
    leave_set = {int(value) for value in center.get("leave_segment_indices") or []}
    if not leave_set:
        return "pending"
    post_core = [
        int(value)
        for value in center.get("segment_indices") or []
        if int(value) > int(center["core_end_seg_idx"])
    ]
    returned_after_leave = False
    seen_leave = False
    non_leave_sets = set(int(value) for value in center.get("inside_segment_indices") or []) | set(
        int(value) for value in center.get("expand_segment_indices") or []
    )
    for segment_idx in post_core:
        if segment_idx in leave_set:
            seen_leave = True
        elif seen_leave and segment_idx in non_leave_sets:
            returned_after_leave = True
            break
    if returned_after_leave:
        return "failed"
    return "pending"


def _detect_entry_segment_indices(
    *,
    ordered: Sequence[Mapping[str, Any]],
    first_center: Mapping[str, Any],
    direction: str,
) -> list[int]:
    core_start = int(first_center["core_start_seg_idx"])
    idx_to_pos = {int(row["idx"]): pos for pos, row in enumerate(ordered)}
    pos = idx_to_pos.get(core_start)
    if pos is None or pos <= 0:
        return []
    zd = float(first_center["zd"])
    zg = float(first_center["zg"])
    entry: list[int] = []
    scan_pos = pos - 1
    while scan_pos >= 0:
        segment = ordered[scan_pos]
        if not _is_entry_segment(segment, zd=zd, zg=zg, direction=direction):
            break
        entry.append(int(segment["idx"]))
        scan_pos -= 1
    return list(reversed(entry))


def _is_entry_segment(segment: Mapping[str, Any], *, zd: float, zg: float, direction: str) -> bool:
    low = _seg_low(segment)
    high = _seg_high(segment)
    overlaps_center = low <= float(zg) and high >= float(zd)
    if overlaps_center:
        return True
    if direction == "up":
        return high < float(zd)
    if direction == "down":
        return low > float(zg)
    return False


def _build_center_trends(
    *,
    centers: Sequence[Mapping[str, Any]],
    center_links: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
    min_trend_center_count: int,
) -> list[dict[str, Any]]:
    if not centers:
        return []
    centers_by_id = {int(center["center_id"]): center for center in centers}
    if not center_links:
        return [
            _make_center_trend(
                trend_id=0,
                center_ids=[int(center["center_id"]) for center in centers],
                links=[],
                centers_by_id=centers_by_id,
                ordered=ordered,
                trend_type="sideways",
                direction="none",
                is_confirmed=True,
                role="isolated_center_sideways",
            )
        ]

    trends: list[dict[str, Any]] = []
    run_links: list[Mapping[str, Any]] = []
    run_center_ids: list[int] = []
    previous_direction: str | None = None

    def flush_run() -> None:
        if not run_center_ids:
            return
        direction = previous_direction or "none"
        trend_type, is_confirmed = _trend_type_for_direction(
            direction=direction,
            center_count=len(run_center_ids),
            min_trend_center_count=min_trend_center_count,
        )
        trends.append(
            _make_center_trend(
                trend_id=len(trends),
                center_ids=run_center_ids,
                links=run_links,
                centers_by_id=centers_by_id,
                ordered=ordered,
                trend_type=trend_type,
                direction=direction,
                is_confirmed=is_confirmed,
                role="confirmed_center_trend" if is_confirmed else "below_threshold_center_trend",
                absorb_exit=bool(is_confirmed),
            )
        )

    for link in center_links:
        direction = str(link["direction"])
        from_center_id = int(link["from_center_id"])
        to_center_id = int(link["to_center_id"])
        if previous_direction is None:
            previous_direction = direction
            run_links = [link]
            run_center_ids = [from_center_id, to_center_id]
            continue
        if direction == previous_direction:
            run_links.append(link)
            if run_center_ids[-1] != from_center_id:
                run_center_ids.append(from_center_id)
            run_center_ids.append(to_center_id)
            continue

        flush_run()
        previous_direction = direction
        run_links = [link]
        run_center_ids = [from_center_id, to_center_id]

    flush_run()
    _mark_pending_reversal_trends(trends)
    _mark_confirmed_exit_statuses(trends)
    _append_pending_unresolved_segment_walks(trends=trends, ordered=ordered)
    return trends


def _mark_pending_reversal_trends(trends: Sequence[dict[str, Any]]) -> None:
    previous_confirmed_direction: str | None = None
    for trend in trends:
        direction = str(trend.get("direction") or "none")
        trend_type = str(trend.get("trend_type") or "")
        if trend_type in {"uptrend", "downtrend"}:
            previous_confirmed_direction = direction
            continue
        if trend_type in {"pending_up", "pending_down"} and previous_confirmed_direction in {"up", "down"}:
            if direction != previous_confirmed_direction:
                trend["trend_type"] = "pending_reversal"
                trend["role"] = "pending_opposite_reversal"


def _mark_confirmed_exit_statuses(trends: Sequence[dict[str, Any]]) -> None:
    for pos, trend in enumerate(trends):
        if str(trend.get("exit_status") or "") != "pending":
            continue
        if pos + 1 < len(trends):
            trend["exit_status"] = "confirmed"
            trend["boundary"]["exit_status"] = "confirmed"
            trend["tail_status"] = "confirmed_exit"


def _append_pending_unresolved_segment_walks(
    *,
    trends: list[dict[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
) -> None:
    if not trends:
        return
    assigned = {int(idx) for trend in trends for idx in (trend.get("segment_indices") or [])}
    appended: list[dict[str, Any]] = []
    for trend in list(trends):
        if str(trend.get("status") or "") != "pending":
            continue
        boundary = trend.get("boundary") if isinstance(trend.get("boundary"), Mapping) else {}
        excluded = _dedupe_sorted(
            [
                *[int(value) for value in boundary.get("center_evolution_segment_indices") or []],
                *[int(value) for value in boundary.get("exit_segment_indices") or []],
            ]
        )
        excluded = [idx for idx in excluded if idx not in assigned]
        if not excluded:
            continue
        for group in _contiguous_index_groups(excluded):
            tail = _make_unresolved_tail_trend(
                trend_id=len(trends) + len(appended),
                source_trend=trend,
                tail_segment_indices=group,
                ordered=ordered,
            )
            appended.append(tail)
            assigned.update(int(idx) for idx in group)
        trend["tail_status"] = "unresolved_tail"
    if appended:
        trends.extend(appended)
        trends.sort(key=lambda item: (int(item["start_seg_idx"]), int(item["end_seg_idx"]), int(item["trend_id"])))
        for new_id, trend in enumerate(trends):
            trend["trend_id"] = new_id
            trend["walk_id"] = new_id


def _contiguous_index_groups(indices: Sequence[int]) -> list[list[int]]:
    rows = _dedupe_sorted(indices)
    if not rows:
        return []
    groups: list[list[int]] = [[rows[0]]]
    for idx in rows[1:]:
        if idx == groups[-1][-1] + 1:
            groups[-1].append(idx)
        else:
            groups.append([idx])
    return groups


def _make_unresolved_tail_trend(
    *,
    trend_id: int,
    source_trend: Mapping[str, Any],
    tail_segment_indices: Sequence[int],
    ordered: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    by_idx = {int(row["idx"]): dict(row) for row in ordered}
    segment_indices = [int(idx) for idx in tail_segment_indices if int(idx) in by_idx]
    if not segment_indices:
        raise ValueError("unresolved tail has no valid segment indices")
    start_idx = min(segment_indices)
    end_idx = max(segment_indices)
    confirmed_end = int(start_idx)
    return {
        "trend_id": int(trend_id),
        "walk_id": int(trend_id),
        "trend_type": "unresolved_tail",
        "walk_type": "unresolved",
        "status": "unresolved",
        "sideways_type": None,
        "direction": str(source_trend.get("direction") or "none"),
        "is_confirmed": False,
        "role": "unresolved_tail_after_pending",
        "source_trend_id": int(source_trend["trend_id"]),
        "center_ids": [],
        "link_ids": [],
        "start_center_id": None,
        "end_center_id": None,
        "start_seg_idx": int(start_idx),
        "end_seg_idx": int(end_idx),
        "confirmed_end_seg_idx": int(confirmed_end),
        "segment_indices": segment_indices,
        "boundary": {
            "effective_start_seg_idx": int(start_idx),
            "confirmed_end_seg_idx": int(confirmed_end),
            "effective_end_seg_idx": int(end_idx),
            "first_center_core_segment_indices": [],
            "last_center_core_segment_indices": [],
            "entry_segment_indices": [],
            "entry_status": "none",
            "center_core_segment_indices": [],
            "center_evolution_segment_indices": [],
            "connector_segment_indices": [],
            "exit_segment_indices": segment_indices,
            "exit_status": "unresolved",
            "absorbs_exit": False,
            "boundary_rule": "terminal_pending_exit_segments_are_unresolved_tail",
        },
        "entry_status": "none",
        "exit_status": "unresolved",
        "tail_status": "unresolved_tail",
        "center_count": 0,
        "relation_count": 0,
        "center_relations": [],
        "rule": "terminal_pending_exit_segments_are_split_to_unresolved_tail",
    }


def _make_center_trend_annotation(segment: Mapping[str, Any]) -> dict[str, Any]:
    row = _make_center_detector_annotation(segment)
    row.update(
        {
            "center_link_ids": [],
            "center_trend_id": None,
            "center_trend_type": "none",
            "center_trend_role": "none",
        }
    )
    return row


def _annotate_center_trends(
    *,
    annotations: list[dict[str, Any]],
    centers: Sequence[Mapping[str, Any]],
    center_links: Sequence[Mapping[str, Any]],
    trends: Sequence[Mapping[str, Any]],
) -> None:
    idx_to_annotation = {int(row["idx"]): row for row in annotations}
    for center in centers:
        for segment_idx in center.get("segment_indices") or []:
            row = idx_to_annotation.get(int(segment_idx))
            if row is None:
                continue
            row["center_id"] = int(center["center_id"])
            if row["center_role"] == "none":
                row["center_role"] = "center_member"
    for link in center_links:
        for segment_idx in link.get("segment_indices") or []:
            row = idx_to_annotation.get(int(segment_idx))
            if row is None:
                continue
            row.setdefault("center_link_ids", []).append(int(link["link_id"]))
    for trend in trends:
        for segment_idx in trend.get("segment_indices") or []:
            row = idx_to_annotation.get(int(segment_idx))
            if row is None:
                continue
            row["center_trend_id"] = int(trend["trend_id"])
            row["center_trend_type"] = str(trend["trend_type"])
            row["center_trend_role"] = str(trend["role"])


def _build_partition_walks(
    *,
    l0_walks: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered_indices = [int(row["idx"]) for row in ordered]
    if not ordered_indices or not l0_walks:
        return [], []
    sorted_walks = sorted(
        [dict(walk) for walk in l0_walks if str(walk.get("trend_type") or "") != "unresolved_tail"],
        key=lambda item: (int(item["start_seg_idx"]), int(item["end_seg_idx"]), int(item["walk_id"])),
    )
    confirmed_claim_indices = {
        int(idx)
        for walk in sorted_walks
        if str(walk.get("status") or "") == "confirmed"
        for idx in (walk.get("segment_indices") or [])
    }
    partitions: list[dict[str, Any]] = []
    cursor = ordered_indices[0]

    for walk in sorted_walks:
        raw_start = int(walk["start_seg_idx"])
        raw_end = int(walk["end_seg_idx"])
        if raw_end < cursor:
            continue
        source_indices = [
            int(idx)
            for idx in walk.get("segment_indices") or []
            if int(idx) in ordered_indices and int(idx) >= cursor
        ]
        if str(walk.get("status") or "") != "confirmed":
            source_indices = [idx for idx in source_indices if idx not in confirmed_claim_indices]
        if not source_indices:
            continue
        for group in _contiguous_index_groups(source_indices):
            if not group or group[-1] < cursor:
                continue
            group = [idx for idx in group if idx >= cursor]
            partition = _make_partition_walk(
                partition_id=len(partitions),
                source_walk=walk,
                start_idx=group[0],
                end_idx=group[-1],
                segment_indices=group,
                was_trimmed=group[0] != raw_start or group[-1] != raw_end,
            )
            partitions.append(partition)
            cursor = int(partition["end_seg_idx"]) + 1

    partitions = _insert_unresolved_gap_partitions(
        partitions=partitions,
        ordered_indices=ordered_indices,
    )
    for new_id, partition in enumerate(partitions):
        partition["partition_id"] = int(new_id)
    split_points = _build_split_points_for_partitions(partitions, ordered=ordered)
    return partitions, split_points


def _insert_unresolved_gap_partitions(
    *,
    partitions: Sequence[Mapping[str, Any]],
    ordered_indices: Sequence[int],
) -> list[dict[str, Any]]:
    if not ordered_indices:
        return []
    rows = [dict(partition) for partition in sorted(partitions, key=lambda item: int(item["start_seg_idx"]))]
    output: list[dict[str, Any]] = []
    cursor = int(ordered_indices[0])
    for partition in rows:
        start = int(partition["start_seg_idx"])
        end = int(partition["end_seg_idx"])
        if cursor < start:
            gap_indices = [idx for idx in ordered_indices if cursor <= int(idx) < start]
            if gap_indices:
                output.append(_make_unresolved_partition(partition_id=len(output), segment_indices=gap_indices))
        output.append(partition)
        cursor = max(cursor, end + 1)
    last_idx = int(ordered_indices[-1])
    if cursor <= last_idx:
        gap_indices = [idx for idx in ordered_indices if cursor <= int(idx) <= last_idx]
        if gap_indices:
            output.append(_make_unresolved_partition(partition_id=len(output), segment_indices=gap_indices))
    return sorted(output, key=lambda item: int(item["start_seg_idx"]))


def _make_unresolved_partition(*, partition_id: int, segment_indices: Sequence[int]) -> dict[str, Any]:
    rows = _dedupe_sorted(segment_indices)
    return {
        "partition_id": int(partition_id),
        "source_walk_ids": [],
        "source_trend_type": "unresolved_tail",
        "walk_type": "unresolved",
        "status": "unresolved",
        "tail_status": "unresolved_tail",
        "start_seg_idx": int(rows[0]),
        "end_seg_idx": int(rows[-1]),
        "confirmed_end_seg_idx": int(rows[0]),
        "segment_indices": rows,
        "center_ids": [],
        "link_ids": [],
        "was_trimmed_from_structure_walk": False,
        "raw_start_seg_idx": int(rows[0]),
        "raw_end_seg_idx": int(rows[-1]),
        "rule": "uncovered_partition_gap_is_unresolved_tail",
    }


def _build_split_points_for_partitions(
    partitions: Sequence[Mapping[str, Any]],
    *,
    ordered: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    split_points: list[dict[str, Any]] = []
    by_idx = {int(row["idx"]): dict(row) for row in ordered}
    previous_partition: Mapping[str, Any] | None = None
    for partition in partitions:
        if previous_partition is not None:
            extreme = _split_extreme_between(previous_partition, partition, by_idx=by_idx)
            split_points.append(
                {
                    "split_id": int(len(split_points)),
                    "split_type": _split_type_between(previous_partition, partition),
                    "prev_partition_id": int(previous_partition["partition_id"]),
                    "next_partition_id": int(partition["partition_id"]),
                    "prev_walk_id": int(previous_partition["source_walk_ids"][-1]) if previous_partition.get("source_walk_ids") else None,
                    "next_walk_id": int(partition["source_walk_ids"][0]) if partition.get("source_walk_ids") else None,
                    "end_prev_seg_idx": int(previous_partition["end_seg_idx"]),
                    "start_next_seg_idx": int(partition["start_seg_idx"]),
                    "pivot_center_id": _pivot_center_id(previous_partition, partition),
                    "pivot_seg_idx": extreme["pivot_seg_idx"],
                    "pivot_price": extreme["pivot_price"],
                    "pivot_extreme_type": extreme["pivot_extreme_type"],
                    "pivot_source": extreme["pivot_source"],
                    "reason": "partition_layer_removes_structure_walk_overlap_and_fills_gaps",
                }
            )
        previous_partition = partition
    return split_points


def _split_extreme_between(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    window_indices = _dedupe_sorted(
        [
            *[int(value) for value in previous.get("segment_indices") or []],
            *[int(value) for value in current.get("segment_indices") or []],
        ]
    )
    window_indices = [idx for idx in window_indices if idx in by_idx]
    if not window_indices:
        fallback_idx = int(previous["end_seg_idx"])
        return {
            "pivot_seg_idx": fallback_idx,
            "pivot_price": None,
            "pivot_extreme_type": "unknown",
            "pivot_source": "empty_boundary_window",
        }
    extreme_type = _infer_split_extreme_type(previous, current)
    if extreme_type == "low":
        pivot_idx = min(window_indices, key=lambda idx: (_seg_low(by_idx[idx]), abs(idx - int(previous["end_seg_idx"]))))
        price = _seg_low(by_idx[pivot_idx])
    else:
        pivot_idx = max(window_indices, key=lambda idx: (_seg_high(by_idx[idx]), -abs(idx - int(previous["end_seg_idx"]))))
        price = _seg_high(by_idx[pivot_idx])
        extreme_type = "high"
    return {
        "pivot_seg_idx": int(pivot_idx),
        "pivot_price": float(price),
        "pivot_extreme_type": extreme_type,
        "pivot_source": "adjacent_partition_boundary_window",
    }


def _infer_split_extreme_type(previous: Mapping[str, Any], current: Mapping[str, Any]) -> str:
    prev_type = str(previous.get("walk_type") or "")
    curr_type = str(current.get("walk_type") or "")
    if prev_type == "up":
        return "high"
    if prev_type == "down":
        return "low"
    if curr_type == "up":
        return "low"
    if curr_type == "down":
        return "high"
    prev_source = str(previous.get("source_trend_type") or "")
    curr_source = str(current.get("source_trend_type") or "")
    if prev_source in {"pending_up", "uptrend"}:
        return "high"
    if prev_source in {"pending_down", "downtrend"}:
        return "low"
    if curr_source in {"pending_up", "uptrend"}:
        return "low"
    if curr_source in {"pending_down", "downtrend"}:
        return "high"
    return "high"


def _make_partition_walk(
    *,
    partition_id: int,
    source_walk: Mapping[str, Any],
    start_idx: int,
    end_idx: int,
    segment_indices: Sequence[int],
    was_trimmed: bool,
) -> dict[str, Any]:
    return {
        "partition_id": int(partition_id),
        "source_walk_ids": [int(source_walk["walk_id"])],
        "source_trend_type": str(source_walk.get("trend_type") or ""),
        "walk_type": str(source_walk.get("walk_type") or ""),
        "status": str(source_walk.get("status") or ""),
        "tail_status": str(source_walk.get("tail_status") or ""),
        "start_seg_idx": int(start_idx),
        "end_seg_idx": int(end_idx),
        "confirmed_end_seg_idx": min(max(int(source_walk.get("confirmed_end_seg_idx", start_idx)), int(start_idx)), int(end_idx)),
        "segment_indices": [int(idx) for idx in segment_indices],
        "center_ids": [int(value) for value in source_walk.get("center_ids") or []],
        "link_ids": [int(value) for value in source_walk.get("link_ids") or []],
        "was_trimmed_from_structure_walk": bool(was_trimmed),
        "raw_start_seg_idx": int(source_walk["start_seg_idx"]),
        "raw_end_seg_idx": int(source_walk["end_seg_idx"]),
        "rule": "partition_walks_are_non_overlapping_projection_of_l0_structure_walks",
    }


def _split_type_between(previous: Mapping[str, Any], current: Mapping[str, Any]) -> str:
    prev_type = str(previous.get("source_trend_type") or "")
    curr_type = str(current.get("source_trend_type") or "")
    if curr_type == "unresolved_tail":
        return "unresolved_tail"
    if curr_type == "pending_reversal":
        return "pending_reversal_cutoff"
    if prev_type in {"uptrend", "downtrend"} and curr_type in {"uptrend", "downtrend"} and prev_type != curr_type:
        return "confirmed_reversal"
    if "sideways" in {str(previous.get("walk_type") or ""), str(current.get("walk_type") or "")}:
        return "sideways_transition"
    return "pending_cutoff"


def _pivot_center_id(previous: Mapping[str, Any], current: Mapping[str, Any]) -> int | None:
    prev_centers = [int(value) for value in previous.get("center_ids") or []]
    curr_centers = [int(value) for value in current.get("center_ids") or []]
    common = sorted(set(prev_centers).intersection(curr_centers))
    if common:
        return int(common[0])
    if prev_centers and curr_centers:
        return int(prev_centers[-1]) if prev_centers[-1] + 1 == curr_centers[0] else None
    return None


def _annotate_partitions(
    *,
    annotations: list[dict[str, Any]],
    partition_walks: Sequence[Mapping[str, Any]],
) -> None:
    idx_to_annotation = {int(row["idx"]): row for row in annotations}
    for partition in partition_walks:
        for segment_idx in partition.get("segment_indices") or []:
            row = idx_to_annotation.get(int(segment_idx))
            if row is None:
                continue
            row["partition_id"] = int(partition["partition_id"])
            row["partition_walk_type"] = str(partition.get("walk_type") or "")
            row["partition_status"] = str(partition.get("status") or "")


def _project_center_trends_to_candidate_l1_segments(
    *,
    trends: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
    include_pending: bool = False,
    end_policy: str = "confirmed",
) -> list[dict[str, Any]]:
    by_idx = {int(row["idx"]): dict(row) for row in ordered}
    candidates: list[dict[str, Any]] = []
    for trend in trends:
        trend_type = str(trend.get("trend_type") or "")
        is_confirmed = bool(trend.get("is_confirmed"))
        if trend_type not in {"uptrend", "downtrend"} and not (include_pending and trend_type.startswith("pending_")):
            continue
        if not is_confirmed and not include_pending:
            continue
        start_idx = int(trend["start_seg_idx"])
        if str(end_policy) == "effective":
            end_idx = int(trend["end_seg_idx"])
        else:
            end_idx = int(trend["confirmed_end_seg_idx"])
        segment_indices = [
            int(row["idx"])
            for row in ordered
            if start_idx <= int(row["idx"]) <= end_idx
        ]
        if not segment_indices:
            continue
        rows = [by_idx[idx] for idx in segment_indices if idx in by_idx]
        if not rows:
            continue
        first = by_idx[segment_indices[0]]
        last = by_idx[segment_indices[-1]]
        p1 = float(first.get("p1", 0.0))
        p2 = float(last.get("p2", 0.0))
        if trend_type in {"uptrend", "pending_up"}:
            direction = "UP"
        elif trend_type in {"downtrend", "pending_down"}:
            direction = "DOWN"
        elif p2 > p1:
            direction = "UP"
        elif p2 < p1:
            direction = "DOWN"
        else:
            direction = "FLAT"
        candidates.append(
            {
                "idx": int(len(candidates)),
                "name": f"candidate_l1_from_center_trend_{len(candidates) + 1}",
                "source": "l0_center_trend_projection",
                "source_trend_id": int(trend["trend_id"]),
                "trend_type": trend_type,
                "sideways_type": trend.get("sideways_type"),
                "direction": str(trend.get("direction") or ""),
                "center_ids": [int(value) for value in trend.get("center_ids") or []],
                "link_ids": [int(value) for value in trend.get("link_ids") or []],
                "begin_l0_seg_idx": int(segment_indices[0]),
                "end_l0_seg_idx": int(segment_indices[-1]),
                "confirmed_end_l0_seg_idx": int(trend["confirmed_end_seg_idx"]),
                "effective_end_l0_seg_idx": int(trend["end_seg_idx"]),
                "projection_end_policy": str(end_policy),
                "entry_status": str(trend.get("entry_status") or ""),
                "exit_status": str(trend.get("exit_status") or ""),
                "source_l0_segment_indices": segment_indices,
                "begin_idx": int(first.get("begin_idx", segment_indices[0])),
                "end_idx": int(last.get("end_idx", segment_indices[-1])),
                "t1": str(first.get("t1") or ""),
                "t2": str(last.get("t2") or ""),
                "p1": p1,
                "p2": p2,
                "high": max(_seg_high(row) for row in rows),
                "low": min(_seg_low(row) for row in rows),
                "dir": direction,
                "is_sure": bool(all(bool(row.get("is_sure", True)) for row in rows)),
                "rule": "project_confirmed_l0_center_trend_to_candidate_l1_without_replacing_production_l1",
            }
        )
    return candidates


def classify_l0_trends_from_centers(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "",
    core_segment_count: int = 4,
    min_trend_center_count: int = 3,
    project_candidate_l1: bool = False,
    candidate_l1_end_policy: str = "confirmed",
    include_pending_candidate_l1: bool = False,
) -> dict[str, Any]:
    ordered = _ordered_segments(source_segments)
    center_payload = detect_l0_centers(
        ordered,
        symbol=symbol,
        base_level=base_level,
        core_segment_count=core_segment_count,
    )
    centers = [dict(center) for center in center_payload.get("centers") or []]
    center_links = _build_center_links(centers=centers, ordered=ordered)
    trends = _build_center_trends(
        centers=centers,
        center_links=center_links,
        ordered=ordered,
        min_trend_center_count=max(2, int(min_trend_center_count)),
    )
    partition_walks, split_points = _build_partition_walks(l0_walks=trends, ordered=ordered)
    annotations = [_make_center_trend_annotation(segment) for segment in ordered]
    _annotate_center_trends(
        annotations=annotations,
        centers=centers,
        center_links=center_links,
        trends=trends,
    )
    _annotate_partitions(annotations=annotations, partition_walks=partition_walks)
    candidate_l1_segments = (
        _project_center_trends_to_candidate_l1_segments(
            trends=trends,
            ordered=ordered,
            include_pending=bool(include_pending_candidate_l1),
            end_policy=str(candidate_l1_end_policy),
        )
        if bool(project_candidate_l1)
        else []
    )
    return {
        "schema_version": "l0_center_trends_v1",
        "symbol": str(symbol),
        "base_level": str(base_level).upper(),
        "rules": {
            "source_center_schema_version": str(center_payload.get("schema_version") or ""),
            "center_source": "detect_l0_centers",
            "center_core_count": int(max(3, int(core_segment_count))),
            "center_link_rule": "adjacent_detected_centers_use_non_overlap_relation",
            "trend_rule": "center_sequence_state_machine_confirm_same_direction_links_cut_pending_tail",
            "direction_change_rule": "opposite_link_after_confirmed_trend_is_pending_reversal_until_second_opposite_link_confirms",
            "trend_boundary_rule": "pending_cuts_at_last_center_core_confirmed_trend_may_absorb_exit",
            "entry_rule": "scan_backward_from_first_center_core_while_segments_enter_or_approach_center_interval",
            "exit_status_rule": "last_center_post_core_segments_pending_until_next_trend_confirms",
            "pending_type_rule": "below_threshold_same_direction_links_are_pending_up_or_pending_down_opposite_after_confirmed_trend_is_pending_reversal",
            "unresolved_tail_rule": "terminal_pending_exit_segments_are_split_out_not_absorbed",
            "partition_rule": "project_structure_walks_to_non_overlapping_l0_partition_walks",
            "candidate_l1_projection_rule": "confirmed_uptrend_downtrend_project_to_candidate_l1_sidecar_only",
            "candidate_l1_end_policy": str(candidate_l1_end_policy),
            "include_pending_candidate_l1": bool(include_pending_candidate_l1),
            "min_trend_center_count": int(max(2, int(min_trend_center_count))),
            "center_type_usage": "metadata_only_not_primary_trend_signal",
        },
        "segment_count": int(len(ordered)),
        "center_count": int(len(centers)),
        "center_link_count": int(len(center_links)),
        "trend_count": int(len(trends)),
        "l0_walk_count": int(len(trends)),
        "partition_walk_count": int(len(partition_walks)),
        "split_point_count": int(len(split_points)),
        "candidate_l1_count": int(len(candidate_l1_segments)),
        "centers": centers,
        "center_links": center_links,
        "trends": trends,
        "l0_walks": trends,
        "partition_walks": partition_walks,
        "split_points": split_points,
        "candidate_l1_segments": candidate_l1_segments,
        "segments": annotations,
    }


def _empty_annotation(segment: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "idx": int(segment["idx"]),
        "begin_idx": int(segment.get("begin_idx", segment["idx"])),
        "end_idx": int(segment.get("end_idx", segment["idx"])),
        "t1": str(segment.get("t1") or ""),
        "t2": str(segment.get("t2") or ""),
        "p1": float(segment.get("p1", 0.0)),
        "p2": float(segment.get("p2", 0.0)),
        "high": _seg_high(segment),
        "low": _seg_low(segment),
        "dir": str(segment.get("dir") or ""),
        "structure_type": STRUCTURE_CONNECTOR,
        "movement_id": None,
        "center_id": None,
        "reason": "unclassified",
    }


def _classify_overlap_segment(segment: Mapping[str, Any], *, center: Mapping[str, Any]) -> tuple[str, str]:
    zd = float(center["zd"])
    zg = float(center["zg"])
    if _seg_high(segment) > zg or _seg_low(segment) < zd:
        return STRUCTURE_EXPANSION, "overlaps_fixed_center_and_expands_range"
    return STRUCTURE_CENTER, "inside_fixed_center_interval"


def _movement_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    if not segments:
        return "UNKNOWN"
    first = segments[0]
    last = segments[-1]
    if float(last.get("p2", 0.0)) >= float(first.get("p1", 0.0)):
        return "UP"
    return "DOWN"


def _classify_center_relation(previous: Mapping[str, Any], current: Mapping[str, Any]) -> str:
    if float(current["zd"]) > float(previous["zg"]):
        return RELATION_UP_NON_OVERLAP
    if float(current["zg"]) < float(previous["zd"]):
        return RELATION_DOWN_NON_OVERLAP
    return RELATION_OVERLAP_OR_EXPANSION


def _leave_direction(rows: Sequence[Mapping[str, Any]], center: Mapping[str, Any] | None) -> str:
    if not rows or center is None:
        return "none"
    latest = rows[-1]
    zd = float(center["zd"])
    zg = float(center["zg"])
    if _seg_low(latest) > zg:
        return "up"
    if _seg_high(latest) < zd:
        return "down"
    return "none"


def _build_movement(
    *,
    movement_id: int,
    ordered: Sequence[Mapping[str, Any]],
    start_pos: int,
    end_pos: int,
    center_ids: Sequence[int],
    end_reason: str,
    is_closed: bool,
) -> dict[str, Any]:
    rows = list(ordered[start_pos : end_pos + 1])
    if not rows:
        raise ValueError("movement rows are empty")
    return {
        "movement_id": int(movement_id),
        "start_seg_idx": int(rows[0]["idx"]),
        "end_seg_idx": int(rows[-1]["idx"]),
        "segment_indices": [int(row["idx"]) for row in rows],
        "segment_count": int(len(rows)),
        "center_ids": [int(v) for v in center_ids],
        "direction": _movement_direction(rows),
        "movement_type": "consolidation" if center_ids else "transition",
        "trend_type": "sideways" if center_ids else "incomplete",
        "center_count": int(len(center_ids)),
        "center_relation_summary": "single_center" if len(center_ids) == 1 else ("no_center" if not center_ids else "pending"),
        "center_relations": [],
        "leave_direction": "none",
        "walk_ids": [],
        "aggregate_trend_type": "sideways" if center_ids else "incomplete",
        "end_reason": str(end_reason),
        "is_closed": bool(is_closed),
    }


def _build_center_walks(
    *,
    centers: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
    trend_min_center_count: int,
) -> list[dict[str, Any]]:
    center_rows = [dict(item) for item in centers]
    center_by_id = {int(item["center_id"]): dict(item) for item in center_rows}
    if not center_rows:
        segment_indices = [int(row["idx"]) for row in ordered]
        return [
            {
                "walk_id": 0,
                "movement_type": "transition",
                "trend_type": "incomplete",
                "center_count": 0,
                "center_ids": [],
                "start_seg_idx": segment_indices[0] if segment_indices else None,
                "end_seg_idx": segment_indices[-1] if segment_indices else None,
                "segment_indices": segment_indices,
                "center_relation_summary": "no_center",
                "center_relations": [],
                "leave_direction": "none",
                "rule": "no_center_incomplete_walk",
            }
        ]

    def build_walk(
        *,
        walk_id: int,
        selected_centers: Sequence[Mapping[str, Any]],
        selected_relations: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        local_centers = [dict(item) for item in selected_centers]
        local_relations = [dict(item) for item in selected_relations]
        relation_values = [str(item["relation"]) for item in local_relations]
        meets_trend_threshold = len(local_centers) >= int(trend_min_center_count)
        if not relation_values:
            movement_type = "consolidation"
            trend_type = "sideways"
            relation_summary = "single_center"
            rule = "single_center_sideways_walk"
        elif all(item == RELATION_UP_NON_OVERLAP for item in relation_values) and meets_trend_threshold:
            movement_type = "trend"
            trend_type = "uptrend"
            relation_summary = "same_direction_up_non_overlap"
            rule = "two_or_more_centers_same_direction_up_non_overlap"
        elif all(item == RELATION_DOWN_NON_OVERLAP for item in relation_values) and meets_trend_threshold:
            movement_type = "trend"
            trend_type = "downtrend"
            relation_summary = "same_direction_down_non_overlap"
            rule = "two_or_more_centers_same_direction_down_non_overlap"
        elif all(item == RELATION_UP_NON_OVERLAP for item in relation_values):
            movement_type = "consolidation"
            trend_type = "sideways"
            relation_summary = "same_direction_up_below_trend_threshold"
            rule = "same_direction_up_non_overlap_but_center_count_below_trend_threshold"
        elif all(item == RELATION_DOWN_NON_OVERLAP for item in relation_values):
            movement_type = "consolidation"
            trend_type = "sideways"
            relation_summary = "same_direction_down_below_trend_threshold"
            rule = "same_direction_down_non_overlap_but_center_count_below_trend_threshold"
        else:
            movement_type = "consolidation"
            trend_type = "sideways"
            relation_summary = "overlap_or_mixed_center_relations"
            rule = "overlapping_or_mixed_center_relations_sideways_walk"

        start_seg_idx = int(local_centers[0]["core_start_seg_idx"])
        end_seg_idx = int(local_centers[-1]["end_seg_idx"])
        segment_indices = [
            int(row["idx"])
            for row in ordered
            if start_seg_idx <= int(row["idx"]) <= end_seg_idx
        ]
        segment_index_set = set(segment_indices)
        return {
            "walk_id": int(walk_id),
            "movement_type": movement_type,
            "trend_type": trend_type,
            "center_count": int(len(local_centers)),
            "center_ids": [int(item["center_id"]) for item in local_centers],
            "start_seg_idx": start_seg_idx,
            "end_seg_idx": end_seg_idx,
            "segment_indices": segment_indices,
            "center_relation_summary": relation_summary,
            "center_relations": local_relations,
            "leave_direction": _leave_direction(
                [row for row in ordered if int(row["idx"]) in segment_index_set],
                local_centers[-1],
            ),
            "rule": rule,
        }

    if len(center_rows) == 1:
        return [build_walk(walk_id=0, selected_centers=center_rows, selected_relations=[])]

    center_relations: list[dict[str, Any]] = []
    for pos in range(1, len(center_rows)):
        previous = center_rows[pos - 1]
        current = center_rows[pos]
        relation = _classify_center_relation(previous, current)
        center_relations.append(
            {
                "from_center_id": int(previous["center_id"]),
                "to_center_id": int(current["center_id"]),
                "relation": relation,
            }
        )

    walks: list[dict[str, Any]] = []
    run_start_relation_pos = 0
    run_relation = str(center_relations[0]["relation"])
    for relation_pos in range(1, len(center_relations)):
        relation = str(center_relations[relation_pos]["relation"])
        if relation == run_relation:
            continue
        selected_centers = center_rows[run_start_relation_pos : relation_pos + 1]
        selected_relations = center_relations[run_start_relation_pos:relation_pos]
        walks.append(
            build_walk(
                walk_id=len(walks),
                selected_centers=selected_centers,
                selected_relations=selected_relations,
            )
        )
        run_start_relation_pos = relation_pos
        run_relation = relation

    walks.append(
        build_walk(
            walk_id=len(walks),
            selected_centers=center_rows[run_start_relation_pos : len(center_rows)],
            selected_relations=center_relations[run_start_relation_pos : len(center_relations)],
        )
    )
    _prepend_sideways_head_walk_before_initial_trend(
        walks=walks,
        center_by_id=center_by_id,
        ordered=ordered,
        min_head_segments=3,
    )
    _append_sideways_tail_walk_after_final_trend(
        walks=walks,
        center_by_id=center_by_id,
        ordered=ordered,
        min_tail_segments=3,
    )
    return walks


def _prepend_sideways_head_walk_before_initial_trend(
    *,
    walks: list[dict[str, Any]],
    center_by_id: Mapping[int, Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
    min_head_segments: int,
) -> None:
    if not walks:
        return
    first_walk = walks[0]
    if str(first_walk.get("movement_type") or "") != "trend":
        return
    center_ids = [int(value) for value in first_walk.get("center_ids") or []]
    if not center_ids:
        return
    first_center = dict(center_by_id.get(center_ids[0]) or {})
    if not first_center:
        return
    core_start_seg_idx = int(first_center.get("core_start_seg_idx", first_center.get("start_seg_idx", 0)))
    core_end_seg_idx = int(first_center.get("core_end_seg_idx", core_start_seg_idx))
    center_end_seg_idx = int(first_center.get("end_seg_idx", core_end_seg_idx))
    head_extension_indices = [
        int(row["idx"])
        for row in ordered
        if core_end_seg_idx < int(row["idx"]) <= center_end_seg_idx
    ]
    if len(head_extension_indices) < int(min_head_segments):
        return
    head_segment_indices = [
        int(row["idx"])
        for row in ordered
        if core_start_seg_idx <= int(row["idx"]) <= center_end_seg_idx
    ]
    head_segment_index_set = set(head_segment_indices)
    head_walk = {
        "walk_id": 0,
        "movement_type": "consolidation",
        "trend_type": "sideways",
        "center_count": 1,
        "center_ids": [int(first_center["center_id"])],
        "start_seg_idx": core_start_seg_idx,
        "end_seg_idx": center_end_seg_idx,
        "segment_indices": head_segment_indices,
        "center_relation_summary": "single_center_head_before_trend",
        "center_relations": [],
        "leave_direction": _leave_direction(
            [row for row in ordered if int(row["idx"]) in head_segment_index_set],
            first_center,
        ),
        "role": "sideways_head_before_trend",
        "head_end_seg_idx": center_end_seg_idx,
        "head_extension_segment_indices": head_extension_indices,
        "rule": "trend_first_center_evolves_for_min_head_segments_as_sideways_head",
    }
    for walk in walks:
        walk["walk_id"] = int(walk["walk_id"]) + 1
    walks.insert(0, head_walk)


def _append_sideways_tail_walk_after_final_trend(
    *,
    walks: list[dict[str, Any]],
    center_by_id: Mapping[int, Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
    min_tail_segments: int,
) -> None:
    if not walks:
        return
    final_walk = walks[-1]
    if str(final_walk.get("movement_type") or "") != "trend":
        return
    center_ids = [int(value) for value in final_walk.get("center_ids") or []]
    if not center_ids:
        return
    last_center = dict(center_by_id.get(center_ids[-1]) or {})
    if not last_center:
        return
    core_end_seg_idx = int(last_center.get("core_end_seg_idx", last_center.get("end_seg_idx", 0)))
    center_end_seg_idx = int(last_center.get("end_seg_idx", core_end_seg_idx))
    tail_segment_indices = [
        int(row["idx"])
        for row in ordered
        if core_end_seg_idx < int(row["idx"]) <= center_end_seg_idx
    ]
    if len(tail_segment_indices) < int(min_tail_segments):
        return

    trend_start = int(final_walk["start_seg_idx"])
    trend_segment_indices = [
        int(row["idx"])
        for row in ordered
        if trend_start <= int(row["idx"]) <= core_end_seg_idx
    ]
    final_walk["end_seg_idx"] = core_end_seg_idx
    final_walk["segment_indices"] = trend_segment_indices
    final_walk["leave_direction"] = _leave_direction(
        [row for row in ordered if int(row["idx"]) in set(trend_segment_indices)],
        last_center,
    )

    tail_start = min(tail_segment_indices)
    tail_walk_start = int(last_center.get("core_start_seg_idx", tail_start))
    tail_segment_with_core = [
        int(row["idx"])
        for row in ordered
        if tail_walk_start <= int(row["idx"]) <= center_end_seg_idx
    ]
    walks.append(
        {
            "walk_id": int(len(walks)),
            "movement_type": "consolidation",
            "trend_type": "sideways",
            "center_count": 1,
            "center_ids": [int(last_center["center_id"])],
            "start_seg_idx": tail_walk_start,
            "end_seg_idx": center_end_seg_idx,
            "segment_indices": tail_segment_with_core,
            "center_relation_summary": "single_center_tail_after_trend",
            "center_relations": [],
            "leave_direction": _leave_direction(
                [row for row in ordered if int(row["idx"]) in set(tail_segment_with_core)],
                last_center,
            ),
            "role": "sideways_tail_after_trend",
            "tail_start_seg_idx": tail_start,
            "tail_segment_indices": tail_segment_indices,
            "rule": "trend_final_center_evolves_for_min_tail_segments_as_sideways_tail",
        }
    )


def _augment_movements_with_walks(
    *,
    movements: Sequence[Mapping[str, Any]],
    walks: Sequence[Mapping[str, Any]],
    centers: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    center_by_id = {int(center["center_id"]): dict(center) for center in centers}
    center_to_walks: dict[int, list[dict[str, Any]]] = {}
    for walk in walks:
        for center_id in walk.get("center_ids") or []:
            center_to_walks.setdefault(int(center_id), []).append(dict(walk))

    augmented: list[dict[str, Any]] = []
    for movement in movements:
        row = dict(movement)
        center_ids = [int(v) for v in row.get("center_ids") or []]
        row["center_count"] = int(len(center_ids))
        if not center_ids:
            row.update(
                {
                    "movement_type": "transition",
                    "trend_type": "incomplete",
                    "center_relation_summary": "no_center",
                    "center_relations": [],
                    "leave_direction": "none",
                    "walk_ids": [0] if walks and not list(walks[0].get("center_ids") or []) else [],
                    "aggregate_trend_type": "incomplete",
                }
            )
            augmented.append(row)
            continue

        related_walks = [
            walk
            for center_id in center_ids
            for walk in center_to_walks.get(center_id, [])
        ]
        walk_ids = sorted({int(walk["walk_id"]) for walk in related_walks})
        local_centers = [center_by_id[center_id] for center_id in center_ids if center_id in center_by_id]
        effective_centers = [
            center
            for center in local_centers
            if str(center.get("reversal_status") or "") != "failed_pending_reversal"
        ]
        local_relations = [
            {
                "from_center_id": int(effective_centers[pos - 1]["center_id"]),
                "to_center_id": int(effective_centers[pos]["center_id"]),
                "relation": _classify_center_relation(effective_centers[pos - 1], effective_centers[pos]),
            }
            for pos in range(1, len(effective_centers))
        ]
        has_absorbed_failed_reversal = len(effective_centers) != len(local_centers)
        if not local_relations:
            local_trend_type = "sideways"
            local_movement_type = "consolidation"
            relation_summary = "single_center"
        elif all(item["relation"] == RELATION_UP_NON_OVERLAP for item in local_relations):
            local_trend_type = "uptrend"
            local_movement_type = "trend"
            relation_summary = (
                "failed_opposite_reversal_absorbed_uptrend"
                if has_absorbed_failed_reversal
                else "same_direction_up_non_overlap"
            )
        elif all(item["relation"] == RELATION_DOWN_NON_OVERLAP for item in local_relations):
            local_trend_type = "downtrend"
            local_movement_type = "trend"
            relation_summary = (
                "failed_opposite_reversal_absorbed_downtrend"
                if has_absorbed_failed_reversal
                else "same_direction_down_non_overlap"
            )
        else:
            local_trend_type = "sideways"
            local_movement_type = "consolidation"
            relation_summary = "overlap_or_mixed_center_relations"
        movement_segment_indices = set(int(v) for v in row.get("segment_indices") or [])
        movement_rows = [item for item in ordered if int(item["idx"]) in movement_segment_indices]
        row.update(
            {
                "movement_type": local_movement_type,
                "trend_type": local_trend_type,
                "center_relation_summary": relation_summary,
                "center_relations": local_relations,
                "leave_direction": _leave_direction(movement_rows, local_centers[-1] if local_centers else None),
                "walk_ids": walk_ids,
                "aggregate_trend_type": (
                    local_trend_type
                    if local_movement_type == "trend"
                    else (
                    sorted({str(walk.get("trend_type") or "") for walk in related_walks})[0]
                    if len({str(walk.get("trend_type") or "") for walk in related_walks}) == 1
                    else "mixed"
                    )
                ) if related_walks else local_trend_type,
            }
        )
        augmented.append(row)
    return augmented


def _project_walks_to_candidate_l1_segments(
    *,
    walks: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    by_idx = {int(row["idx"]): dict(row) for row in ordered}
    candidates: list[dict[str, Any]] = []
    for walk in walks:
        segment_indices = [int(value) for value in walk.get("segment_indices") or [] if int(value) in by_idx]
        if not segment_indices:
            continue
        start_idx = min(segment_indices)
        end_idx = max(segment_indices)
        rows = [by_idx[idx] for idx in segment_indices]
        first = by_idx[start_idx]
        last = by_idx[end_idx]
        p1 = float(first.get("p1", 0.0))
        p2 = float(last.get("p2", 0.0))
        if p2 > p1:
            direction = "UP"
        elif p2 < p1:
            direction = "DOWN"
        else:
            direction = "FLAT"
        candidates.append(
            {
                "idx": int(len(candidates)),
                "name": f"candidate_l1_{len(candidates) + 1}",
                "source": "l0_walk_projection",
                "source_walk_id": int(walk["walk_id"]),
                "trend_type": str(walk.get("trend_type") or ""),
                "movement_type": str(walk.get("movement_type") or ""),
                "role": str(walk.get("role") or "ordinary"),
                "center_ids": [int(value) for value in walk.get("center_ids") or []],
                "begin_l0_seg_idx": start_idx,
                "end_l0_seg_idx": end_idx,
                "source_l0_segment_indices": segment_indices,
                "begin_idx": int(first.get("begin_idx", start_idx)),
                "end_idx": int(last.get("end_idx", end_idx)),
                "t1": str(first.get("t1") or ""),
                "t2": str(last.get("t2") or ""),
                "p1": p1,
                "p2": p2,
                "high": max(_seg_high(row) for row in rows),
                "low": min(_seg_low(row) for row in rows),
                "dir": direction,
                "is_sure": bool(all(bool(row.get("is_sure", True)) for row in rows)),
            }
        )
    return candidates


def _project_movements_to_refined_candidate_l1_segments(
    *,
    movements: Sequence[Mapping[str, Any]],
    ordered: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    by_idx = {int(row["idx"]): dict(row) for row in ordered}
    candidates: list[dict[str, Any]] = []
    for movement in movements:
        segment_indices = [int(value) for value in movement.get("segment_indices") or [] if int(value) in by_idx]
        if not segment_indices:
            continue
        start_idx = min(segment_indices)
        end_idx = max(segment_indices)
        rows = [by_idx[idx] for idx in segment_indices]
        first = by_idx[start_idx]
        last = by_idx[end_idx]
        p1 = float(first.get("p1", 0.0))
        p2 = float(last.get("p2", 0.0))
        if p2 > p1:
            direction = "UP"
        elif p2 < p1:
            direction = "DOWN"
        else:
            direction = "FLAT"
        candidates.append(
            {
                "idx": int(len(candidates)),
                "name": f"candidate_l1_refined_{len(candidates) + 1}",
                "source": "l0_movement_projection",
                "source_movement_id": int(movement["movement_id"]),
                "trend_type": str(movement.get("trend_type") or ""),
                "aggregate_trend_type": str(movement.get("aggregate_trend_type") or ""),
                "movement_type": str(movement.get("movement_type") or ""),
                "center_ids": [int(value) for value in movement.get("center_ids") or []],
                "walk_ids": [int(value) for value in movement.get("walk_ids") or []],
                "begin_l0_seg_idx": start_idx,
                "end_l0_seg_idx": end_idx,
                "source_l0_segment_indices": segment_indices,
                "begin_idx": int(first.get("begin_idx", start_idx)),
                "end_idx": int(last.get("end_idx", end_idx)),
                "t1": str(first.get("t1") or ""),
                "t2": str(last.get("t2") or ""),
                "p1": p1,
                "p2": p2,
                "high": max(_seg_high(row) for row in rows),
                "low": min(_seg_low(row) for row in rows),
                "dir": direction,
                "is_sure": bool(all(bool(row.get("is_sure", True)) for row in rows)),
            }
        )
    return candidates


def classify_l0_movements(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "",
    upgrade_segment_count: int = 9,
    trend_min_center_count: int = 3,
    recursive_projection_levels: int = 0,
) -> dict[str, Any]:
    ordered = _ordered_segments(source_segments)
    annotations = [_empty_annotation(seg) for seg in ordered]
    centers: list[dict[str, Any]] = []
    movements: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []

    if not ordered:
        payload = {
            "schema_version": "l0_movements_v1",
            "symbol": str(symbol),
            "base_level": str(base_level).upper(),
            "rules": _rules_payload(upgrade_segment_count, trend_min_center_count),
            "segment_count": 0,
            "center_count": 0,
            "movement_count": 0,
            "walk_count": 0,
            "candidate_l1_count": 0,
            "candidate_l1_refined_count": 0,
            "segments": [],
            "centers": [],
            "movements": [],
            "walks": [],
            "candidate_l1_segments": [],
            "candidate_l1_refined_segments": [],
            "events": [],
        }
        if int(recursive_projection_levels or 0) > 0:
            payload["recursive_projection"] = []
        return payload

    cursor = 0
    movement_id = 0
    while cursor < len(ordered):
        candidate = _find_center_candidate(ordered, cursor)
        if candidate is None:
            for pos in range(cursor, len(ordered)):
                annotations[pos].update(
                    {
                        "movement_id": movement_id,
                        "structure_type": STRUCTURE_CONNECTOR,
                        "reason": "no_center_found_tail_connector",
                    }
                )
            movements.append(
                _build_movement(
                    movement_id=movement_id,
                    ordered=ordered,
                    start_pos=cursor,
                    end_pos=len(ordered) - 1,
                    center_ids=[],
                    end_reason="tail_open",
                    is_closed=False,
                )
            )
            break

        movement_start = cursor
        for pos in range(cursor, int(candidate["start_pos"])):
            annotations[pos].update(
                {
                    "movement_id": movement_id,
                    "structure_type": STRUCTURE_CONNECTOR,
                    "reason": "leading_connector_before_first_center",
                }
            )

        center = _make_center(center_id=len(centers), candidate=candidate, movement_id=movement_id)
        centers.append(center)
        current_center_ids = [int(center["center_id"])]
        movement_trend_side: str | None = None
        for pos in range(int(candidate["start_pos"]), int(candidate["end_pos"]) + 1):
            annotations[pos].update(
                {
                    "movement_id": movement_id,
                    "center_id": int(center["center_id"]),
                    "structure_type": STRUCTURE_CENTER,
                    "reason": "initial_three_segment_center_core",
                }
            )
            bsp_type = _third_bsp_type(ordered[pos])
            if bsp_type:
                events.append(_third_bsp_event(ordered[pos], center=center, movement_id=movement_id, bsp_type=bsp_type))

        scan_pos = int(candidate["end_pos"]) + 1
        split_at: int | None = None
        split_side: str | None = None
        pending_opposite_center_ids: list[int] = []
        while scan_pos < len(ordered):
            segment = ordered[scan_pos]
            takeover = _find_external_takeover_candidate(
                ordered,
                scan_pos,
                old_zd=float(center["zd"]),
                old_zg=float(center["zg"]),
            )
            if takeover is not None:
                split_at = int(takeover["start_pos"])
                split_side = str(takeover["side"])
                if split_at <= scan_pos:
                    is_same_direction = movement_trend_side is None or split_side == movement_trend_side
                    is_confirmed_reversal = (
                        movement_trend_side is not None
                        and split_side != movement_trend_side
                        and _has_confirming_external_center(ordered, takeover, side=split_side)
                    )
                    if is_same_direction or not is_confirmed_reversal:
                        reason = (
                            "same_direction_external_center_extends_movement"
                            if is_same_direction
                            else "opposite_external_center_pending_confirmation"
                        )
                        event_type = (
                            "same_direction_external_center_continuation"
                            if is_same_direction
                            else "opposite_external_center_pending"
                        )
                        if is_same_direction:
                            movement_trend_side = split_side
                        next_center = _make_center(
                            center_id=len(centers),
                            candidate=takeover,
                            movement_id=movement_id,
                        )
                        if not is_same_direction:
                            next_center["reversal_status"] = "pending_confirmation"
                        centers.append(next_center)
                        current_center_ids.append(int(next_center["center_id"]))
                        if is_same_direction and pending_opposite_center_ids:
                            for pending_center_id in pending_opposite_center_ids:
                                centers[pending_center_id]["reversal_status"] = "failed_pending_reversal"
                            events.append(
                                {
                                    "event_type": "failed_opposite_reversal_absorbed",
                                    "movement_id": int(movement_id),
                                    "absorbed_center_ids": [int(value) for value in pending_opposite_center_ids],
                                    "resumed_center_id": int(next_center["center_id"]),
                                    "resumed_side": str(split_side),
                                }
                            )
                            pending_opposite_center_ids = []
                        elif not is_same_direction:
                            pending_opposite_center_ids.append(int(next_center["center_id"]))
                        for pos in range(int(takeover["start_pos"]), int(takeover["end_pos"]) + 1):
                            annotations[pos].update(
                                {
                                    "movement_id": movement_id,
                                    "center_id": int(next_center["center_id"]),
                                    "structure_type": STRUCTURE_CENTER,
                                    "reason": reason,
                                }
                            )
                            bsp_type = _third_bsp_type(ordered[pos])
                            if bsp_type:
                                events.append(
                                    _third_bsp_event(
                                        ordered[pos],
                                        center=next_center,
                                        movement_id=movement_id,
                                        bsp_type=bsp_type,
                                    )
                                )
                        events.append(
                            {
                                "event_type": event_type,
                                "movement_id": int(movement_id),
                                "previous_center_id": int(center["center_id"]),
                                "new_center_id": int(next_center["center_id"]),
                                "takeover_start_seg_idx": int(ordered[split_at]["idx"]),
                                "side": str(split_side),
                            }
                        )
                        center = next_center
                        scan_pos = int(takeover["end_pos"]) + 1
                        split_at = None
                        split_side = None
                        continue
                    break

            if _segment_overlaps_interval(segment, zd=float(center["zd"]), zg=float(center["zg"])):
                structure_type, reason = _classify_overlap_segment(segment, center=center)
                annotations[scan_pos].update(
                    {
                        "movement_id": movement_id,
                        "center_id": int(center["center_id"]),
                        "structure_type": structure_type,
                        "reason": reason,
                    }
                )
            else:
                annotations[scan_pos].update(
                    {
                        "movement_id": movement_id,
                        "center_id": int(center["center_id"]),
                        "structure_type": STRUCTURE_CONNECTOR,
                        "reason": "outside_fixed_center_before_external_takeover",
                    }
                )

            center["end_seg_idx"] = int(segment["idx"])
            center["segment_indices"] = [
                int(row["idx"]) for row in ordered[int(candidate["start_pos"]) : scan_pos + 1]
            ]
            center["segment_count"] = int(len(center["segment_indices"]))
            if (
                center["upgrade_trigger_idx"] is None
                and int(center["segment_count"]) >= int(upgrade_segment_count)
            ):
                center["upgrade_trigger_idx"] = int(segment["idx"])
                events.append(
                    {
                        "event_type": "center_upgrade",
                        "movement_id": int(movement_id),
                        "center_id": int(center["center_id"]),
                        "trigger_seg_idx": int(segment["idx"]),
                        "segment_count": int(center["segment_count"]),
                        "threshold": int(upgrade_segment_count),
                    }
                )

            bsp_type = _third_bsp_type(segment)
            if bsp_type:
                events.append(_third_bsp_event(segment, center=center, movement_id=movement_id, bsp_type=bsp_type))
            scan_pos += 1

        if split_at is not None:
            previous_end = max(movement_start, split_at - 1)
            movements.append(
                _build_movement(
                    movement_id=movement_id,
                    ordered=ordered,
                    start_pos=movement_start,
                    end_pos=previous_end,
                    center_ids=current_center_ids,
                    end_reason=f"opposite_external_center_takeover_{split_side}",
                    is_closed=True,
                )
            )
            events.append(
                {
                    "event_type": "external_center_takeover",
                    "movement_id": int(movement_id),
                    "center_id": int(center["center_id"]),
                    "new_movement_id": int(movement_id + 1),
                    "takeover_start_seg_idx": int(ordered[split_at]["idx"]),
                    "side": str(split_side),
                }
            )
            cursor = split_at
            movement_id += 1
            continue

        movements.append(
            _build_movement(
                movement_id=movement_id,
                ordered=ordered,
                start_pos=movement_start,
                end_pos=len(ordered) - 1,
                center_ids=current_center_ids,
                end_reason="tail_open",
                is_closed=False,
            )
        )
        break

    walks = _build_center_walks(
        centers=centers,
        ordered=ordered,
        trend_min_center_count=trend_min_center_count,
    )
    movements = _augment_movements_with_walks(
        movements=movements,
        walks=walks,
        centers=centers,
        ordered=ordered,
    )
    candidate_l1_segments = _project_walks_to_candidate_l1_segments(walks=walks, ordered=ordered)
    candidate_l1_refined_segments = _project_movements_to_refined_candidate_l1_segments(
        movements=movements,
        ordered=ordered,
    )

    payload = {
        "schema_version": "l0_movements_v1",
        "symbol": str(symbol),
        "base_level": str(base_level).upper(),
        "rules": _rules_payload(upgrade_segment_count, trend_min_center_count),
        "segment_count": int(len(annotations)),
        "center_count": int(len(centers)),
        "movement_count": int(len(movements)),
        "walk_count": int(len(walks)),
        "candidate_l1_count": int(len(candidate_l1_segments)),
        "candidate_l1_refined_count": int(len(candidate_l1_refined_segments)),
        "segments": annotations,
        "centers": centers,
        "movements": movements,
        "walks": walks,
        "candidate_l1_segments": candidate_l1_segments,
        "candidate_l1_refined_segments": candidate_l1_refined_segments,
        "events": events,
    }
    if int(recursive_projection_levels or 0) > 0:
        payload["recursive_projection"] = derive_recursive_movement_projection(
            candidate_l1_refined_segments,
            symbol=symbol,
            base_level=base_level,
            start_level_index=1,
            max_levels=int(recursive_projection_levels),
            upgrade_segment_count=upgrade_segment_count,
            trend_min_center_count=trend_min_center_count,
        )
    return payload


def derive_recursive_movement_projection(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "",
    start_level_index: int = 1,
    max_levels: int = 1,
    upgrade_segment_count: int = 9,
    trend_min_center_count: int = 3,
) -> list[dict[str, Any]]:
    """Recursively classify projected candidate segments without replacing production L1/L2.

    The first input is normally ``candidate_l1_refined_segments`` from an L0 payload.
    Each recursive step classifies that candidate level and projects its refined
    movements as the next level's candidate segments.
    """
    remaining = int(max_levels or 0)
    if remaining <= 0:
        return []

    current_segments = [dict(item) for item in source_segments if isinstance(item, Mapping)]
    levels: list[dict[str, Any]] = []
    for offset in range(remaining):
        level_index = int(start_level_index) + offset
        input_level_name = f"L{level_index}_candidate_from_L{level_index - 1}_movements"
        output_level_name = f"L{level_index + 1}_candidate_from_L{level_index}_movements"
        payload = classify_l0_movements(
            current_segments,
            symbol=symbol,
            base_level=input_level_name if not base_level else f"{str(base_level).upper()}::{input_level_name}",
            upgrade_segment_count=upgrade_segment_count,
            trend_min_center_count=trend_min_center_count,
            recursive_projection_levels=0,
        )
        next_segments = [dict(item) for item in payload.get("candidate_l1_refined_segments") or [] if isinstance(item, Mapping)]
        levels.append(
            {
                "level_index": level_index,
                "input_level": input_level_name,
                "output_level": output_level_name,
                "input_segment_count": int(len(current_segments)),
                "center_count": int(payload.get("center_count") or 0),
                "movement_count": int(payload.get("movement_count") or 0),
                "walk_count": int(payload.get("walk_count") or 0),
                "candidate_next_count": int(len(next_segments)),
                "payload": payload,
            }
        )
        if not next_segments:
            break
        current_segments = next_segments
    return levels


def _third_bsp_event(
    segment: Mapping[str, Any],
    *,
    center: Mapping[str, Any],
    movement_id: int,
    bsp_type: str,
) -> dict[str, Any]:
    return {
        "event_type": "third_bsp",
        "movement_id": int(movement_id),
        "center_id": int(center["center_id"]),
        "trigger_seg_idx": int(segment["idx"]),
        "bsp_type": str(bsp_type),
        "meaning": "ends_center_not_movement",
    }


def _rules_payload(upgrade_segment_count: int, trend_min_center_count: int) -> dict[str, Any]:
    return {
        "classification_grain": "segment_and_movement",
        "structure_types": [STRUCTURE_CENTER, STRUCTURE_EXPANSION, STRUCTURE_CONNECTOR],
        "center_rule": "first_three_consecutive_segments_with_common_overlap_define_fixed_zd_zg",
        "movement_close_rule": "same_direction_external_non_overlap_center_extends_movement_opposite_direction_requires_next_same_direction_external_center_confirmation_before_close",
        "connector_ownership": "belongs_to_previous_movement_until_takeover",
        "overlap_new_center_relation": "treat_as_expansion_not_takeover",
        "walk_type_rule": "incomplete_no_center_sideways_single_or_below_threshold_or_overlapping_center_trend_configured_min_centers_same_direction_non_overlap",
        "trend_min_center_count": int(trend_min_center_count),
        "candidate_l1_rule": "project_each_l0_walk_to_one_candidate_l1_segment_sidecar_only",
        "candidate_l1_refined_rule": "project_each_l0_movement_to_one_refined_candidate_l1_segment_sidecar_only",
        "walk_split_rule": "split_walk_when_adjacent_center_relation_direction_changes_reuse_pivot_center",
        "walk_head_rule": "trend_first_center_evolves_for_three_or_more_segments_records_sideways_head",
        "walk_tail_rule": "trend_final_center_evolves_for_three_or_more_segments_records_sideways_tail",
        "center_relation_rule": "next_zd_gt_previous_zg_up_next_zg_lt_previous_zd_down_otherwise_overlap_or_expansion",
        "third_bsp_rule": "third_buy_sell_end_center_not_movement",
        "upgrade_rule": "center_evolution_segment_count_gte_threshold_records_event_only",
        "upgrade_segment_count": int(upgrade_segment_count),
    }


__all__ = [
    "analyze_l0_preliminary_trend_complexity",
    "classify_l0_movements",
    "derive_recursive_movement_projection",
    "detect_l0_centers",
    "classify_l0_trends_from_centers",
    "split_l0_preliminary_overlap_complex_trends",
    "refine_l0_preliminary_trends_with_monotonic_main_flow",
    "refine_l0_preliminary_trends_with_frozen_parent_main_flow",
]
