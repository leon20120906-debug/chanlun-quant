from __future__ import annotations

from bisect import bisect_left
from typing import Any, Callable, Mapping, Sequence

from .l0_same_level_partition_solver import (
    PartitionRuleProfile,
    solve_partition_window,
)
from .fixed_core_member_continuity import fixed_core_pair_facts, fixed_core_pair_envelope
from .role_interval_index import fixed_interval_role_relations

STRUCTURE_CENTER = "center"
STRUCTURE_EXPANSION = "expansion"
STRUCTURE_CONNECTOR = "connector"
RELATION_UP_NON_OVERLAP = "up_non_overlap"
RELATION_DOWN_NON_OVERLAP = "down_non_overlap"
RELATION_OVERLAP_OR_EXPANSION = "overlap_or_expansion"
from .l0_extreme_seg_guard import (
    INITIAL_EXTREME_OVERLAP_FAILURE, INITIAL_EXTREME_OVERLAP_POLICY,
    initial_extreme_segment_witnesses,
)

NON_EXTREME_FRONT_MEMBERS_OMITTED = "non_extreme_front_members_omitted"
NON_EXTREME_FRONT_MEMBERS_POLICY = (
    "confirmed_non_extreme_connector_tail_pair_must_remain_in_earlier_fixed_core"
)

L0_V2_HARD_STRUCTURE_ISSUES = frozenset(
    {
        "center_segment_count_gte_9",
        "entry_contains_complete_center",
        "inter_center_connector_contains_complete_center",
        "terminal_leave_contains_complete_center",
        "center_dd_gg_overlap",
        NON_EXTREME_FRONT_MEMBERS_OMITTED,
        INITIAL_EXTREME_OVERLAP_FAILURE,
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
        "illegal_segment_count",
    }
)
V2_STRUCTURE_POLICY_LEGACY = "legacy"
V2_STRUCTURE_POLICY_VER9 = "ver9"
V2_STRUCTURE_POLICIES = frozenset(
    {V2_STRUCTURE_POLICY_LEGACY, V2_STRUCTURE_POLICY_VER9}
)


def _validate_v2_structure_policy(policy: str) -> str:
    value = str(policy).strip().lower()
    if value not in V2_STRUCTURE_POLICIES:
        raise ValueError(
            f"invalid V2 structure policy {policy!r}; "
            f"expected one of {sorted(V2_STRUCTURE_POLICIES)!r}"
        )
    return value


def _v2_later_chain_contains_ddgg_pairs(
    conflict_pairs: Sequence[
        tuple[Mapping[str, Any], Mapping[str, Any]]
    ],
    later_centers: Sequence[Mapping[str, Any]],
) -> bool:
    """Return whether one later role chain contains every full DD/GG pair.

    V9 absorption is pair-based: both sides of one overlapping pair must be
    contained by the same later center member set.  The same later set may
    therefore explain both sides; matching each side with ``pop`` would turn
    a complete containment proof into a false negative.
    """
    later_member_sets: list[set[int]] = []
    for center in later_centers:
        try:
            member_set = {
                int(value) for value in center.get("member_relative_offsets") or []
            }
        except (TypeError, ValueError):
            return False
        if member_set:
            later_member_sets.append(member_set)
    if not later_member_sets or not conflict_pairs:
        return False
    for left, right in conflict_pairs:
        try:
            required = {
                int(value)
                for value in [
                    *(left.get("member_relative_offsets") or []),
                    *(right.get("member_relative_offsets") or []),
                ]
            }
        except (TypeError, ValueError):
            return False
        if not required or not any(
            later_set.issuperset(required) for later_set in later_member_sets
        ):
            return False
    return True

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


def _v33_non_extreme_front_pair_facts(
    rows: Sequence[Mapping[str, Any]],
    *,
    walk_direction: str,
    connector_start: int,
    selected_core_start: int,
) -> dict[str, Any] | None:
    """Return the local confirmed front-pair/extreme comparison for V33.

    This helper deliberately knows nothing about centers or alternative role
    chains.  The caller separately proves that the earlier three-row core is
    geometrically valid and its fixed-zone extension covers the selected
    core.  ``None`` means the pair must remain open (missing entry, malformed
    direction, or any unconfirmed pair/current-core atom).
    """
    direction = str(walk_direction).lower()
    if direction not in {"up", "down"}:
        return None
    start = int(connector_start)
    selected_start = int(selected_core_start)
    earlier_start = selected_start - 2
    front_end = selected_start - 1
    formation_end = selected_start + 2
    if (
        start < 0
        or earlier_start <= start
        or formation_end >= len(rows)
    ):
        return None
    if any(
        rows[offset].get("is_sure") is False
        for offset in range(earlier_start, formation_end + 1)
    ):
        return None

    def row_direction(row: Mapping[str, Any]) -> str:
        raw = str(row.get("direction") or row.get("dir") or "").lower()
        if raw in {"up", "down"}:
            return raw
        first = float(row["p1"])
        second = float(row["p2"])
        return "up" if second > first else "down" if second < first else ""

    prior_offsets = [
        offset
        for offset in range(start, earlier_start)
        if row_direction(rows[offset]) == direction
    ]
    if not prior_offsets:
        return None
    prior_prices = [float(rows[offset]["p2"]) for offset in prior_offsets]
    terminal = float(rows[front_end]["p2"])
    previous_extreme = max(prior_prices) if direction == "up" else min(prior_prices)
    creates_new_extreme = (
        terminal > previous_extreme
        if direction == "up"
        else terminal < previous_extreme
    )
    return {
        "connector_start_relative_offset": start,
        "earlier_core_start_relative_offset": earlier_start,
        "front_pair_end_relative_offset": front_end,
        "formation_end_relative_offset": formation_end,
        "prior_same_direction_relative_offsets": prior_offsets,
        "walk_direction": direction,
        "front_pair_terminal_p2": terminal,
        "previous_directional_p2_extreme": float(previous_extreme),
        "front_pair_creates_new_extreme": bool(creates_new_extreme),
        "equal_extreme_counts_as_non_extreme": True,
        "source_atoms_confirmed": True,
        "requires_front_member_preservation": not creates_new_extreme,
    }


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


def _next_nonoverlapping_core_index(
    ordered: Sequence[Mapping[str, Any]],
    start: int,
    *,
    zd: float,
    zg: float,
    core_segment_count: int,
) -> int | None:
    window = max(3, int(core_segment_count))
    for index in range(max(0, int(start)), len(ordered) - window + 1):
        bounds = _overlap_bounds(ordered[index : index + window])
        if bounds is None:
            continue
        next_zd, next_zg = float(bounds[0]), float(bounds[1])
        if next_zd >= next_zg:
            continue
        if next_zg < float(zd) or next_zd > float(zg):
            return int(index)
    return None


def _segment_is_one_way_leave(segment: Mapping[str, Any], *, zd: float, zg: float) -> bool:
    end = float(segment.get("p2", _seg_low(segment)))
    return end < float(zd) or end > float(zg)


def _returns_to_center_before(
    ordered: Sequence[Mapping[str, Any]],
    start: int,
    limit: int,
    *,
    zd: float,
    zg: float,
) -> bool:
    for index in range(max(0, int(start)), min(int(limit), len(ordered))):
        if _segment_overlaps_interval(ordered[index], zd=float(zd), zg=float(zg)):
            return True
    return False


def _should_stop_center_extension(
    ordered: Sequence[Mapping[str, Any]],
    start: int,
    *,
    zd: float,
    zg: float,
    core_segment_count: int,
) -> bool:
    """Stop extension when a row starts the connector to another center."""
    if start < 0 or start >= len(ordered):
        return True
    if any(
        str(item.get("source") or "") == "recursive_same_level_confirmed_walk"
        or str(item.get("source_level") or "") in {"L0", "L1", "L2", "L3"}
        for item in ordered
    ):
        return not _segment_overlaps_interval(ordered[start], zd=float(zd), zg=float(zg))
    row = ordered[start]
    next_core = _next_nonoverlapping_core_index(
        ordered,
        start,
        zd=float(zd),
        zg=float(zg),
        core_segment_count=core_segment_count,
    )
    if next_core is None:
        return not _segment_overlaps_interval(row, zd=float(zd), zg=float(zg))
    if start >= next_core:
        return True
    if not _segment_overlaps_interval(row, zd=float(zd), zg=float(zg)):
        return True
    if _segment_is_one_way_leave(row, zd=float(zd), zg=float(zg)) and not _returns_to_center_before(
        ordered,
        start + 1,
        next_core,
        zd=float(zd),
        zg=float(zg),
    ):
        return True
    return False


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


def _find_detector_independent_candidate(
    ordered: Sequence[Mapping[str, Any]],
    start_pos: int,
    *,
    center: Mapping[str, Any],
    core_segment_count: int,
) -> dict[str, Any] | None:
    """Find the first core wholly outside the previous fixed center interval.

    A sliding window beginning with a connector can itself have a common
    overlap.  It is not an independent center: the connector's price range is
    deliberately ignored when deciding whether the next center overlaps the
    previous one.  Requiring every core row to be on the same external side
    prevents that window from absorbing the connector into the previous
    center.
    """
    old_zd = float(center["zd"])
    old_zg = float(center["zg"])
    count = max(3, int(core_segment_count))
    for pos in range(max(0, int(start_pos)), len(ordered) - count + 1):
        candidate = _center_candidate_at(ordered, pos, core_segment_count=count)
        if candidate is None:
            continue
        relation = _classify_center_relation(center, candidate)
        if relation == RELATION_UP_NON_OVERLAP:
            side = "up"
        elif relation == RELATION_DOWN_NON_OVERLAP:
            side = "down"
        else:
            continue
        if all(
            _segment_external_side(row, zd=old_zd, zg=old_zg) == side
            for row in ordered[pos : int(candidate["end_pos"]) + 1]
        ):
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

def _detect_complete_walk_internal_centers(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Describe centers inside one complete contiguous odd-length walk.

    This is an audit-only helper.  It deliberately emits relative offsets and
    center price facts rather than source segment ids, so callers can compare
    a local structural explanation without feeding manual labels or a case
    identity back into production partitioning.

    A complete walk reserves its last segment as the terminal leave.  A
    center starts at the first three-segment overlap after at least one entry
    connector whose first segment direction is opposite to the walk's first
    segment.  Extensions touch the fixed core ``[ZD, ZG]``; a connector before
    a later independent core is never included in either center envelope.
    """
    raw_rows = [dict(row) for row in rows]
    for fallback_offset, row in enumerate(raw_rows):
        if row.get("idx") is None:
            row["idx"] = int(fallback_offset + 1)
    # The shared extension stop helper has a production-specific provenance
    # branch.  This audit detector must be invariant to such metadata, so it
    # deliberately passes only local segment structure into every geometry
    # operation below.
    structural_rows = [
        {
            key: row[key]
            for key in (
                "idx",
                "p1",
                "p2",
                "high",
                "low",
                "dir",
                "direction",
            )
            if key in row
        }
        for row in raw_rows
    ]
    ordered = _ordered_segments(structural_rows)
    count = int(len(ordered))
    relative_offsets = list(range(count))
    result: dict[str, Any] = {
        "schema_version": "l0_complete_walk_internal_centers_v1",
        "valid": False,
        "reason": None,
        "segment_count": count,
        "relative_offsets": relative_offsets,
        "direction": None,
        "walk_direction": None,
        "segment_roles": [],
        "centers": [],
        "connector_relative_offsets": [],
        "leave_relative_offsets": [],
        "terminal_leave_relative_offsets": [],
        "candidate_selection": {
            "strategy": "complete_candidate_role_order_score_v2",
            "candidates": [],
            "selected_relative_start": None,
        },
        "rules": {
            "candidate": "complete_contiguous_odd_walk_at_least_five_segments",
            "first_core": "first_three_segment_overlap_after_entry_connector_with_opposite_direction",
            "extension": "each_pre_terminal_segment_must_touch_fixed_core_zd_zg",
            "terminal_leave": "last_segment_is_reserved_as_leave",
            "connector_envelope": "entry_and_inter_center_connectors_are_excluded_from_dd_gg",
            "output": "relative_offsets_and_explicit_center_price_facts_only",
        },
    }

    if count < 5:
        result["reason"] = "walk_segment_count_lt_5"
    elif count % 2 == 0:
        result["reason"] = "walk_segment_count_even"
    elif len({int(row["idx"]) for row in ordered}) != count:
        result["reason"] = "walk_segment_indices_duplicate"
    elif any(
        right != left + 1
        for left, right in zip(
            (int(row["idx"]) for row in ordered),
            (int(row["idx"]) for row in ordered[1:]),
        )
    ):
        result["reason"] = "walk_segment_indices_not_contiguous"
    if result["reason"] is not None:
        return result

    def direction_of(row: Mapping[str, Any]) -> str | None:
        raw = str(row.get("dir") or row.get("direction") or "").strip().lower()
        if raw in {"up", "down"}:
            return raw
        try:
            p1 = float(row.get("p1"))
            p2 = float(row.get("p2"))
        except (TypeError, ValueError):
            return None
        if p2 > p1:
            return "up"
        if p2 < p1:
            return "down"
        return None

    walk_direction = direction_of(ordered[0])
    result["direction"] = walk_direction
    result["walk_direction"] = walk_direction
    if walk_direction is None:
        result["reason"] = "walk_first_segment_direction_unavailable"
        return result
    required_core_direction = "down" if walk_direction == "up" else "up"

    def is_strictly_separate(
        candidate: Mapping[str, Any],
        previous_bounds: tuple[float, float] | None,
    ) -> bool:
        if previous_bounds is None:
            return True
        return float(candidate["zg"]) < float(previous_bounds[0]) or float(candidate["zd"]) > float(previous_bounds[1])

    def find_core(
        start: int,
        previous_bounds: tuple[float, float] | None = None,
        *,
        require_direction: bool,
    ) -> dict[str, Any] | None:
        # The final segment is reserved for terminal leave, so a core may
        # start no later than the third-to-last relative offset.
        for position in range(max(1, int(start)), count - 3):
            candidate = _center_candidate_at(ordered, position, core_segment_count=3)
            if candidate is None or not is_strictly_separate(candidate, previous_bounds):
                continue
            if require_direction and direction_of(ordered[position]) != required_core_direction:
                continue
            candidate = dict(candidate)
            candidate["relative_start"] = int(position)
            candidate["relative_end"] = int(position + 2)
            return candidate
        return None

    centers: list[dict[str, Any]] = []
    cursor = 1
    previous_bounds: tuple[float, float] | None = None
    while cursor <= count - 4:
        candidate = find_core(
            cursor,
            previous_bounds,
            require_direction=True,
        )
        if candidate is None:
            break

        core_start = int(candidate["relative_start"])
        core_end = int(candidate["relative_end"])
        zd, zg = float(candidate["zd"]), float(candidate["zg"])
        next_any = find_core(
            core_end + 1,
            (zd, zg),
            require_direction=False,
        )
        next_required = find_core(
            core_end + 1,
            (zd, zg),
            require_direction=True,
        )
        extension_offsets: list[int] = []
        scan_position = core_end + 1
        while scan_position < count - 1:
            # The independent core begins after connector rows.  Do not let
            # those bridge rows enter the preceding center's envelope.
            if next_any is not None and scan_position >= int(next_any["relative_start"]):
                break
            row = ordered[scan_position]
            if not _segment_overlaps_interval(row, zd=zd, zg=zg):
                break
            if _should_stop_center_extension(
                ordered,
                scan_position,
                zd=zd,
                zg=zg,
                core_segment_count=3,
            ):
                break
            extension_offsets.append(int(scan_position))
            scan_position += 1

        member_offsets = list(range(core_start, core_end + 1)) + extension_offsets
        member_rows = [ordered[offset] for offset in member_offsets]
        center_id = len(centers)
        centers.append(
            {
                "center_id": int(center_id),
                "core_relative_offsets": list(range(core_start, core_end + 1)),
                "extension_relative_offsets": list(extension_offsets),
                "member_relative_offsets": list(member_offsets),
                "zd": float(zd),
                "zg": float(zg),
                "dd": float(min(_seg_low(row) for row in member_rows)),
                "gg": float(max(_seg_high(row) for row in member_rows)),
                "member_count": int(len(member_offsets)),
                "fixed_zd_zg": [float(zd), float(zg)],
                "member_dd_gg": [
                    float(min(_seg_low(row) for row in member_rows)),
                    float(max(_seg_high(row) for row in member_rows)),
                ],
            }
        )
        previous_bounds = (zd, zg)
        cursor = int(scan_position)

        # If the next independent core is not the immediate cursor, the next
        # loop will keep those rows as connectors.  A wrong-direction core is
        # likewise a leave tail rather than a false center.
        if next_required is None and next_any is None:
            break

    if not centers:
        result["reason"] = "no_opposite_direction_three_segment_core"
        return result

    role_rows = [
        {"relative_offset": int(offset), "role": "leave", "center_id": None}
        for offset in relative_offsets
    ]
    first_core_start = int(centers[0]["core_relative_offsets"][0])
    for offset in range(first_core_start):
        role_rows[offset].update(role="connector")
    for center in centers:
        center_id = int(center["center_id"])
        for offset in center["core_relative_offsets"]:
            role_rows[int(offset)].update(role="center_member", center_id=center_id)
        for offset in center["extension_relative_offsets"]:
            role_rows[int(offset)].update(role="center_extension", center_id=center_id)
    for previous, current in zip(centers, centers[1:]):
        previous_end = int(previous["member_relative_offsets"][-1])
        current_start = int(current["core_relative_offsets"][0])
        for offset in range(previous_end + 1, current_start):
            role_rows[offset].update(role="connector")

    connector_offsets = [
        int(row["relative_offset"])
        for row in role_rows
        if row["role"] == "connector"
    ]
    leave_offsets = [
        int(row["relative_offset"])
        for row in role_rows
        if row["role"] == "leave"
    ]
    last_center_end = int(centers[-1]["member_relative_offsets"][-1])
    terminal_leave_offsets = list(range(last_center_end + 1, count))
    result.update(
        {
            "valid": True,
            "segment_roles": role_rows,
            "centers": centers,
            "connector_relative_offsets": connector_offsets,
            "leave_relative_offsets": leave_offsets,
            "terminal_leave_relative_offsets": terminal_leave_offsets,
        }
    )
    return result

def _detect_complete_walk_internal_centers_v2(
    rows: Sequence[Mapping[str, Any]],
    *,
    policy: str = V2_STRUCTURE_POLICY_LEGACY,
    protect_terminal_complete_center: bool = False,
    preserve_non_extreme_front_members: bool = False,
    interpretation_validator: (
        Callable[[Sequence[Mapping[str, Any]]], Sequence[str]] | None
    ) = None,
    _open_role_observation: bool = False,
) -> dict[str, Any]:
    """Parse roles in one complete L0 walk without using provenance labels.

    The production rule is deliberately narrower than the sliding-window
    center detector used by the historical audit.  A complete walk is an
    alternating, contiguous odd-length sequence.  Its internal center, when
    present, starts at a three-segment core whose first segment reverses the
    walk direction.  Subsequent center members are accepted in *pairs* only;
    a connector to another independent core is kept outside both centers and
    the terminal tail is a leave.

    ``preserve_non_extreme_front_members`` is the default ver9/
    legacy-compatible V33 gate.  A confirmed connector-tail pair that did not
    extend the walk-direction extreme cannot be discarded by shifting the
    core right when the preceding three-row core and its fixed-zone pair
    extension absorb the selected center.  Explicit strict and ver8 callers
    leave this switch disabled.

    ``centers=[]`` is a meaningful result: an otherwise valid walk can be a
    connector-only walk.  Callers must therefore distinguish this result from
    an unavailable/invalid parse instead of replacing it with a generic center
    scan.  All output is derived from a local copy so the parser cannot alter
    the source segment payload.
    """
    policy = _validate_v2_structure_policy(policy)
    if _open_role_observation and policy != V2_STRUCTURE_POLICY_VER9:
        raise ValueError("open role observations require the ver9 role policy")
    structural_rows: list[dict[str, Any]] = []
    for fallback_offset, raw in enumerate(rows):
        row = dict(raw)
        if row.get("idx") is None:
            row["idx"] = int(fallback_offset + 1)
        structural_rows.append(row)
    # structural_rows are already detached dictionaries with an assigned idx.
    # Normalize/sort in place instead of copying every detached row again.
    for row in structural_rows:
        row["idx"] = int(row["idx"])
    structural_rows.sort(key=lambda row: row["idx"])
    ordered = structural_rows
    count = int(len(ordered))
    relative_offsets = list(range(count))
    result: dict[str, Any] = {
        "schema_version": "l0_complete_walk_internal_centers_v2",
        "valid": False,
        "reason": None,
        "segment_count": count,
        "relative_offsets": relative_offsets,
        "direction": None,
        "walk_direction": None,
        "segment_roles": [],
        "centers": [],
        "connector_relative_offsets": [],
        "leave_relative_offsets": [],
        "terminal_leave_relative_offsets": [],
        "protected_structure_violations": [],
        "protected_max_member_extension_count": 0,
        "protected_max_independent_center_count": 0,
        "rules": {
            "walk": "contiguous_odd_at_least_three_segments_no_upper_bound",
            "core": "first_three_overlapping_segments_reversing_walk_direction",
            "core_selection": (
                "earliest_complete_hard_clean_role_interpretation_across_all_admissible_cores"
                if policy == V2_STRUCTURE_POLICY_VER9
                else "complete_candidate_role_order_score"
            ),
            "extension": (
                "maximal_consecutive_pairs_touching_fixed_core_before_successor_core"
                if policy == V2_STRUCTURE_POLICY_VER9
                else "only_consecutive_pairs_touching_fixed_core_zd_zg"
            ),
            "connector": (
                "entry_and_inter_center_connectors_cannot_contain_complete_centers;"
                "terminal_leave_cannot_contain_nine_members"
                if policy == V2_STRUCTURE_POLICY_VER9
                else "prefix_and_inter_center_segments_excluded_from_center_members"
            ),
            "leave": (
                "unconsumed_terminal_tail_after_last_center_cannot_hide_a_complete_center"
                if policy == V2_STRUCTURE_POLICY_VER9
                and protect_terminal_complete_center
                else "unconsumed_terminal_tail_after_last_center_cannot_hide_a_nine_member_center"
                if policy == V2_STRUCTURE_POLICY_VER9
                else "unconsumed_terminal_tail_after_last_center"
            ),
            "zero_center": "valid_walk_with_no_qualified_core_returns_explicit_empty_centers",
            "non_extreme_front_members": (
                NON_EXTREME_FRONT_MEMBERS_POLICY
                if policy == V2_STRUCTURE_POLICY_VER9
                and preserve_non_extreme_front_members
                else "not_applied"
            ),
        },
    }

    if count < 3:
        result["reason"] = "walk_segment_count_lt_3"
        return result
    if _open_role_observation:
        # Only an observation used to withhold a premature completion.  It is
        # never a complete-walk candidate or a formal projection source.
        result["evidence_scope"] = "open_role_observation_only"
        result["formal_eligible"] = False
    if count % 2 == 0 and not _open_role_observation:
        result["reason"] = "walk_segment_count_even"
        return result
    indices = [int(row["idx"]) for row in ordered]
    if len(set(indices)) != count:
        result["reason"] = "walk_segment_indices_duplicate"
        return result
    if any(right != left + 1 for left, right in zip(indices, indices[1:])):
        result["reason"] = "walk_segment_indices_not_contiguous"
        return result

    def direction_of(row: Mapping[str, Any]) -> str | None:
        raw_direction = str(row.get("dir") or row.get("direction") or "").strip().lower()
        if raw_direction in {"up", "down"}:
            return raw_direction
        try:
            first = float(row.get("p1"))
            second = float(row.get("p2"))
        except (TypeError, ValueError):
            return None
        if second > first:
            return "up"
        if second < first:
            return "down"
        return None

    walk_direction = direction_of(ordered[0])
    result["direction"] = walk_direction
    result["walk_direction"] = walk_direction
    if walk_direction is None:
        result["reason"] = "walk_first_segment_direction_unavailable"
        return result
    reverse_direction = "down" if walk_direction == "up" else "up"
    row_directions = [direction_of(row) for row in ordered]
    row_lows = [_seg_low(row) for row in ordered]
    row_highs = [_seg_high(row) for row in ordered]

    def candidate_at(position: int) -> dict[str, Any] | None:
        if position < 1 or position > count - (3 if _open_role_observation else 4):
            return None
        if row_directions[position] != reverse_direction:
            return None
        zd = max(row_lows[position : position + 3])
        zg = min(row_highs[position : position + 3])
        if zd > zg:
            return None
        return {
            "relative_start": int(position),
            "relative_end": int(position + 2),
            "zd": float(zd),
            "zg": float(zg),
            "width": float(max(0.0, zg - zd)),
            "walk_direction": str(walk_direction),
        }

    def contained_nine_member_witness(
        span_start: int,
        span_end: int,
    ) -> list[int] | None:
        """Return a nine-member center wholly contained in one non-center span.

        Each span is treated as its own odd complete walk: its first segment is
        entry, a reverse-direction three-segment core establishes the fixed
        overlap, the following three consecutive pairs touch that interval,
        and at least one terminal segment remains after the nine members.  The
        span may contain ordinary three-segment overlap; only this complete
        local nine-member structure triggers upgrade.
        """
        start = max(0, int(span_start))
        end = min(count - 1, int(span_end))
        if end - start + 1 < 11:
            return None
        span_direction = row_directions[start]
        if span_direction is None:
            return None
        reverse_span_direction = "down" if span_direction == "up" else "up"
        witness_starts = nine_witness_starts_by_direction[reverse_span_direction]
        witness_position = bisect_left(witness_starts, start + 1)
        if (
            witness_position < len(witness_starts)
            and witness_starts[witness_position] <= end - 9
        ):
            core_start = int(witness_starts[witness_position])
            return list(range(core_start, core_start + 9))
        return None

    def strictly_separate(
        candidate: Mapping[str, Any],
        previous_bounds: tuple[float, float] | None,
    ) -> bool:
        if previous_bounds is None:
            return True
        return bool(
            float(candidate["zg"]) < float(previous_bounds[0])
            or float(candidate["zd"]) > float(previous_bounds[1])
        )

    def next_candidate(
        start_position: int,
        previous_bounds: tuple[float, float] | None,
    ) -> dict[str, Any] | None:
        candidate_index = first_strictly_separate_candidate_index(
            start_position,
            previous_bounds,
        )
        return candidates[candidate_index] if candidate_index is not None else None

    def paired_extension_end(candidate: Mapping[str, Any]) -> int:
        """Return the last consumed extension offset, or core end on none."""
        core_end = int(candidate["relative_end"])
        scan = core_end + 1
        last = core_end
        zd, zg = float(candidate["zd"]), float(candidate["zg"])
        member_dd = min(row_lows[core_end - 2 : core_end + 1])
        member_gg = max(row_highs[core_end - 2 : core_end + 1])
        pair_facts: list[dict[str, Any]] = []
        # The candidate list is populated below, before this helper is called,
        # so this closure intentionally reads the complete set.  V9 consumes
        # every consecutive touching pair before assigning the remainder to
        # a connector.  A later independent core only caps ownership at the
        # row before that core; it cannot reserve an otherwise valid touching
        # pair as a three-row connector.  Legacy callers retain the historical
        # three-row reservation.
        extension_limit = count - (1 if _open_role_observation else 2)
        independent_index = first_external_candidate_index(core_end + 1, zd, zg)
        if independent_index is not None:
            next_independent_start = int(
                candidates[independent_index]["relative_start"]
            )
            if policy == V2_STRUCTURE_POLICY_VER9:
                extension_limit = int(next_independent_start - 1)
            else:
                bridge_length = int(next_independent_start - core_end - 1)
                if bridge_length >= 3:
                    extension_limit = int(next_independent_start - 4)
        # The final segment remains a leave.  A pair cannot cross a later
        # independent core.  The independent-core scan happens *after* this
        # pair pass; a pair that still touches the fixed core is an extension,
        # not a second center candidate with overlapping role ownership.
        while scan + 1 < count - (0 if _open_role_observation else 1) and scan + 1 <= extension_limit:
            facts = fixed_core_pair_facts(
                ordered[scan], ordered[scan + 1],
                zd=zd, zg=zg,
                member_dd=member_dd, member_gg=member_gg,
                walk_direction=walk_direction,
                allow_failed_breakout_return=bool(
                    policy == V2_STRUCTURE_POLICY_VER9
                    and preserve_non_extreme_front_members
                ),
            )
            if not facts["accepted"]:
                break
            pair_facts.append({
                **facts,
                "relative_offsets": [int(scan), int(scan + 1)],
            })
            member_dd = float(facts["post_pair_member_dd"])
            member_gg = float(facts["post_pair_member_gg"])
            last = scan + 1
            scan += 2
        if isinstance(candidate, dict):
            candidate["extension_pair_facts"] = pair_facts
        return int(last)

    # Find all geometrically qualified cores first.  V9 later searches the
    # earliest hard-clean role chain and may shift a core within the same
    # overlap cluster; legacy callers retain the historical whole-candidate
    # role scoring below.
    candidates = [
        candidate
        for position in range(1, count - (2 if _open_role_observation else 3))
        if (candidate := candidate_at(position)) is not None
    ]
    # A complete local nine-member witness depends only on its core start.
    # Index those starts by core direction so every connector/leave span query
    # becomes a binary search instead of rebuilding the same bounds.
    nine_witness_starts_by_direction: dict[str, list[int]] = {
        "up": [],
        "down": [],
    }
    for core_start in range(1, max(1, count - 8)):
        core_direction = row_directions[core_start]
        if core_direction not in nine_witness_starts_by_direction:
            continue
        zd = max(row_lows[core_start : core_start + 3])
        zg = min(row_highs[core_start : core_start + 3])
        if zd > zg:
            continue
        member_dd = min(row_lows[core_start : core_start + 3])
        member_gg = max(row_highs[core_start : core_start + 3])
        accepted = True
        for pair_start in range(core_start + 3, core_start + 9, 2):
            pair = fixed_core_pair_envelope(
                ordered[pair_start], ordered[pair_start + 1],
                zd=zd, zg=zg,
                member_dd=member_dd, member_gg=member_gg,
                walk_direction=(
                    "down" if str(core_direction) == "up" else "up"
                ),
                allow_failed_breakout_return=bool(
                    policy == V2_STRUCTURE_POLICY_VER9
                    and preserve_non_extreme_front_members
                ),
            )
            if pair is None:
                accepted = False
                break
            member_dd, member_gg = pair
        if accepted:
            nine_witness_starts_by_direction[str(core_direction)].append(core_start)

    if not candidates:
        role_rows = [
            {"relative_offset": int(offset), "role": "connector", "center_id": None}
            for offset in relative_offsets
        ]
        non_center_witness = (
            contained_nine_member_witness(0, count - 1)
            if policy == V2_STRUCTURE_POLICY_VER9
            else None
        )
        protected_violations = (
            ["center_segment_count_gte_9"] if non_center_witness else []
        )
        result.update(
            {
                "valid": True,
                "reason": "no_opposite_direction_three_segment_core",
                "segment_roles": role_rows,
                "connector_relative_offsets": list(relative_offsets),
                "protected_structure_violations": protected_violations,
                "protected_max_member_extension_count": (
                    9 if non_center_witness else 0
                ),
                **(
                    {"non_center_nine_member_witnesses": (
                    [
                        {
                            "span_type": "connector_only_walk",
                            "span_relative_offsets": list(relative_offsets),
                            "member_relative_offsets": list(non_center_witness),
                        }
                    ]
                    if non_center_witness
                    else []
                    )}
                    if policy == V2_STRUCTURE_POLICY_VER9
                    else {}
                ),
            }
        )
        return result

    candidate_starts = [int(candidate["relative_start"]) for candidate in candidates]
    candidate_count = len(candidates)
    use_indexed_search = candidate_count >= 16
    tree_size = 1
    while use_indexed_search and tree_size < candidate_count:
        tree_size *= 2

    def build_first_match_tree(
        minimum_values: Sequence[float],
        maximum_values: Sequence[float],
    ) -> tuple[list[float], list[float]]:
        minimum_tree = [float("inf")] * (tree_size * 2)
        maximum_tree = [float("-inf")] * (tree_size * 2)
        for index, (minimum_value, maximum_value) in enumerate(
            zip(minimum_values, maximum_values)
        ):
            minimum_tree[tree_size + index] = float(minimum_value)
            maximum_tree[tree_size + index] = float(maximum_value)
        for node in range(tree_size - 1, 0, -1):
            minimum_tree[node] = min(
                minimum_tree[node * 2], minimum_tree[node * 2 + 1]
            )
            maximum_tree[node] = max(
                maximum_tree[node * 2], maximum_tree[node * 2 + 1]
            )
        return minimum_tree, maximum_tree

    if use_indexed_search:
        fixed_min_tree, fixed_max_tree = build_first_match_tree(
            [float(candidate["zg"]) for candidate in candidates],
            [float(candidate["zd"]) for candidate in candidates],
        )
        first_segment_min_tree, first_segment_max_tree = build_first_match_tree(
            [row_highs[start] for start in candidate_starts],
            [row_lows[start] for start in candidate_starts],
        )
    else:
        fixed_min_tree, fixed_max_tree = [], []
        first_segment_min_tree, first_segment_max_tree = [], []

    def first_match_index(
        start_index: int,
        lower: float,
        upper: float,
        minimum_tree: Sequence[float],
        maximum_tree: Sequence[float],
    ) -> int | None:
        """Return the first suffix item below/above an open price interval."""
        start = max(0, int(start_index))
        if start >= candidate_count:
            return None
        lower_value = float(lower)
        upper_value = float(upper)

        def matches(node: int) -> bool:
            return bool(
                float(minimum_tree[node]) < lower_value
                or float(maximum_tree[node]) > upper_value
            )

        # Decompose [start, candidate_count) into tree nodes in source order,
        # then descend only the first node that can contain a match.  This is
        # the same left-first search as the recursive form without allocating
        # a nested search frame for every tree level and pruned sibling.
        left = tree_size + start
        right = tree_size + candidate_count
        left_nodes: list[int] = []
        right_nodes: list[int] = []
        while left < right:
            if left & 1:
                left_nodes.append(left)
                left += 1
            if right & 1:
                right -= 1
                right_nodes.append(right)
            left //= 2
            right //= 2
        for ordered_nodes in (left_nodes, reversed(right_nodes)):
            for node in ordered_nodes:
                if not matches(node):
                    continue
                while node < tree_size:
                    child = node * 2
                    node = child if matches(child) else child + 1
                result_index = node - tree_size
                return result_index if result_index < candidate_count else None
        return None

    def first_strictly_separate_candidate_index(
        start_position: int,
        previous_bounds: tuple[float, float] | None,
    ) -> int | None:
        start_index = bisect_left(
            candidate_starts,
            max(1, int(start_position)),
        )
        if previous_bounds is None:
            return start_index if start_index < candidate_count else None
        if not use_indexed_search:
            for candidate_index in range(start_index, candidate_count):
                if strictly_separate(candidates[candidate_index], previous_bounds):
                    return candidate_index
            return None
        return first_match_index(
            start_index,
            float(previous_bounds[0]),
            float(previous_bounds[1]),
            fixed_min_tree,
            fixed_max_tree,
        )

    def first_external_candidate_index(
        start_position: int,
        zd: float,
        zg: float,
    ) -> int | None:
        """Find first core whose first row is wholly outside the fixed zone.

        A core fixed zone lies inside each of its three rows.  Therefore a
        first row wholly below/above the current fixed zone also proves the
        candidate fixed zone is strictly separate; this is exactly the former
        pair of predicates, indexed without changing strict/touch semantics.
        """
        start_index = bisect_left(
            candidate_starts,
            max(1, int(start_position)),
        )
        if not use_indexed_search:
            for candidate_index in range(start_index, candidate_count):
                row_start = candidate_starts[candidate_index]
                if row_highs[row_start] < zd or row_lows[row_start] > zg:
                    return candidate_index
            return None
        return first_match_index(
            start_index,
            float(zd),
            float(zg),
            first_segment_min_tree,
            first_segment_max_tree,
        )

    for candidate in candidates:
        extension_end = paired_extension_end(candidate)
        pair_count = max(0, (extension_end - int(candidate["relative_end"])) // 2)
        candidate["extension_end"] = int(extension_end)
        candidate["extension_pair_count"] = int(pair_count)

    def _candidate_center_facts(
        first_candidate: Mapping[str, Any],
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Materialize hard facts for one complete candidate interpretation.

        Sliding-window cores in one overlap cluster are role alternatives, not
        independent centers.  Hard validation nevertheless has to see what a
        candidate can establish before the role score chooses one of them;
        otherwise a later, shorter candidate could make a nine-member center
        or a DD/GG-overlapping pair disappear.  This helper intentionally
        computes only local geometry and member/extension ownership.
        """
        parsed_centers: list[dict[str, Any]] = []
        cursor = int(first_candidate["relative_start"])
        previous_bounds: tuple[float, float] | None = None
        while cursor <= count - (3 if _open_role_observation else 4):
            candidate = (
                first_candidate
                if cursor == int(first_candidate["relative_start"])
                else next_candidate(cursor, previous_bounds)
            )
            if candidate is None:
                break
            extension_end = int(candidate["extension_end"])
            core_start = int(candidate["relative_start"])
            core_end = int(candidate["relative_end"])
            extension_offsets = list(range(core_end + 1, extension_end + 1))
            member_offsets = list(range(core_start, core_end + 1)) + extension_offsets
            member_rows = [ordered[offset] for offset in member_offsets]
            member_dd = float(min(_seg_low(row) for row in member_rows))
            member_gg = float(max(_seg_high(row) for row in member_rows))
            parsed_centers.append(
                {
                    "relative_start": int(core_start),
                    "relative_end": int(core_end),
                    "extension_relative_offsets": extension_offsets,
                    "member_relative_offsets": member_offsets,
                    "member_count": int(len(member_offsets)),
                    "extension_pair_facts": list(
                        candidate.get("extension_pair_facts") or []
                    ),
                    "member_dd": member_dd,
                    "member_gg": member_gg,
                    "zd": float(candidate["zd"]),
                    "zg": float(candidate["zg"]),
                }
            )
            previous_bounds = (float(candidate["zd"]), float(candidate["zg"]))
            cursor = int(extension_end) + 1
            if next_candidate(cursor, previous_bounds) is None:
                break

        hard_violations: list[str] = []
        if any(int(center["member_count"]) >= 9 for center in parsed_centers):
            hard_violations.append("center_segment_count_gte_9")
        for left_pos, left in enumerate(parsed_centers):
            for right in parsed_centers[left_pos + 1 :]:
                if _price_ranges_overlap(
                    left_low=float(left["member_dd"]),
                    left_high=float(left["member_gg"]),
                    right_low=float(right["member_dd"]),
                    right_high=float(right["member_gg"]),
                ):
                    hard_violations.append("center_dd_gg_overlap")
                    break
            if "center_dd_gg_overlap" in hard_violations:
                break
        facts = {
            "max_member_extension_count": int(
                max(
                    (int(center["member_count"]) for center in parsed_centers),
                    default=0,
                )
            ),
            "independent_center_count": int(len(parsed_centers)),
            "hard_structure_violations": list(dict.fromkeys(hard_violations)),
        }
        return parsed_centers, facts

    candidate_center_facts: dict[int, list[dict[str, Any]]] = {}
    candidate_protection_facts: dict[int, dict[str, Any]] = {}
    if policy == V2_STRUCTURE_POLICY_VER9:
        # For a fixed candidate, the historical protection chain has one
        # deterministic successor: the first later candidate after its maximal
        # paired extension whose fixed zone is strictly separate.  Therefore
        # all candidate chains form an acyclic suffix graph.  Materialize every
        # local center once and memoize suffixes instead of rebuilding the same
        # later chains for each possible first core.
        candidate_index_by_identity_for_facts = {
            id(candidate): int(index) for index, candidate in enumerate(candidates)
        }
        own_center_facts: list[dict[str, Any]] = []
        successor_indices: list[int | None] = []
        for candidate_index, candidate in enumerate(candidates):
            core_start = int(candidate["relative_start"])
            core_end = int(candidate["relative_end"])
            extension_end = int(candidate["extension_end"])
            member_offsets = list(range(core_start, extension_end + 1))
            member_count = int(len(member_offsets))
            own_center_facts.append(
                {
                    "relative_start": core_start,
                    "relative_end": core_end,
                    "extension_relative_offsets": list(
                        range(core_end + 1, extension_end + 1)
                    ),
                    "member_relative_offsets": member_offsets,
                    "member_count": member_count,
                    "extension_pair_facts": list(
                        candidate.get("extension_pair_facts") or []
                    ),
                    "member_dd": min(row_lows[core_start : extension_end + 1]),
                    "member_gg": max(row_highs[core_start : extension_end + 1]),
                    "zd": float(candidate["zd"]),
                    "zg": float(candidate["zg"]),
                }
            )
            successor = next_candidate(
                extension_end + 1,
                (float(candidate["zd"]), float(candidate["zg"])),
            )
            successor_indices.append(
                candidate_index_by_identity_for_facts[id(successor)]
                if successor is not None
                else None
            )

        # The V9 diagnostic for a canonical chain only needs the maximum
        # member count, chain length and whether any two envelopes overlap.
        # An already-conflicting successor remains conflicting regardless of
        # its predecessor. Otherwise test only the new head against its tail;
        # the reverse topological pass has proved every tail pair once.
        lengths = [0] * len(candidates)
        largest = [0] * len(candidates)
        overlaps = [False] * len(candidates)
        member_lows = [fact["member_dd"] for fact in own_center_facts]
        member_highs = [fact["member_gg"] for fact in own_center_facts]
        for i in range(len(candidates) - 1, -1, -1):
            succ = successor_indices[i]
            members = own_center_facts[i]["member_count"]
            if succ is None:
                lengths[i], largest[i] = 1, members
            else:
                lengths[i], largest[i] = lengths[succ] + 1, max(members, largest[succ])
                conflict = overlaps[succ]
                if not conflict:
                    lo, hi = member_lows[i], member_highs[i]
                    j = succ
                    while j is not None:
                        if lo <= member_highs[j] and member_lows[j] <= hi:
                            conflict = True
                            break
                        j = successor_indices[j]
                overlaps[i] = conflict

        for candidate_index, candidate in enumerate(candidates):
            hard_violations: list[str] = []
            if largest[candidate_index] >= 9:
                hard_violations.append("center_segment_count_gte_9")
            if overlaps[candidate_index]:
                hard_violations.append("center_dd_gg_overlap")
            protection = {
                "max_member_extension_count": largest[candidate_index],
                "independent_center_count": lengths[candidate_index],
                "hard_structure_violations": hard_violations,
            }
            candidate_protection_facts[candidate_index] = protection
            candidate["protection_facts"] = dict(protection)
    else:
        for candidate_index, candidate in enumerate(candidates):
            parsed_centers, protection = _candidate_center_facts(candidate)
            candidate_center_facts[candidate_index] = parsed_centers
            candidate_protection_facts[candidate_index] = protection
            candidate["protection_facts"] = dict(protection)

    protected_structure_violations: list[str] = []
    protected_max_member_extension_count = 0
    protected_max_independent_center_count = 0
    protected_candidate_indices: list[int] = []
    for candidate_index, protection in candidate_protection_facts.items():
        protected_max_member_extension_count = max(
            protected_max_member_extension_count,
            int(protection.get("max_member_extension_count") or 0),
        )
        protected_max_independent_center_count = max(
            protected_max_independent_center_count,
            int(protection.get("independent_center_count") or 0),
        )
        candidate_violations = [
            str(item)
            for item in protection.get("hard_structure_violations") or []
        ]
        if candidate_violations:
            protected_candidate_indices.append(int(candidate_index))
            for violation in candidate_violations:
                if violation not in protected_structure_violations:
                    protected_structure_violations.append(violation)
    result.update(
        {
            "protected_structure_violations": list(protected_structure_violations),
            "protected_max_member_extension_count": int(
                protected_max_member_extension_count
            ),
            "protected_max_independent_center_count": int(
                protected_max_independent_center_count
            ),
        }
    )

    def _candidate_fixed_intervals_overlap(
        left: Mapping[str, Any],
        right: Mapping[str, Any],
    ) -> bool:
        return bool(
            float(left["zd"]) <= float(right["zg"])
            and float(right["zd"]) <= float(left["zg"])
        )

    def _strictly_contains(
        outer: Mapping[str, Any],
        inner: Mapping[str, Any],
    ) -> bool:
        return bool(
            float(outer["zd"]) <= float(inner["zd"])
            and float(outer["zg"]) >= float(inner["zg"])
            and (
                float(outer["zd"]) < float(inner["zd"])
                or float(outer["zg"]) > float(inner["zg"])
            )
        )

    def _extension_is_edge_anchored(candidate: Mapping[str, Any]) -> bool:
        """Whether the first paired continuation is anchored to the walk edge.

        The shared endpoint of the first continuation is directional: a
        descending walk leaves the fixed core through ``ZG`` while an
        ascending walk leaves through ``ZD``.  Using one hard-coded upper
        edge made the role score asymmetric under a price mirror.  The
        tolerance is relative to the fixed-zone width so the rule remains
        usable across instruments and price scales.
        """
        if int(candidate.get("extension_pair_count") or 0) <= 0:
            return False
        extension_start = int(candidate["relative_end"]) + 1
        if extension_start >= count:
            return False
        try:
            start_price = float(ordered[extension_start]["p1"])
        except (KeyError, TypeError, ValueError):
            return False
        width = max(0.0, float(candidate["zg"]) - float(candidate["zd"]))
        tolerance = max(1e-8, width * 0.01)
        expected_edge = (
            float(candidate["zd"])
            if str(candidate.get("walk_direction") or "") == "up"
            else float(candidate["zg"])
        )
        return abs(start_price - expected_edge) <= tolerance

    # Build transitive fixed-zone overlap clusters for legacy selection and
    # diagnostics. V9's complete-role search below is NOT restricted to the
    # earliest cluster: later first cores may win when their entering span
    # and the resulting entire role chain satisfy every applicable gate.
    overlap_clusters: list[list[dict[str, Any]]] = []
    candidate_cluster_indices: list[int] = []
    cluster_min_zd = float("inf")
    cluster_max_zg = float("-inf")
    for candidate in candidates:
        candidate_zd = float(candidate["zd"])
        candidate_zg = float(candidate["zg"])
        if (
            not overlap_clusters
            or candidate_zg < cluster_min_zd
            or candidate_zd > cluster_max_zg
        ):
            overlap_clusters.append([candidate])
            cluster_min_zd = candidate_zd
            cluster_max_zg = candidate_zg
        else:
            overlap_clusters[-1].append(candidate)
            cluster_min_zd = min(cluster_min_zd, candidate_zd)
            cluster_max_zg = max(cluster_max_zg, candidate_zg)
        candidate_cluster_indices.append(len(overlap_clusters) - 1)

    # Small candidate sets are cheaper to scan; larger sets use exact range
    # queries without changing candidate order, count, or any role feature.
    indexed_relations = fixed_interval_role_relations(candidates) if len(candidates) >= 48 else None

    for candidate_index, candidate in enumerate(candidates):
        prefix_length = int(candidate["relative_start"])
        prefix_connector_score = int(prefix_length >= 3 and prefix_length % 2 == 1)
        extension_present = int(int(candidate.get("extension_pair_count") or 0) > 0)
        anchored_extension = int(_extension_is_edge_anchored(candidate))
        if indexed_relations is not None:
            contains_later = int(indexed_relations[0][candidate_index])
        else:
            contains_later = int(
                any(
                    _strictly_contains(later, candidate)
                    for later in candidates[candidate_index + 1 :]
                    if _candidate_fixed_intervals_overlap(candidate, later)
                )
            )
        independent_index = first_external_candidate_index(
            int(candidate["relative_end"]) + 1,
            float(candidate["zd"]),
            float(candidate["zg"]),
        )
        bridge_connector_score = 0
        if independent_index is not None:
            bridge_length = (
                int(candidates[independent_index]["relative_start"])
                - int(candidate["relative_end"])
                - 1
            )
            # A three-or-more-segment bridge is a complete connector phase.
            # It should keep the earlier core from being displaced by a
            # later sliding window over that connector.
            if bridge_length >= 3:
                bridge_connector_score = 2
        if indexed_relations is not None:
            partial_overlap_with_prior = int(indexed_relations[1][candidate_index])
        else:
            partial_overlap_with_prior = 0
            for prior in candidates[:candidate_index]:
                if not _candidate_fixed_intervals_overlap(candidate, prior):
                    continue
                if not _strictly_contains(candidate, prior) and not _strictly_contains(prior, candidate):
                    partial_overlap_with_prior = 1
                    break
        # A rich paired continuation at the very start is the classic
        # connector-absorption false positive.  Once the prefix already
        # forms a complete odd connector, the additional pair is evidence
        # for the selected core and is not penalized.
        rich_prefix_penalty = int(
            prefix_connector_score == 0
            and int(candidate.get("extension_pair_count") or 0) >= 2
        )
        role_order_score = int(
            prefix_connector_score
            + extension_present
            + anchored_extension
            + contains_later
            + partial_overlap_with_prior
            + bridge_connector_score
            - rich_prefix_penalty * 2
        )
        candidate["role_order_features"] = {
            "prefix_connector_score": int(prefix_connector_score),
            "extension_present": bool(extension_present),
            "anchored_extension": bool(anchored_extension),
            "contains_later_overlapping_core": bool(contains_later),
            "partial_overlap_with_prior_core": bool(partial_overlap_with_prior),
            "bridge_connector_score": int(bridge_connector_score),
            "rich_prefix_penalty": int(rich_prefix_penalty),
        }
        candidate["role_order_score"] = int(role_order_score)

    if policy == V2_STRUCTURE_POLICY_VER9:
        candidate_index_by_identity = {
            id(candidate): int(index) for index, candidate in enumerate(candidates)
        }

        def cluster_containing(
            target: Mapping[str, Any],
        ) -> list[dict[str, Any]]:
            target_index = candidate_index_by_identity[id(target)]
            return overlap_clusters[candidate_cluster_indices[target_index]]

        materialized_center_templates: list[dict[str, Any]] = []
        for candidate_index, candidate in enumerate(candidates):
            fact = own_center_facts[candidate_index]
            member_dd = float(fact["member_dd"])
            member_gg = float(fact["member_gg"])
            materialized_center_templates.append(
                {
                    "center_id": -1,
                    "core_relative_offsets": list(
                        range(
                            int(fact["relative_start"]),
                            int(fact["relative_end"]) + 1,
                        )
                    ),
                    "extension_relative_offsets": list(
                        fact["extension_relative_offsets"]
                    ),
                    "member_relative_offsets": list(fact["member_relative_offsets"]),
                    "zd": float(candidate["zd"]),
                    "zg": float(candidate["zg"]),
                    "dd": member_dd,
                    "gg": member_gg,
                    "member_count": int(fact["member_count"]),
                    "fixed_zd_zg": [
                        float(candidate["zd"]),
                        float(candidate["zg"]),
                    ],
                    "member_dd_gg": [member_dd, member_gg],
                    "candidate_index": int(candidate_index),
                }
            )

        def materialize_center(candidate: Mapping[str, Any]) -> dict[str, Any]:
            candidate_index = candidate_index_by_identity[id(candidate)]
            return dict(materialized_center_templates[candidate_index])

        def next_role_options(
            cursor: int,
            previous_bounds: tuple[float, float],
        ) -> list[dict[str, Any]]:
            earliest_index = first_strictly_separate_candidate_index(
                cursor,
                previous_bounds,
            )
            if earliest_index is None:
                return []
            # A fixed-zone cluster is a search hint, not an irreversible role.
            # Later cores can be chosen only if the actual connector remains
            # center-free; search_role_chain performs that independent check.
            return [
                candidate
                for candidate in candidates[earliest_index:]
                if int(candidate["relative_start"]) >= int(cursor)
                and strictly_separate(candidate, previous_bounds)
            ]

        # Rejected canonical chains remain diagnostic evidence only. DD/GG
        # is recomputed for ALL independent centers of ONE selected chain in
        # interpretation_violations. Never union mutually exclusive parses.
        alternative_ddgg_indices = [
            int(index) for index, facts in candidate_protection_facts.items()
            if "center_dd_gg_overlap" in facts.get("hard_structure_violations", [])
        ]

        def entry_center_witness(entry_end: int) -> dict[str, Any] | None:
            """A prefix needs entry, a reverse core and leave to hide a center.

            The earliest qualified core suffices: later cores cannot fit in a
            prefix where this one does not.  Three overlapping prefix rows
            alone are allowed.  There is no maximum entry length when it has
            no complete center.  This gate applies only to the initial prefix,
            not to inter-center connectors or the terminal leave.
            """
            first = candidates[0]
            core_start = int(first["relative_start"])
            core_end = int(first["relative_end"])
            if core_end >= entry_end:
                return None
            member_end = core_end
            scan = core_end + 1
            zd, zg = float(first["zd"]), float(first["zg"])
            while scan + 1 < entry_end:
                if not all(
                    row_lows[offset] <= zg and row_highs[offset] >= zd
                    for offset in (scan, scan + 1)
                ):
                    break
                member_end = scan + 1
                scan += 2
            return {
                "span_type": "entry",
                "span_relative_offsets": list(range(entry_end + 1)),
                "enter_relative_offset": core_start - 1,
                "core_relative_offsets": list(range(core_start, core_end + 1)),
                "member_relative_offsets": list(range(core_start, member_end + 1)),
                "leave_relative_offset": member_end + 1,
                "fixed_zd_zg": [zd, zg],
            }

        def connector_center_witness(
            span_start: int,
            span_end: int,
        ) -> dict[str, Any] | None:
            """Return the first complete center inside an actual connector.

            A hidden center needs one entering row, a reverse three-row overlap
            core, maximal touching extension pairs, and one structural leave.
            Connector length itself is unrestricted when no such structure is
            present.
            """
            start = max(0, int(span_start))
            end = min(count - 1, int(span_end))
            if end - start + 1 < 5:
                return None
            span_direction = row_directions[start]
            if span_direction is None:
                return None
            reverse_span_direction = (
                "down" if span_direction == "up" else "up"
            )
            for core_start in range(start + 1, end - 2):
                if row_directions[core_start] != reverse_span_direction:
                    continue
                core_end = core_start + 2
                zd = max(row_lows[core_start : core_end + 1])
                zg = min(row_highs[core_start : core_end + 1])
                if zd > zg:
                    continue
                member_end = core_end
                scan = core_end + 1
                while scan + 1 < end:
                    if not all(
                        row_lows[offset] <= zg and row_highs[offset] >= zd
                        for offset in (scan, scan + 1)
                    ):
                        break
                    member_end = scan + 1
                    scan += 2
                return {
                    "span_type": "inter_center_connector",
                    "span_relative_offsets": list(range(start, end + 1)),
                    "enter_relative_offset": core_start - 1,
                    "core_relative_offsets": list(
                        range(core_start, core_end + 1)
                    ),
                    "member_relative_offsets": list(
                        range(core_start, member_end + 1)
                    ),
                    "leave_relative_offset": member_end + 1,
                    "fixed_zd_zg": [float(zd), float(zg)],
                }
            return None

        candidate_by_start = {
            int(candidate["relative_start"]): candidate
            for candidate in candidates
        }

        def non_extreme_front_member_witnesses(
            centers: Sequence[Mapping[str, Any]],
        ) -> list[dict[str, Any]]:
            """Prove that a selected core illegally discarded its front pair.

            The comparison is local to the selected center's actual entering
            span: either the walk entry or the connector after the previous
            center.  At least one entering atom must remain before the earlier
            core, so this rule never reaches across the candidate start or the
            preceding center.  Missing/explicitly unconfirmed atoms are left
            open for future structure and never create a V33 lock.
            """
            if not preserve_non_extreme_front_members:
                return []
            witnesses: list[dict[str, Any]] = []
            previous_member_end = -1
            for center_position, center in enumerate(centers):
                core_offsets = [
                    int(value)
                    for value in center.get("core_relative_offsets") or []
                ]
                member_offsets = [
                    int(value)
                    for value in center.get("member_relative_offsets") or []
                ]
                if len(core_offsets) != 3 or not member_offsets:
                    previous_member_end = (
                        int(member_offsets[-1])
                        if member_offsets else previous_member_end
                    )
                    continue
                connector_start = (
                    0 if center_position == 0 else previous_member_end + 1
                )
                selected_core_start = int(core_offsets[0])
                comparison = _v33_non_extreme_front_pair_facts(
                    ordered,
                    walk_direction=str(walk_direction),
                    connector_start=connector_start,
                    selected_core_start=selected_core_start,
                )
                if comparison is None:
                    previous_member_end = int(member_offsets[-1])
                    continue
                earlier_core_start = int(
                    comparison["earlier_core_start_relative_offset"]
                )
                front_pair_end = int(
                    comparison["front_pair_end_relative_offset"]
                )
                earlier_candidate = candidate_by_start.get(earlier_core_start)
                if earlier_candidate is None:
                    previous_member_end = int(member_offsets[-1])
                    continue
                # The earlier fixed interval only has to absorb the displaced
                # core's three atoms.  Any later extension pair is re-owned by
                # the full earlier-core role chain; an unknown/future pair
                # cannot unlock an already confirmed front pair.
                if int(earlier_candidate["extension_end"]) < int(core_offsets[-1]):
                    previous_member_end = int(member_offsets[-1])
                    continue
                if not bool(comparison["requires_front_member_preservation"]):
                    previous_member_end = int(member_offsets[-1])
                    continue
                prior_same_direction_offsets = list(
                    comparison["prior_same_direction_relative_offsets"]
                )
                required_member_end = int(earlier_candidate["extension_end"])
                witnesses.append(
                    {
                        **dict(comparison),
                        "center_position": int(center_position),
                        "selected_core_relative_offsets": list(core_offsets),
                        "selected_core_global_indices": [
                            int(ordered[offset]["idx"])
                            for offset in core_offsets
                        ],
                        "omitted_front_pair_relative_offsets": [
                            int(earlier_core_start), int(front_pair_end)
                        ],
                        "omitted_front_pair_global_indices": [
                            int(ordered[earlier_core_start]["idx"]),
                            int(ordered[front_pair_end]["idx"]),
                        ],
                        "prior_same_direction_global_indices": [
                            int(ordered[offset]["idx"])
                            for offset in prior_same_direction_offsets
                        ],
                        "required_earlier_core_relative_offsets": list(
                            range(earlier_core_start, earlier_core_start + 3)
                        ),
                        "required_earlier_core_global_indices": [
                            int(ordered[offset]["idx"])
                            for offset in range(
                                earlier_core_start, earlier_core_start + 3
                            )
                        ],
                        "required_earlier_fixed_zd_zg": [
                            float(earlier_candidate["zd"]),
                            float(earlier_candidate["zg"]),
                        ],
                        "required_earlier_member_relative_offsets": list(
                            range(earlier_core_start, required_member_end + 1)
                        ),
                        "required_earlier_member_global_indices": [
                            int(ordered[offset]["idx"])
                            for offset in range(
                                earlier_core_start, required_member_end + 1
                            )
                        ],
                    }
                )
                previous_member_end = int(member_offsets[-1])
            return witnesses

        def interpretation_violations(
            centers: Sequence[Mapping[str, Any]],
        ) -> tuple[
            list[str],
            list[dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
        ]:
            violations: list[str] = []
            witnesses: list[dict[str, Any]] = []
            connector_witnesses: list[dict[str, Any]] = []
            terminal_witnesses: list[dict[str, Any]] = []
            if non_extreme_front_member_witnesses(centers):
                violations.append(NON_EXTREME_FRONT_MEMBERS_OMITTED)
            if any(int(center["member_count"]) >= 9 for center in centers):
                violations.append("center_segment_count_gte_9")
            for left_position, left in enumerate(centers):
                for right in centers[left_position + 1 :]:
                    if _price_ranges_overlap(
                        left_low=float(left["dd"]),
                        left_high=float(left["gg"]),
                        right_low=float(right["dd"]),
                        right_high=float(right["gg"]),
                    ):
                        violations.append("center_dd_gg_overlap")
                        break
                if "center_dd_gg_overlap" in violations:
                    break

            spans: list[tuple[str, int, int]] = []
            if centers:
                first_start = int(centers[0]["core_relative_offsets"][0])
                spans.append(("entry", 0, first_start - 1))
                if entry_center_witness(first_start - 1) is not None:
                    violations.append("entry_contains_complete_center")
                for previous, current in zip(centers, centers[1:]):
                    connector_start = (
                        int(previous["member_relative_offsets"][-1]) + 1
                    )
                    connector_end = (
                        int(current["core_relative_offsets"][0]) - 1
                    )
                    spans.append(
                        (
                            "inter_center_connector",
                            connector_start,
                            connector_end,
                        )
                    )
                    connector_witness = connector_center_witness(
                        connector_start,
                        connector_end,
                    )
                    if connector_witness is not None:
                        violations.append(
                            "inter_center_connector_contains_complete_center"
                        )
                        connector_witnesses.append(connector_witness)
                spans.append(
                    (
                        "terminal_leave",
                        int(centers[-1]["member_relative_offsets"][-1]) + 1,
                        count - 1,
                    )
                )
                if protect_terminal_complete_center:
                    terminal_witness = connector_center_witness(
                        int(centers[-1]["member_relative_offsets"][-1]) + 1,
                        count - 1,
                    )
                    if terminal_witness is not None:
                        terminal_witness = dict(terminal_witness)
                        terminal_witness["span_type"] = "terminal_leave"
                        violations.append("terminal_leave_contains_complete_center")
                        terminal_witnesses.append(terminal_witness)
            else:
                spans.append(("connector_only_walk", 0, count - 1))
            for span_type, span_start, span_end in spans:
                witness = contained_nine_member_witness(span_start, span_end)
                if witness is None:
                    continue
                if "center_segment_count_gte_9" not in violations:
                    violations.append("center_segment_count_gte_9")
                witnesses.append(
                    {
                        "span_type": str(span_type),
                        "span_relative_offsets": list(
                            range(int(span_start), int(span_end) + 1)
                        ),
                        "member_relative_offsets": list(witness),
                    }
                )
            if interpretation_validator is not None and not violations:
                for violation in interpretation_validator(centers):
                    if str(violation) not in violations:
                        violations.append(str(violation))
            # The first atom's origin must be a candidate directional extreme;
            # full containment is NOT required. Apply within this chain, then
            # keep searching alternative chains if the relationship fails.
            if initial_extreme_segment_witnesses(ordered, centers):
                violations.append(INITIAL_EXTREME_OVERLAP_FAILURE)
            return (
                list(dict.fromkeys(violations)),
                witnesses,
                connector_witnesses,
                terminal_witnesses,
            )

        def earliest_chain(first_candidate: Mapping[str, Any]) -> list[dict[str, Any]]:
            chain = [materialize_center(first_candidate)]
            while True:
                current = chain[-1]
                # This diagnostic chain consumes only the earliest option.
                # Use the same indexed first match as next_role_options;
                # exhaustive role-chain search keeps its full option list.
                option = next_candidate(
                    int(current["member_relative_offsets"][-1]) + 1,
                    (float(current["zd"]), float(current["zg"])),
                )
                if option is None:
                    return chain
                chain.append(materialize_center(option))

        interpretation_attempt_count = 0
        # A rejected chain is diagnostics only; it never vetoes a different
        # clean interpretation. Prefer its exact new-rule evidence over a
        # later fallback that fails for an unrelated entry/connector reason.
        initial_extreme_rejected_chain: list[dict[str, Any]] | None = None
        non_extreme_front_rejected = False
        rejected_non_extreme_front_witnesses: list[dict[str, Any]] = []

        def search_role_chain(
            initial_chain: list[dict[str, Any]],
            *,
            selected_first_index: int,
            require_non_center_failure: bool,
        ) -> list[dict[str, Any]] | None:
            """Find the earliest clean chain, or retain rejected-prefix evidence.

            The same explicit depth-first stack selects a hard-clean role chain
            in normal mode.  Evidence mode permits only a non-center nine or
            an entry containing a complete center, without admitting that chain.
            Reversed pushes preserve earliest-candidate traversal without a
            Python recursion-depth limit on unbounded walks.
            """
            nonlocal interpretation_attempt_count
            nonlocal initial_extreme_rejected_chain
            nonlocal non_extreme_front_rejected
            nonlocal rejected_non_extreme_front_witnesses
            stack: list[list[dict[str, Any]]] = [initial_chain]
            while stack:
                chain = stack.pop()
                current = chain[-1]
                options = next_role_options(
                    int(current["member_relative_offsets"][-1]) + 1,
                    (float(current["zd"]), float(current["zg"])),
                )
                if not options:
                    (
                        role_violations,
                        witnesses,
                        connector_witnesses,
                        terminal_witnesses,
                    ) = interpretation_violations(chain)
                    if require_non_center_failure:
                        if (
                            role_violations
                            and set(role_violations) <= {
                                "center_segment_count_gte_9",
                                "entry_contains_complete_center",
                                "inter_center_connector_contains_complete_center",
                            }
                            and (
                                witnesses
                                or connector_witnesses
                                or terminal_witnesses
                                or entry_center_witness(
                                    int(chain[0]["core_relative_offsets"][0]) - 1
                                )
                            )
                        ):
                            return chain
                    else:
                        interpretation_attempt_count += 1
                        if not role_violations:
                            return chain
                        if NON_EXTREME_FRONT_MEMBERS_OMITTED in role_violations:
                            non_extreme_front_rejected = True
                            for witness in non_extreme_front_member_witnesses(chain):
                                identity = (
                                    tuple(
                                        witness.get(
                                            "omitted_front_pair_global_indices"
                                        )
                                        or []
                                    ),
                                    tuple(
                                        witness.get(
                                            "selected_core_global_indices"
                                        )
                                        or []
                                    ),
                                )
                                if not any(
                                    (
                                        tuple(
                                            existing.get(
                                                "omitted_front_pair_global_indices"
                                            )
                                            or []
                                        ),
                                        tuple(
                                            existing.get(
                                                "selected_core_global_indices"
                                            )
                                            or []
                                        ),
                                    )
                                    == identity
                                    for existing in rejected_non_extreme_front_witnesses
                                ):
                                    rejected_non_extreme_front_witnesses.append(
                                        dict(witness)
                                    )
                        if (set(role_violations) == {INITIAL_EXTREME_OVERLAP_FAILURE}
                                and initial_extreme_rejected_chain is None):
                            initial_extreme_rejected_chain = chain
                    continue

                next_chains: list[list[dict[str, Any]]] = []
                for option in options:
                    center = materialize_center(option)
                    connector_start = int(current["member_relative_offsets"][-1]) + 1
                    connector_end = int(center["core_relative_offsets"][0]) - 1
                    if (
                        not require_non_center_failure
                        and (
                            contained_nine_member_witness(connector_start, connector_end) is not None
                            or connector_center_witness(connector_start, connector_end) is not None
                        )
                    ):
                        # Options are time-ordered. A longer connector cannot
                        # cease to contain an already-complete structure.
                        break
                    if int(center["member_count"]) >= 9:
                        continue
                    if any(
                        _price_ranges_overlap(
                            left_low=float(existing["dd"]),
                            left_high=float(existing["gg"]),
                            right_low=float(center["dd"]),
                            right_high=float(center["gg"]),
                        )
                        for existing in chain
                    ):
                        continue
                    next_chains.append([*chain, center])
                stack.extend(reversed(next_chains))
            return None

        # Search every first-core option, not just the earliest overlap
        # cluster. A later first core still must pass entry_center_witness:
        # e.g. three entry atoms are possible, a hidden complete center is not.
        first_options = sorted(
            candidates,
            key=lambda candidate: int(candidate["relative_start"]),
        )
        selected_chain: list[dict[str, Any]] | None = None
        selected_first_index: int | None = None
        for first_option in first_options:
            first_center = materialize_center(first_option)
            first_index = int(first_center["candidate_index"])
            if entry_center_witness(
                int(first_center["core_relative_offsets"][0]) - 1,
            ) is not None:
                break
            if int(first_center["member_count"]) >= 9:
                continue
            selected_chain = search_role_chain(
                [first_center],
                selected_first_index=first_index,
                require_non_center_failure=False,
            )
            if selected_chain is not None:
                selected_first_index = first_index
                break

        earliest_first = first_options[0]
        baseline_chain = earliest_chain(earliest_first)
        selected_is_hard_clean = selected_chain is not None
        if selected_chain is None and non_extreme_front_rejected:
            # Once a later core was rejected for dropping a required pair,
            # diagnostics must retain the earliest front-preserving chain.
            # Its DD/GG/nine-member failure is the real V33 reason; selecting
            # an even later entry-hidden core would obscure that evidence.
            selected_chain = baseline_chain
            selected_first_index = int(selected_chain[0]["candidate_index"])
        elif selected_chain is None and initial_extreme_rejected_chain is not None:
            selected_chain = initial_extreme_rejected_chain
            selected_first_index = int(selected_chain[0]["candidate_index"])
        if selected_chain is None:
            # A diagnostic chain containing nine members is discarded below.
            # Memoize that same greedy-chain fact before materializing it;
            # this cache never participates in the legal role-chain search.
            diagnostic_nine_cache: dict[int, bool] = {}

            def diagnostic_chain_has_nine(first_candidate: Mapping[str, Any]) -> bool:
                pending_indices: list[int] = []
                candidate = first_candidate
                while True:
                    candidate_index = candidate_index_by_identity[id(candidate)]
                    cached = diagnostic_nine_cache.get(candidate_index)
                    if cached is not None:
                        has_nine = cached
                        break
                    pending_indices.append(candidate_index)
                    template = materialized_center_templates[candidate_index]
                    if int(template["member_count"]) >= 9:
                        has_nine = True
                        break
                    candidate = next_candidate(
                        int(template["member_relative_offsets"][-1]) + 1,
                        (float(template["zd"]), float(template["zg"])),
                    )
                    if candidate is None:
                        has_nine = False
                        break
                for candidate_index in pending_indices:
                    diagnostic_nine_cache[candidate_index] = has_nine
                return has_nine

            for first_option in first_options:
                if diagnostic_chain_has_nine(first_option):
                    continue
                diagnostic_chain = earliest_chain(first_option)
                rejected, nine_evidence, connector_evidence, terminal_evidence = interpretation_violations(diagnostic_chain)
                if rejected and set(rejected) <= {
                    "center_segment_count_gte_9", "entry_contains_complete_center",
                    "inter_center_connector_contains_complete_center",
                } and (nine_evidence or connector_evidence or terminal_evidence
                       or entry_center_witness(int(first_option["relative_start"]) - 1)):
                    selected_chain = diagnostic_chain
                    selected_first_index = int(diagnostic_chain[0]["candidate_index"])
                    break
        if selected_chain is None:
            selected_chain = baseline_chain
            selected_first_index = int(selected_chain[0]["candidate_index"])
        assert selected_first_index is not None
        for center_id, center in enumerate(selected_chain):
            center["center_id"] = int(center_id)

        (
            selected_role_violations,
            non_center_witnesses,
            connector_center_witnesses,
            terminal_center_witnesses,
        ) = interpretation_violations(selected_chain)
        # Cross-interpretation conflicts do not contribute hard failures.
        # The selected chain above was checked jointly (including the supplied
        # BSP validator); if none passed, retain the rejected fallback as such.
        cross_ddgg_indices: list[int] = []
        selected_max_member_count = max(
            (int(center["member_count"]) for center in selected_chain),
            default=0,
        )
        selected_first_candidate = candidates[selected_first_index]
        selected_core_starts = [
            int(center["core_relative_offsets"][0]) for center in selected_chain
        ]
        baseline_core_starts = [
            int(center["core_relative_offsets"][0]) for center in baseline_chain
        ]

        result["candidate_selection"] = {
            "strategy": "complete_legal_role_witness_v6_non_extreme_front_members",
            "candidates": [
                {
                    "relative_start": int(candidate["relative_start"]),
                    "relative_end": int(candidate["relative_end"]),
                    "extension_end": int(candidate["extension_end"]),
                    "extension_pair_count": int(candidate["extension_pair_count"]),
                    "max_member_extension_count": int(
                        (candidate.get("protection_facts") or {}).get(
                            "max_member_extension_count", 0
                        )
                    ),
                    "independent_center_count": int(
                        (candidate.get("protection_facts") or {}).get(
                            "independent_center_count", 0
                        )
                    ),
                    "hard_structure_violations": [
                        str(value)
                        for value in (candidate.get("protection_facts") or {}).get(
                            "hard_structure_violations", []
                        )
                    ],
                    "role_order_score": int(candidate["role_order_score"]),
                    "role_order_features": dict(
                        candidate.get("role_order_features") or {}
                    ),
                }
                for candidate in candidates
            ],
            "role_admission": "exists_one_complete_jointly_legal_interpretation",
            "non_extreme_front_member_policy": (
                NON_EXTREME_FRONT_MEMBERS_POLICY
                if preserve_non_extreme_front_members
                else "not_applied"
            ),
            "rejected_non_extreme_front_member_count": int(
                len(rejected_non_extreme_front_witnesses)
            ),
            "first_core_search_scope": "all_entry_legal_candidates",
            "successor_core_search_scope": "all_connector_legal_candidates",
            "cross_interpretation_ddgg_is_veto": False,
            "alternative_ddgg_candidate_indices": alternative_ddgg_indices,
            "selected_relative_start": int(selected_first_candidate["relative_start"]),
            "entry_relative_offsets": list(
                range(int(selected_first_candidate["relative_start"]))
            ),
            "selected_core_relative_offsets": list(
                range(
                    int(selected_first_candidate["relative_start"]),
                    int(selected_first_candidate["relative_end"]) + 1,
                )
            ),
            "selected_core_fixed_bounds": {
                "zd": float(selected_first_candidate["zd"]),
                "zg": float(selected_first_candidate["zg"]),
            },
            "selected_role_chain_core_starts": selected_core_starts,
            "earliest_role_chain_core_starts": baseline_core_starts,
            "role_reallocation_applied": selected_core_starts != baseline_core_starts,
            "selected_interpretation_hard_clean": bool(selected_is_hard_clean),
            "complete_interpretations_examined": int(interpretation_attempt_count),
            "selected_protection_facts": {
                "max_member_extension_count": int(selected_max_member_count),
                "independent_center_count": int(len(selected_chain)),
                "hard_structure_violations": list(selected_role_violations),
            },
            "hard_protection": {
                "protected_structure_violations": list(selected_role_violations),
                "max_member_extension_count": int(selected_max_member_count),
                "max_independent_center_count": int(len(selected_chain)),
                "candidate_indices_with_hard_violation": sorted(
                    {
                        *cross_ddgg_indices,
                        *(
                            [int(selected_first_index)]
                            if selected_role_violations
                            else []
                        ),
                    }
                ),
                "retained_cross_interpretation_ddgg_candidate_indices": list(
                    cross_ddgg_indices
                ),
                "selected_relative_start": int(
                    selected_first_candidate["relative_start"]
                ),
            },
        }
        result["initial_extreme_overlap_witnesses"] = initial_extreme_segment_witnesses(
            ordered, selected_chain,
        )
        result["non_extreme_front_member_witnesses"] = (
            non_extreme_front_member_witnesses(selected_chain)
        )
        result["rejected_non_extreme_front_member_witnesses"] = [
            dict(witness)
            for witness in rejected_non_extreme_front_witnesses
        ]
        result["rules"]["initial_extreme_segment"] = INITIAL_EXTREME_OVERLAP_POLICY
        result["protected_structure_violations"] = list(selected_role_violations)
        result["protected_max_member_extension_count"] = int(
            selected_max_member_count
        )
        result["protected_max_independent_center_count"] = int(len(selected_chain))
        result["non_center_nine_member_witnesses"] = list(non_center_witnesses)
        entry_witness = entry_center_witness(
            int(selected_chain[0]["core_relative_offsets"][0]) - 1
        )
        result["entry_center_witnesses"] = [entry_witness] if entry_witness else []
        result["connector_center_witnesses"] = list(connector_center_witnesses)
        result["terminal_center_witnesses"] = list(terminal_center_witnesses)

        role_rows = [
            {"relative_offset": int(offset), "role": "leave", "center_id": None}
            for offset in relative_offsets
        ]
        first_start = int(selected_chain[0]["core_relative_offsets"][0])
        for offset in range(first_start):
            role_rows[offset]["role"] = "connector"
        for center in selected_chain:
            center_id = int(center["center_id"])
            for offset in center["core_relative_offsets"]:
                role_rows[int(offset)].update(role="center_member", center_id=center_id)
            for offset in center["extension_relative_offsets"]:
                role_rows[int(offset)].update(role="center_extension", center_id=center_id)
        for previous, current in zip(selected_chain, selected_chain[1:]):
            previous_end = int(previous["member_relative_offsets"][-1])
            current_start = int(current["core_relative_offsets"][0])
            for offset in range(previous_end + 1, current_start):
                role_rows[offset]["role"] = "connector"

        connector_offsets = [
            int(row["relative_offset"])
            for row in role_rows
            if row["role"] == "connector"
        ]
        leave_offsets = [
            int(row["relative_offset"])
            for row in role_rows
            if row["role"] == "leave"
        ]
        terminal_leave_offsets = list(
            range(int(selected_chain[-1]["member_relative_offsets"][-1]) + 1, count)
        )
        centers = []
        for center in selected_chain:
            public_center = dict(center)
            public_center.pop("candidate_index", None)
            centers.append(public_center)
        result.update(
            {
                "valid": True,
                "reason": None,
                "segment_roles": role_rows,
                "centers": centers,
                "connector_relative_offsets": connector_offsets,
                "leave_relative_offsets": leave_offsets,
                "terminal_leave_relative_offsets": terminal_leave_offsets,
            }
        )
        return result

    result["candidate_selection"] = {
        "strategy": (
            "earliest_qualified_core_from_fixed_walk_start_v3"
            if policy == V2_STRUCTURE_POLICY_VER9
            else "complete_candidate_role_order_score_v2"
        ),
        "candidates": [
            {
                "relative_start": int(candidate["relative_start"]),
                "relative_end": int(candidate["relative_end"]),
                "extension_end": int(candidate["extension_end"]),
                "extension_pair_count": int(candidate["extension_pair_count"]),
                "max_member_extension_count": int(
                    (candidate.get("protection_facts") or {}).get(
                        "max_member_extension_count", 0
                    )
                ),
                "independent_center_count": int(
                    (candidate.get("protection_facts") or {}).get(
                        "independent_center_count", 0
                    )
                ),
                "hard_structure_violations": [
                    str(item)
                    for item in (candidate.get("protection_facts") or {}).get(
                        "hard_structure_violations", []
                    )
                ],
                "role_order_score": int(candidate["role_order_score"]),
                "role_order_features": dict(candidate.get("role_order_features") or {}),
            }
            for candidate in candidates
        ],
        "selected_relative_start": None,
        "hard_protection": {
            "protected_structure_violations": list(protected_structure_violations),
            "max_member_extension_count": int(
                protected_max_member_extension_count
            ),
            "max_independent_center_count": int(
                protected_max_independent_center_count
            ),
            "candidate_indices_with_hard_violation": list(
                protected_candidate_indices
            ),
        },
    }

    selected_cluster: list[dict[str, Any]] | None = None
    if policy == V2_STRUCTURE_POLICY_VER9 and candidates:
        earliest_candidate = min(
            candidates,
            key=lambda candidate: int(candidate["relative_start"]),
        )
        selected_cluster = next(
            (
                cluster
                for cluster in overlap_clusters
                if any(member is earliest_candidate for member in cluster)
            ),
            None,
        )
    else:
        for cluster in overlap_clusters:
            if max(int(row.get("role_order_score") or 0) for row in cluster) > 0:
                selected_cluster = cluster
                break
        if selected_cluster is None and overlap_clusters:
            selected_cluster = overlap_clusters[0]
    if not selected_cluster:
        role_rows = [
            {"relative_offset": int(offset), "role": "connector", "center_id": None}
            for offset in relative_offsets
        ]
        result.update(
            {
                "valid": True,
                "reason": "no_independent_three_segment_core",
                "segment_roles": role_rows,
                "connector_relative_offsets": list(relative_offsets),
            }
        )
        return result

    def _role_order_tie_key(candidate: Mapping[str, Any]) -> tuple[int, int, int]:
        """Return the deterministic role-order part of candidate ranking."""
        return (
            int(candidate.get("role_order_score") or 0),
            int(
                (candidate.get("role_order_features") or {}).get(
                    "prefix_connector_score", 0
                )
            ),
            -int(candidate.get("relative_start") or 0),
        )

    role_candidate = (
        min(
            selected_cluster,
            key=lambda candidate: int(candidate["relative_start"]),
        )
        if policy == V2_STRUCTURE_POLICY_VER9
        else max(selected_cluster, key=_role_order_tie_key)
    )
    role_candidate_index = next(
        index
        for index, candidate in enumerate(candidates)
        if candidate is role_candidate
    )
    selected_cluster_indices = [
        index
        for index, candidate in enumerate(candidates)
        if any(candidate is member for member in selected_cluster)
    ]
    first_candidate = role_candidate

    def _later_role_explanation_absorbs_conflict(
        earlier_index: int,
        later_index: int,
    ) -> bool:
        """Whether a later extended role chain subsumes the conflict tail.

        A hard candidate can be an early sliding-window explanation of the
        same center.  It is safe to discard only its post-boundary conflict
        centers when the later explanation has an effective member set that
        completely contains each such set *and* carries a real extension.
        A bare three-segment core therefore cannot erase a true two-center
        DD/GG conflict merely because it starts later.
        """
        later_start = int(candidates[later_index]["relative_start"])
        earlier_centers = candidate_center_facts.get(earlier_index) or []
        conflict_centers: list[dict[str, Any]] = []
        conflict_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for left_pos, left in enumerate(earlier_centers):
            for right in earlier_centers[left_pos + 1 :]:
                if not _price_ranges_overlap(
                    left_low=float(left["member_dd"]),
                    left_high=float(left["member_gg"]),
                    right_low=float(right["member_dd"]),
                    right_high=float(right["member_gg"]),
                ):
                    continue
                if policy == V2_STRUCTURE_POLICY_VER9:
                    pair = (left, right)
                    if pair not in conflict_pairs:
                        conflict_pairs.append(pair)
                    continue
                for center in (left, right):
                    if (
                        int(center.get("relative_start", -1)) >= later_start
                        and center not in conflict_centers
                    ):
                        conflict_centers.append(center)
        if policy == V2_STRUCTURE_POLICY_VER9:
            conflict_centers = [center for pair in conflict_pairs for center in pair]
        if policy == V2_STRUCTURE_POLICY_VER9 and not conflict_pairs:
            return False
        if policy == V2_STRUCTURE_POLICY_LEGACY and not conflict_centers:
            return False
        later_centers = [
            center
            for center in (candidate_center_facts.get(later_index) or [])
            if center.get("extension_relative_offsets")
        ]
        if not later_centers:
            return False

        if policy == V2_STRUCTURE_POLICY_VER9:
            return _v2_later_chain_contains_ddgg_pairs(
                conflict_pairs,
                later_centers,
            )

        remaining = [
            {
                int(value)
                for value in center.get("member_relative_offsets") or []
            }
            for center in conflict_centers
        ]
        available = [
            {
                int(value)
                for value in center.get("member_relative_offsets") or []
            }
            for center in later_centers
        ]
        for conflict_members in remaining:
            match = next(
                (
                    position
                    for position, member_set in enumerate(available)
                    if conflict_members
                    and member_set.issuperset(conflict_members)
                ),
                None,
            )
            if match is None:
                return False
            available.pop(match)
        return True

    # Hard protection is evaluated across every candidate cluster.  A prior
    # hard DD/GG explanation may be safely absorbed by the selected later
    # chain only under the explicit containment test above; all other hard
    # candidates remain visible to the audit/projector.
    retained_hard_violations: dict[int, list[str]] = {}
    for candidate_index, protection in candidate_protection_facts.items():
        raw_violations = [
            str(item) for item in protection.get("hard_structure_violations") or []
        ]
        if not raw_violations:
            continue
        retained = list(raw_violations)
        if (
            candidate_index != role_candidate_index
            and "center_dd_gg_overlap" in retained
            and "center_segment_count_gte_9" not in retained
            and int(candidates[candidate_index]["relative_start"])
            < int(role_candidate["relative_start"])
            and _later_role_explanation_absorbs_conflict(
                candidate_index,
                role_candidate_index,
            )
        ):
            retained.remove("center_dd_gg_overlap")
        if retained:
            retained_hard_violations[int(candidate_index)] = retained

    protection_indices = list(retained_hard_violations)
    if protection_indices and policy == V2_STRUCTURE_POLICY_LEGACY:
        # A role score is allowed to resolve ordinary sliding-window
        # ambiguity, but it cannot trade away a hard structural fact in the
        # selected candidate cluster.  Pick the candidate interpretation that
        # protects the largest available center member/extension envelope and
        # independent-center count; stable role order is only a tie-breaker.
        protected_candidates = [candidates[index] for index in protection_indices]
        first_candidate = max(
            protected_candidates,
            key=lambda candidate: (
                int(
                    (candidate.get("protection_facts") or {}).get(
                        "max_member_extension_count", 0
                    )
                ),
                int(
                    (candidate.get("protection_facts") or {}).get(
                        "independent_center_count", 0
                    )
                ),
                len(
                    retained_hard_violations.get(
                        next(
                            index
                            for index, row in enumerate(candidates)
                            if row is candidate
                        ),
                        [],
                    )
                ),
                *_role_order_tie_key(candidate),
            ),
        )

    protected_structure_violations = []
    for index in protection_indices:
        for violation in retained_hard_violations.get(index, []):
            if str(violation) not in protected_structure_violations:
                protected_structure_violations.append(str(violation))
    protected_max_member_extension_count = max(
        (
            int(candidate_protection_facts[index].get("max_member_extension_count") or 0)
            for index in protection_indices
        ),
        default=0,
    )
    protected_max_independent_center_count = max(
        (
            int(candidate_protection_facts[index].get("independent_center_count") or 0)
            for index in protection_indices
        ),
        default=0,
    )
    protected_candidate_indices = list(protection_indices)
    result["protected_structure_violations"] = list(protected_structure_violations)
    result["protected_max_member_extension_count"] = int(
        protected_max_member_extension_count
    )
    result["protected_max_independent_center_count"] = int(
        protected_max_independent_center_count
    )
    result["candidate_selection"]["hard_protection"] = {
        "protected_structure_violations": list(protected_structure_violations),
        "max_member_extension_count": int(protected_max_member_extension_count),
        "max_independent_center_count": int(protected_max_independent_center_count),
        "candidate_indices_with_hard_violation": list(protected_candidate_indices),
    }
    if protection_indices:
        result["candidate_selection"]["hard_protection"][
            "selected_relative_start"
        ] = int(first_candidate["relative_start"])
    result["candidate_selection"]["selected_relative_start"] = int(
        first_candidate["relative_start"]
    )
    result["candidate_selection"]["entry_relative_offsets"] = list(
        range(int(first_candidate["relative_start"]))
    )
    result["candidate_selection"]["selected_core_relative_offsets"] = list(
        range(
            int(first_candidate["relative_start"]),
            int(first_candidate["relative_end"]) + 1,
        )
    )
    result["candidate_selection"]["selected_core_fixed_bounds"] = {
        "zd": float(first_candidate["zd"]),
        "zg": float(first_candidate["zg"]),
    }
    result["candidate_selection"]["selected_protection_facts"] = dict(
        first_candidate.get("protection_facts") or {}
    )

    centers: list[dict[str, Any]] = []
    cursor = int(first_candidate["relative_start"])
    previous_bounds: tuple[float, float] | None = None
    while cursor <= count - 4:
        candidate = next_candidate(cursor, previous_bounds)
        if candidate is None:
            break
        extension_end = paired_extension_end(candidate)
        core_start = int(candidate["relative_start"])
        core_end = int(candidate["relative_end"])
        extension_offsets = list(range(core_end + 1, extension_end + 1))
        member_offsets = list(range(core_start, core_end + 1)) + extension_offsets
        member_rows = [ordered[offset] for offset in member_offsets]
        centers.append(
            {
                "center_id": int(len(centers)),
                "core_relative_offsets": list(range(core_start, core_end + 1)),
                "extension_relative_offsets": extension_offsets,
                "member_relative_offsets": member_offsets,
                "zd": float(candidate["zd"]),
                "zg": float(candidate["zg"]),
                "dd": float(min(_seg_low(row) for row in member_rows)),
                "gg": float(max(_seg_high(row) for row in member_rows)),
                "member_count": int(len(member_offsets)),
                "extension_pair_facts": list(
                    candidate.get("extension_pair_facts") or []
                ),
                "fixed_zd_zg": [float(candidate["zd"]), float(candidate["zg"])],
                "member_dd_gg": [
                    float(min(_seg_low(row) for row in member_rows)),
                    float(max(_seg_high(row) for row in member_rows)),
                ],
            }
        )
        previous_bounds = (float(candidate["zd"]), float(candidate["zg"]))
        cursor = int(extension_end) + 1
        if next_candidate(cursor, previous_bounds) is None:
            break

    if not centers:
        role_rows = [
            {"relative_offset": int(offset), "role": "connector", "center_id": None}
            for offset in relative_offsets
        ]
        result.update(
            {
                "valid": True,
                "reason": "no_independent_three_segment_core",
                "segment_roles": role_rows,
                "connector_relative_offsets": list(relative_offsets),
            }
        )
        return result

    role_rows = [
        {"relative_offset": int(offset), "role": "leave", "center_id": None}
        for offset in relative_offsets
    ]
    first_start = int(centers[0]["core_relative_offsets"][0])
    for offset in range(first_start):
        role_rows[offset]["role"] = "connector"
    for center in centers:
        center_id = int(center["center_id"])
        for offset in center["core_relative_offsets"]:
            role_rows[int(offset)].update(role="center_member", center_id=center_id)
        for offset in center["extension_relative_offsets"]:
            role_rows[int(offset)].update(role="center_extension", center_id=center_id)
    for previous, current in zip(centers, centers[1:]):
        previous_end = int(previous["member_relative_offsets"][-1])
        current_start = int(current["core_relative_offsets"][0])
        for offset in range(previous_end + 1, current_start):
            role_rows[offset]["role"] = "connector"

    connector_offsets = [
        int(row["relative_offset"])
        for row in role_rows
        if row["role"] == "connector"
    ]
    leave_offsets = [
        int(row["relative_offset"])
        for row in role_rows
        if row["role"] == "leave"
    ]
    terminal_leave_offsets = list(
        range(int(centers[-1]["member_relative_offsets"][-1]) + 1, count)
    )
    result.update(
        {
            "valid": True,
            "reason": None,
            "segment_roles": role_rows,
            "centers": centers,
            "connector_relative_offsets": connector_offsets,
            "leave_relative_offsets": leave_offsets,
            "terminal_leave_relative_offsets": terminal_leave_offsets,
        }
    )
    return result


def _detect_fixed_overlap_centers_in_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    honor_connectors: bool | None = None,
) -> list[dict[str, Any]]:
    """Detect fixed three-segment centers without pricing bridge segments.

    The generic audit path has no role labels.  A segment which only touches
    the current ``[ZD, ZG]`` and then exits it is therefore a connector/leave,
    not a center extension.  This keeps connector prices out of the center's
    member envelope; explicit role facts take precedence in
    ``_walk_structure_violations``.
    """
    ordered = _ordered_segments(rows)
    use_connector_guard = True if honor_connectors is None else bool(honor_connectors)
    centers: list[dict[str, Any]] = []
    cursor = 0
    while cursor <= len(ordered) - 3:
        found: tuple[int, int, float, float] | None = None
        for start in range(cursor, len(ordered) - 2):
            bounds = _overlap_bounds(ordered[start : start + 3])
            if bounds is None:
                continue
            zd, zg = bounds
            end = start + 2
            if use_connector_guard:
                while end + 1 < len(ordered):
                    candidate = ordered[end + 1]
                    if not _segment_overlaps_interval(candidate, zd=zd, zg=zg):
                        break
                    terminal = float(candidate.get("p2", _seg_low(candidate)))
                    if terminal < float(zd) or terminal > float(zg):
                        break
                    end += 1
            else:
                while end + 1 < len(ordered) and _segment_overlaps_interval(
                    ordered[end + 1], zd=zd, zg=zg
                ):
                    end += 1
            found = (start, end, float(zd), float(zg))
            break
        if found is None:
            break
        start, end, zd, zg = found
        members = ordered[start : end + 1]
        centers.append(
            {
                "center_id": int(len(centers)),
                "start_pos": int(start),
                "end_pos": int(end),
                "start_seg_idx": int(members[0]["idx"]),
                "end_seg_idx": int(members[-1]["idx"]),
                "segment_indices": [int(row["idx"]) for row in members],
                "segment_count": int(len(members)),
                "zd": float(zd),
                "zg": float(zg),
                "dd": float(min(_seg_low(row) for row in members)),
                "gg": float(max(_seg_high(row) for row in members)),
            }
        )
        cursor = end + 1
    return centers


def _center_member_rows(
    center: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Return only effective center members, excluding connector/leave rows."""
    def values_from_fields(*fields: str) -> set[int]:
        values: set[int] = set()
        for field in fields:
            raw = center.get(field)
            if isinstance(raw, (list, tuple, set)):
                values.update(int(value) for value in raw)
            elif raw is not None:
                values.add(int(raw))
        return values

    explicit_members = values_from_fields(
        "member_global_indices", "extension_global_indices"
    )
    member_indices = (
        explicit_members
        if explicit_members
        else values_from_fields("segment_indices")
    )
    excluded = values_from_fields(
        "connector_segment_indices",
        "connector_global_indices",
        "leave_segment_indices",
        "leave_global_indices",
        "leave_seg_idx",
    )
    return [
        segment_by_idx[idx]
        for idx in member_indices
        if idx in segment_by_idx and idx not in excluded
    ]


def _center_dd_gg(
    center: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[float, float] | None:
    """Compute the full member envelope, never using connector/leave prices."""
    members = _center_member_rows(center, segment_by_idx)
    if not members:
        return None
    return (
        float(min(_seg_low(row) for row in members)),
        float(max(_seg_high(row) for row in members)),
    )


def _walk_structure_violations(
    segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    *,
    source_centers: Sequence[Mapping[str, Any]] | None = None,
) -> list[str]:
    """Return hard L0 walk violations using explicit effective center facts."""
    raw_indices = [int(idx) for idx in segment_indices]
    domain_indices = [idx for idx in raw_indices if idx in segment_by_idx]
    domain_set = set(domain_indices)
    rows = [segment_by_idx[idx] for idx in domain_indices]
    violations: list[str] = []
    if any(right != left + 1 for left, right in zip(raw_indices, raw_indices[1:])):
        violations.append("walk_segment_indices_not_contiguous")
    if len(domain_indices) < 3:
        violations.append("walk_segment_count_lt_3")
    elif len(domain_indices) % 2 == 0:
        violations.append("walk_segment_count_even")

    if source_centers is None:
        centers: list[Mapping[str, Any]] = _detect_fixed_overlap_centers_in_rows(
            rows, honor_connectors=True
        )
    else:
        # ``[]`` is an explicit zero-center fact; do not rescan the connector
        # prices and rediscover a sliding-window center.
        centers = []
        for raw_center in source_centers:
            members = [
                int(row["idx"])
                for row in _center_member_rows(raw_center, segment_by_idx)
                if int(row["idx"]) in domain_set
            ]
            if not members:
                continue
            scoped = dict(raw_center)
            scoped["segment_indices"] = members
            scoped["member_global_indices"] = members
            scoped["extension_global_indices"] = []
            scoped["connector_global_indices"] = []
            scoped["leave_global_indices"] = []
            centers.append(scoped)

    if any(len(_center_member_rows(center, segment_by_idx)) >= 9 for center in centers):
        violations.append("center_segment_count_gte_9")
    envelopes = [
        envelope
        for center in centers
        if (envelope := _center_dd_gg(center, segment_by_idx)) is not None
    ]
    for left_pos, (left_low, left_high) in enumerate(envelopes):
        for right_low, right_high in envelopes[left_pos + 1 :]:
            if _price_ranges_overlap(
                left_low=left_low,
                left_high=left_high,
                right_low=right_low,
                right_high=right_high,
            ):
                violations.append("center_dd_gg_overlap")
                return list(dict.fromkeys(violations))
    return list(dict.fromkeys(violations))


def _l0_v2_hard_structure_violations(
    candidate: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    policy: str = V2_STRUCTURE_POLICY_LEGACY,
    role_payload: Mapping[str, Any] | None = None,
    _open_role_observation: bool = False,
) -> list[str] | None:
    """Return hard structural failures for one complete L0 candidate.

    This is intentionally owned by the L0 classifier so terminal candidate
    generation can use the v2 role parser without importing final-audit or
    final-repair modules.  ``None`` means the candidate cannot be judged and
    must be rejected closed; an empty list is an explicitly hard-clean walk.
    Center envelopes are built from v2 member/extension roles only, so
    connector and leave prices cannot participate in DD/GG checks.
    """
    policy = _validate_v2_structure_policy(policy)
    try:
        indices = [int(value) for value in candidate.get("segment_indices") or []]
    except (TypeError, ValueError):
        return None
    if role_payload and role_payload.get("formal_eligible") is False and not _open_role_observation:
        return None
    if _open_role_observation and (
        policy != V2_STRUCTURE_POLICY_VER9
        or not role_payload
        or role_payload.get("evidence_scope") != "open_role_observation_only"
        or role_payload.get("formal_eligible") is not False
    ):
        return None
    if len(indices) < 3 or (len(indices) % 2 == 0 and not _open_role_observation):
        return None
    if len(set(indices)) != len(indices):
        return None
    if any(idx not in segment_by_idx for idx in indices):
        return None
    if indices != list(range(indices[0], indices[-1] + 1)):
        return None

    rows: list[dict[str, Any]] = []
    for idx in indices:
        row = dict(segment_by_idx[idx])
        row.setdefault("idx", int(idx))
        rows.append(row)
    if role_payload is None:
        try:
            role_payload = _detect_complete_walk_internal_centers_v2(rows, policy=policy)
        except (KeyError, TypeError, ValueError, IndexError):
            return None
    if not bool(role_payload.get("valid")):
        return None

    centers: list[dict[str, Any]] = []
    for raw_center in role_payload.get("centers") or []:
        if not isinstance(raw_center, Mapping):
            return None
        try:
            member_offsets = [int(value) for value in raw_center.get("member_relative_offsets") or []]
            core_offsets = [int(value) for value in raw_center.get("core_relative_offsets") or []]
            extension_offsets = [int(value) for value in raw_center.get("extension_relative_offsets") or []]
        except (TypeError, ValueError):
            return None
        all_offsets = [*member_offsets, *core_offsets, *extension_offsets]
        if not member_offsets or any(offset < 0 or offset >= len(indices) for offset in all_offsets):
            return None
        if any(offset not in member_offsets for offset in [*core_offsets, *extension_offsets]):
            return None
        member_indices = [int(indices[offset]) for offset in member_offsets]
        centers.append(
            {
                "center_id": int(raw_center.get("center_id", len(centers))),
                "segment_indices": member_indices,
                "member_global_indices": member_indices,
                "extension_global_indices": [int(indices[offset]) for offset in extension_offsets],
                "connector_global_indices": [
                    int(indices[offset])
                    for offset in role_payload.get("connector_relative_offsets") or []
                    if 0 <= int(offset) < len(indices)
                ],
                "leave_global_indices": [
                    int(indices[offset])
                    for offset in [
                        *(role_payload.get("leave_relative_offsets") or []),
                        *(role_payload.get("terminal_leave_relative_offsets") or []),
                    ]
                    if 0 <= int(offset) < len(indices)
                ],
                "segment_count": int(len(member_indices)),
            }
        )

    violations: list[str] = []
    if policy == V2_STRUCTURE_POLICY_VER9:
        try:
            if initial_extreme_segment_witnesses(rows, list(role_payload.get("centers") or [])):
                violations.append(INITIAL_EXTREME_OVERLAP_FAILURE)
        except (KeyError, TypeError, ValueError, IndexError):
            return None
    for value in role_payload.get("protected_structure_violations") or []:
        value = str(value)
        if value in L0_V2_HARD_STRUCTURE_ISSUES and value not in violations:
            violations.append(value)
    try:
        for value in _walk_structure_violations(
            indices,
            segment_by_idx,
            source_centers=centers,
        ):
            value = str(value)
            if value in L0_V2_HARD_STRUCTURE_ISSUES and value not in violations:
                violations.append(value)
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    return violations


def _l0_v2_candidate_is_hard_clean(
    candidate: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> bool:
    return _l0_v2_hard_structure_violations(
        candidate,
        segment_by_idx=segment_by_idx,
    ) == []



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
    paired_extension_members: bool = False,
    allow_failed_breakout_return: bool = False,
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
            if paired_extension_members:
                # L1 extension membership is bilateral: neither half of a
                # candidate pair is committed until both consecutive segs
                # touch the fixed core interval.  A failed or incomplete pair
                # leaves ``scan_pos`` on its first seg so it becomes the leave
                # and the next-center search resumes from that same seg.
                member_rows = local_segments[start_local_pos : end_local_pos + 1]
                member_dd = min(_seg_low(row) for row in member_rows)
                member_gg = max(_seg_high(row) for row in member_rows)
                while scan_pos + 1 < len(local_segments):
                    pair = local_segments[scan_pos : scan_pos + 2]
                    pair_facts = fixed_core_pair_facts(
                        pair[0], pair[1],
                        zd=float(candidate["zd"]),
                        zg=float(candidate["zg"]),
                        member_dd=member_dd,
                        member_gg=member_gg,
                        walk_direction=parent_first_segment_direction,
                        allow_failed_breakout_return=bool(
                            allow_failed_breakout_return
                        ),
                    )
                    if not pair_facts["accepted"]:
                        break
                    extension_indices.extend(int(segment["idx"]) for segment in pair)
                    member_dd = float(pair_facts["post_pair_member_dd"])
                    member_gg = float(pair_facts["post_pair_member_gg"])
                    scan_pos += 2
            else:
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
                "rule": (
                    f"first_{minimum_core_count}_segment_core_then_extend_by_complete_"
                    "two_segment_pairs_touching_fixed_center"
                    if paired_extension_members
                    else f"first_{minimum_core_count}_segment_core_then_extend_while_each_next_segment_overlaps_fixed_center"
                ),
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
            "oscillation": (
                "append_only_complete_two_segment_pairs_when_both_touch_fixed_zd_zg"
                if paired_extension_members
                else "extend_current_center_while_each_next_segment_overlaps_fixed_zd_zg"
            ),
            "extension_membership": (
                "complete_consecutive_two_segment_pair_both_touch_fixed_zd_zg"
                if paired_extension_members
                else "each_next_segment_individually_overlaps_fixed_zd_zg"
            ),
            "new_center": (
                "failed_or_incomplete_pair_first_segment_is_leave_and_next_search_origin"
                if paired_extension_members
                else "only_after_first_non_overlapping_segment_then_rescan"
            ),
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

    residual_upgrade_a_boundary_rebalance_events: list[dict[str, Any]] = []

    def rebalance_parent_residual_before_upgrade_a(
        rows: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Rephase one residual/Upgrade-A producer boundary by two segments.

        Upgrade-A splitting freezes the complex-center children before the
        adjacent parent residual is considered.  That can leave an otherwise
        valid pair two segments out of phase.  Correct only that producer-local
        dependency: the residual must be immediately followed by one of the
        same parent's Upgrade-A children, and exactly one +/-2 alternative must
        improve the pair's endpoint quality while preserving every hard walk
        invariant.  There is deliberately no 3/5/7/9 length cap here; a clean
        odd walk may be longer.
        """

        adjusted = [dict(row) for row in rows]

        def candidate_for(indices: Sequence[int]) -> dict[str, Any] | None:
            values = segment_indices_present(indices)
            if len(values) < 3 or len(values) % 2 == 0:
                return None
            candidate = _legal_simple_walk_candidate(
                {"center_id": -1, "parent_trend_id": -1},
                values,
                segment_by_idx,
                start_offset=0,
                segment_count=len(values),
            )
            if candidate is None:
                return None
            if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                return None
            if not _l0_v2_candidate_is_hard_clean(
                candidate,
                segment_by_idx=segment_by_idx,
            ):
                return None
            return candidate

        def pair_quality(
            left_candidate: Mapping[str, Any],
            right_candidate: Mapping[str, Any],
        ) -> tuple[int, int]:
            return (
                int(left_candidate.get("strict_endpoint_extreme_score") or 0)
                + int(right_candidate.get("strict_endpoint_extreme_score") or 0),
                int(left_candidate.get("endpoint_extreme_score") or 0)
                + int(right_candidate.get("endpoint_extreme_score") or 0),
            )

        for position in range(len(adjusted) - 1):
            left = adjusted[position]
            right = adjusted[position + 1]
            if str(left.get("source_type") or "") != "parent_residual":
                continue
            if str(right.get("source_type") or "") != "upgrade_a_split":
                continue
            if int(left.get("parent_trend_id", -1)) != int(
                right.get("parent_trend_id", -2)
            ):
                continue

            left_indices = segment_indices_present(left.get("segment_indices") or [])
            right_indices = segment_indices_present(right.get("segment_indices") or [])
            if (
                not left_indices
                or not right_indices
                or left_indices[-1] + 1 != right_indices[0]
            ):
                continue
            old_left = candidate_for(left_indices)
            old_right = candidate_for(right_indices)
            if old_left is None or old_right is None:
                continue
            if (
                str(old_left.get("direction") or "")
                != str(left.get("direction") or "")
                or str(old_right.get("direction") or "")
                != str(right.get("direction") or "")
            ):
                continue
            old_quality = pair_quality(old_left, old_right)
            combined = [*left_indices, *right_indices]
            alternatives: list[
                tuple[int, dict[str, Any], dict[str, Any], tuple[int, int]]
            ] = []
            for shift in (-2, 2):
                new_left_count = len(left_indices) + int(shift)
                new_right_count = len(combined) - new_left_count
                if (
                    new_left_count < 3
                    or new_right_count < 3
                    or new_left_count % 2 == 0
                    or new_right_count % 2 == 0
                ):
                    continue
                new_left = candidate_for(combined[:new_left_count])
                new_right = candidate_for(combined[new_left_count:])
                if new_left is None or new_right is None:
                    continue
                if (
                    str(new_left.get("direction") or "")
                    != str(left.get("direction") or "")
                    or str(new_right.get("direction") or "")
                    != str(right.get("direction") or "")
                ):
                    continue
                new_quality = pair_quality(new_left, new_right)
                if new_quality <= old_quality:
                    continue
                alternatives.append((int(shift), new_left, new_right, new_quality))

            # Ambiguous alternatives are evidence that endpoint quality alone
            # cannot identify the producer boundary.  Leave them unchanged.
            if len(alternatives) != 1:
                continue
            shift, new_left, new_right, new_quality = alternatives[0]
            old_ranges = [
                [int(left_indices[0]), int(left_indices[-1])],
                [int(right_indices[0]), int(right_indices[-1])],
            ]
            original_left_indices = list(left_indices)
            original_right_indices = list(right_indices)
            for row, candidate, role, original_indices in (
                (
                    left,
                    new_left,
                    "parent_residual_rephased_before_upgrade_a",
                    original_left_indices,
                ),
                (
                    right,
                    new_right,
                    "upgrade_a_rephased_after_parent_residual",
                    original_right_indices,
                ),
            ):
                indices = [int(value) for value in candidate["segment_indices"]]
                start_price, end_price = endpoints(indices[0], indices[-1])
                row.update(
                    {
                        "start_seg_idx": int(indices[0]),
                        "end_seg_idx": int(indices[-1]),
                        "segment_indices": indices,
                        "segment_count": int(len(indices)),
                        "start_point_pos": int(indices[0]) - 1,
                        "end_point_pos": int(indices[-1]),
                        "start_price": float(start_price),
                        "end_price": float(end_price),
                        "direction": str(candidate["direction"]),
                        "strict_endpoint_extreme_score": int(
                            candidate.get("strict_endpoint_extreme_score") or 0
                        ),
                        "strict_endpoint_extreme_level": str(
                            candidate.get("strict_endpoint_extreme_level") or ""
                        ),
                        "endpoint_extreme_score": int(
                            candidate.get("endpoint_extreme_score") or 0
                        ),
                        "residual_upgrade_a_rebalance_applied": True,
                        "residual_upgrade_a_rebalance_role": str(role),
                        "residual_upgrade_a_rebalance_original_segment_indices": original_indices,
                    }
                )

            event_id = len(residual_upgrade_a_boundary_rebalance_events)
            event = {
                "event_type": "residual_upgrade_a_boundary_rebalance",
                "event_id": int(event_id),
                "parent_trend_id": int(left["parent_trend_id"]),
                "source_stage1_trend_ids": [
                    int(left["stage1_trend_id"]),
                    int(right["stage1_trend_id"]),
                ],
                "source_ranges": old_ranges,
                "replacement_ranges": [
                    [int(new_left["start_seg_idx"]), int(new_left["end_seg_idx"])],
                    [int(new_right["start_seg_idx"]), int(new_right["end_seg_idx"])],
                ],
                "boundary_shift": int(shift),
                "old_endpoint_quality": list(old_quality),
                "new_endpoint_quality": list(new_quality),
                "outside_parent_boundary_unchanged": True,
                "hard_structure_validator": "l0_complete_walk_internal_centers_v2",
                "rule": "unique_plus_or_minus_two_parent_residual_to_upgrade_a_rephase_with_strictly_better_endpoint_quality",
            }
            residual_upgrade_a_boundary_rebalance_events.append(event)
            left["residual_upgrade_a_rebalance_event_id"] = int(event_id)
            right["residual_upgrade_a_rebalance_event_id"] = int(event_id)

        return adjusted

    stage1_trends = rebalance_parent_residual_before_upgrade_a(stage1_trends)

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
            "residual_upgrade_a_boundary_rebalance": "same_parent_parent_residual_followed_by_upgrade_a_child_may_shift_one_boundary_by_exactly_two_segments_only_when_one_unique_hard_clean_direction_preserving_candidate_strictly_improves_endpoint_quality",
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
        "residual_upgrade_a_boundary_rebalance_count": int(
            len(residual_upgrade_a_boundary_rebalance_events)
        ),
        "stage1_trends": stage1_trends,
        "residual_upgrade_a_boundary_rebalance_events": residual_upgrade_a_boundary_rebalance_events,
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

    stage1_rows = [dict(value) for value in stage1_payload.get("stage1_trends") or []]

    def retract_false_role_conflict_cuts(
        *,
        source_row: Mapping[str, Any],
        source_blocks: Sequence[Mapping[str, Any]],
        trend_position: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """Undo only a producer-local GG/DD split disproved by v2 roles.

        This is deliberately a Stage3 producer correction, not a scan of
        arbitrary final walks.  The first three children must belong to the
        same pending-GGDD parent and both removed cuts must lie inside one
        complete v2 connector/center/leave role span.
        """
        blocks = [dict(value) for value in source_blocks]
        if str(source_row.get("source_type") or "") != "parent_residual":
            return blocks, None
        if len(blocks) < 3 or int(trend_position) <= 0:
            return blocks, None
        protected_fields = (
            "pending",
            "blocked",
            "projection_blocked",
            "is_pending",
            "is_blocked",
            "created_by_repair_event_id",
        )
        if any(source_row.get(field) not in (None, False, "", [], (), {}) for field in protected_fields):
            return blocks, None
        first_three = blocks[:3]
        if any(
            value.get(field) not in (None, False, "", [], (), {})
            for value in first_three
            for field in protected_fields
        ):
            return blocks, None
        source_start = int(source_row.get("start_seg_idx", -1))
        if int(first_three[0].get("start_seg_idx", -2)) != source_start:
            return blocks, None
        counts = [int(value.get("segment_count") or 0) for value in first_three]
        if any(count < 3 or count % 2 == 0 for count in counts):
            return blocks, None
        child_directions = [str(value.get("direction") or "") for value in first_three]
        if child_directions[0] != child_directions[2] or child_directions[0] == child_directions[1]:
            return blocks, None
        combined_indices = [
            int(index)
            for value in first_three
            for index in value.get("segment_indices") or []
        ]
        if not combined_indices or combined_indices != list(
            range(combined_indices[0], combined_indices[-1] + 1)
        ):
            return blocks, None
        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": int(source_row.get("parent_trend_id", -1))},
            combined_indices,
            segment_by_idx,
            0,
            len(combined_indices),
        )
        if candidate is None:
            return blocks, None
        source_direction = str(source_row.get("direction") or "")
        if str(candidate.get("direction") or "") != source_direction:
            return blocks, None
        if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
            return blocks, None
        if not _l0_v2_candidate_is_hard_clean(candidate, segment_by_idx=segment_by_idx):
            return blocks, None
        legacy_violations = _walk_structure_violations(
            combined_indices,
            segment_by_idx,
            source_centers=None,
        )
        if set(str(value) for value in legacy_violations) != {"center_dd_gg_overlap"}:
            return blocks, None
        role_payload = _detect_complete_walk_internal_centers_v2(
            [segment_by_idx[index] for index in combined_indices]
        )
        if not bool(role_payload.get("valid")) or len(role_payload.get("centers") or []) != 1:
            return blocks, None
        connector_offsets = [
            int(value) for value in role_payload.get("connector_relative_offsets") or []
        ]
        if connector_offsets != [0, 1, 2]:
            return blocks, None
        roles = {
            int(value["relative_offset"]): str(value.get("role") or "")
            for value in role_payload.get("segment_roles") or []
            if isinstance(value, Mapping) and value.get("relative_offset") is not None
        }
        if set(roles) != set(range(len(combined_indices))):
            return blocks, None
        cut_offsets = [counts[0] - 1, counts[0] + counts[1] - 1]
        if any(
            roles.get(offset) == "leave" and roles.get(offset + 1) == "connector"
            for offset in cut_offsets
        ):
            return blocks, None

        left_direction = str(stage1_rows[int(trend_position) - 1].get("direction") or "")
        if len(blocks) > 3:
            right_direction = str(blocks[3].get("direction") or "")
        elif int(trend_position) + 1 < len(stage1_rows):
            right_direction = str(stage1_rows[int(trend_position) + 1].get("direction") or "")
        else:
            return blocks, None
        if left_direction == source_direction or right_direction == source_direction:
            return blocks, None

        merged = {
            "block_id": 0,
            "label": f"{source_row['label']}.G0",
            "start_seg_idx": int(candidate["start_seg_idx"]),
            "end_seg_idx": int(candidate["end_seg_idx"]),
            "segment_indices": list(combined_indices),
            "segment_count": int(len(combined_indices)),
            "direction": source_direction,
            "start_price": float(
                segment_by_idx[combined_indices[0]].get(
                    "p1", _seg_low(segment_by_idx[combined_indices[0]])
                )
            ),
            "end_price": float(
                segment_by_idx[combined_indices[-1]].get(
                    "p2", _seg_high(segment_by_idx[combined_indices[-1]])
                )
            ),
            "start_is_expected_extreme": bool(candidate.get("start_is_expected_extreme")),
            "end_is_expected_extreme": bool(candidate.get("end_is_expected_extreme")),
            "strict_endpoint_extreme_score": int(candidate.get("strict_endpoint_extreme_score") or 0),
            "strict_endpoint_extreme_level": str(candidate.get("strict_endpoint_extreme_level") or ""),
            "pivot_window_count": int(candidate.get("pivot_window_count") or 0),
        }
        replacement = [merged, *[dict(value) for value in blocks[3:]]]
        for block_id, value in enumerate(replacement):
            value["block_id"] = int(block_id)
            value["label"] = f"{source_row['label']}.G{block_id}"
        original_ranges = [
            [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
            for value in blocks
        ]
        replacement_ranges = [
            [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
            for value in replacement
        ]
        proof = {
            "repair_event_id": (
                f"red-parent-role-cut-retract-"
                f"{int(combined_indices[0])}-{int(combined_indices[-1])}"
            ),
            "repair_type": "red_parent_role_cut_retract",
            "event_source_type": "red_parent_role_cut_retract",
            "producer_event_type": "pending_ggdd_red_parent_split",
            "producer_event_id": (
                f"red-parent-{int(source_row.get('stage1_trend_id', -1))}-"
                f"{source_start}-{int(source_row.get('end_seg_idx', -1))}"
            ),
            "event_range": [int(combined_indices[0]), int(combined_indices[-1])],
            "source_range": [int(combined_indices[0]), int(combined_indices[-1])],
            "source_ranges": original_ranges[:3],
            "replacement_ranges": replacement_ranges[:1],
            "deleted_cut_indices": [
                int(first_three[0]["end_seg_idx"]),
                int(first_three[1]["end_seg_idx"]),
            ],
            "preserved_producer_ranges": replacement_ranges[1:],
            "legacy_violations": ["center_dd_gg_overlap"],
            "v2_center_count": 1,
            "v2_connector_relative_offsets": connector_offsets,
            "v2_segment_roles": [dict(value) for value in role_payload.get("segment_roles") or []],
            "external_directions": [left_direction, right_direction],
            "source_units_snapshot": [dict(value) for value in first_three],
            "selected_blocks_pre_freeze": [dict(merged)],
            "frozen_created_here": True,
        }
        return replacement, proof

    def retract_unchanged_parent_minimal_five_child_prefix_cuts(
        *,
        source_row: Mapping[str, Any],
        source_blocks: Sequence[Mapping[str, Any]],
        trend_position: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """Undo the two false prefix cuts of one minimal five-child producer.

        The producer identity is structural: an unchanged pending-GGDD parent
        must have been covered by exactly five three-segment A-B-A-B-A walks.
        Only the first A-B-A prefix is reclaimed, and only after the complete
        producer proves that prefix is one hard-clean, single-center walk.
        """
        blocks = [dict(value) for value in source_blocks]
        if str(source_row.get("source_type") or "") != "unchanged_parent":
            return blocks, None
        if len(blocks) != 5 or int(trend_position) <= 0:
            return blocks, None

        protected_fields = (
            "pending",
            "blocked",
            "projection_blocked",
            "is_pending",
            "is_blocked",
            "created_by_repair_event_id",
        )
        if any(
            source_row.get(field) not in (None, False, "", [], (), {})
            for field in protected_fields
        ):
            return blocks, None
        if any(
            value.get(field) not in (None, False, "", [], (), {})
            for value in blocks
            for field in protected_fields
        ):
            return blocks, None
        if [int(value.get("segment_count") or 0) for value in blocks] != [3] * 5:
            return blocks, None

        source_start = int(source_row.get("start_seg_idx", -1))
        source_end = int(source_row.get("end_seg_idx", -1))
        if (
            int(blocks[0].get("start_seg_idx", -2)) != source_start
            or int(blocks[-1].get("end_seg_idx", -2)) != source_end
        ):
            return blocks, None
        child_indices = [
            [int(index) for index in value.get("segment_indices") or []]
            for value in blocks
        ]
        if any(len(indices) != 3 for indices in child_indices):
            return blocks, None
        all_indices = [index for indices in child_indices for index in indices]
        if not all_indices or all_indices != list(range(source_start, source_end + 1)):
            return blocks, None

        source_direction = str(source_row.get("direction") or "")
        opposite_direction = "down" if source_direction == "up" else "up" if source_direction == "down" else ""
        child_directions = [str(value.get("direction") or "") for value in blocks]
        if not opposite_direction or child_directions != [
            source_direction,
            opposite_direction,
            source_direction,
            opposite_direction,
            source_direction,
        ]:
            return blocks, None
        left_direction = str(stage1_rows[int(trend_position) - 1].get("direction") or "")
        if left_direction != opposite_direction:
            return blocks, None

        prefix = blocks[:3]
        prefix_indices = [index for indices in child_indices[:3] for index in indices]
        candidate = _legal_simple_walk_candidate(
            {
                "center_id": -1,
                "parent_trend_id": int(source_row.get("parent_trend_id", -1)),
            },
            prefix_indices,
            segment_by_idx,
            0,
            len(prefix_indices),
        )
        if candidate is None:
            return blocks, None
        if str(candidate.get("direction") or "") != source_direction:
            return blocks, None
        if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
            return blocks, None
        if int(candidate.get("strict_endpoint_extreme_score") or 0) != 2:
            return blocks, None
        if not _l0_v2_candidate_is_hard_clean(candidate, segment_by_idx=segment_by_idx):
            return blocks, None

        role_payload = _detect_complete_walk_internal_centers_v2(
            [segment_by_idx[index] for index in prefix_indices]
        )
        centers_v2 = [
            dict(value)
            for value in role_payload.get("centers") or []
            if isinstance(value, Mapping)
        ]
        if not bool(role_payload.get("valid")) or len(centers_v2) != 1:
            return blocks, None
        member_count = int(centers_v2[0].get("member_count") or 0)
        if member_count <= 0 or member_count >= 9:
            return blocks, None

        repair_event_id = (
            f"unchanged-parent-five-child-prefix-retract-"
            f"{prefix_indices[0]}-{prefix_indices[-1]}"
        )
        merged = {
            "block_id": 0,
            "label": f"{source_row['label']}.G0",
            "start_seg_idx": int(candidate["start_seg_idx"]),
            "end_seg_idx": int(candidate["end_seg_idx"]),
            "segment_indices": list(prefix_indices),
            "segment_count": int(len(prefix_indices)),
            "direction": source_direction,
            "start_price": float(
                segment_by_idx[prefix_indices[0]].get(
                    "p1", _seg_low(segment_by_idx[prefix_indices[0]])
                )
            ),
            "end_price": float(
                segment_by_idx[prefix_indices[-1]].get(
                    "p2", _seg_high(segment_by_idx[prefix_indices[-1]])
                )
            ),
            "start_is_expected_extreme": bool(candidate.get("start_is_expected_extreme")),
            "end_is_expected_extreme": bool(candidate.get("end_is_expected_extreme")),
            "strict_endpoint_extreme_score": int(candidate.get("strict_endpoint_extreme_score") or 0),
            "strict_endpoint_extreme_level": str(candidate.get("strict_endpoint_extreme_level") or ""),
            "pivot_window_count": int(candidate.get("pivot_window_count") or 0),
            "decision_asof_seg_idx": int(source_end),
            "confirmation_l0_seg_idx": int(source_end),
            "created_by_repair_event_id": repair_event_id,
            "created_by_repair_type": "unchanged_parent_minimal_five_child_prefix_retract",
        }
        replacement = [merged, *[dict(value) for value in blocks[3:]]]
        for block_id, value in enumerate(replacement):
            value["block_id"] = int(block_id)
            value["label"] = f"{source_row['label']}.G{block_id}"

        original_ranges = [
            [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
            for value in blocks
        ]
        replacement_ranges = [
            [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
            for value in replacement
        ]
        proof = {
            "repair_event_id": repair_event_id,
            "repair_type": "unchanged_parent_minimal_five_child_prefix_retract",
            "event_source_type": "unchanged_parent_minimal_five_child_prefix_retract",
            "producer_event_type": "pending_ggdd_red_parent_split",
            "producer_event_id": (
                f"red-parent-{int(source_row.get('stage1_trend_id', -1))}-"
                f"{source_start}-{source_end}"
            ),
            "producer_range": [int(source_start), int(source_end)],
            "event_range": [int(prefix_indices[0]), int(prefix_indices[-1])],
            "source_range": [int(prefix_indices[0]), int(prefix_indices[-1])],
            "source_ranges": original_ranges[:3],
            "replacement_ranges": replacement_ranges[:1],
            "deleted_cut_indices": [
                int(prefix[0]["end_seg_idx"]),
                int(prefix[1]["end_seg_idx"]),
            ],
            "preserved_producer_ranges": replacement_ranges[1:],
            "outside_producer_cuts_unchanged": True,
            "source_child_segment_counts": [3, 3, 3, 3, 3],
            "source_child_directions": child_directions,
            "source_units_snapshot": [dict(value) for value in blocks],
            "selected_blocks_pre_freeze": [dict(merged)],
            "decision_asof": int(source_end),
            "decision_asof_seg_idx": int(source_end),
            "confirmation_l0_seg_idx": int(source_end),
            "v2_facts": {
                "valid": True,
                "center_count": 1,
                "effective_member_count": int(member_count),
                "connector_relative_offsets": [
                    int(value) for value in role_payload.get("connector_relative_offsets") or []
                ],
                "terminal_leave_relative_offsets": [
                    int(value) for value in role_payload.get("terminal_leave_relative_offsets") or []
                ],
                "centers": centers_v2,
                "segment_roles": [
                    dict(value) for value in role_payload.get("segment_roles") or []
                ],
            },
            "frozen_created_here": True,
        }
        return replacement, proof

    def retract_false_role_conflict_suffix_cuts(
        *,
        source_row: Mapping[str, Any],
        source_blocks: Sequence[Mapping[str, Any]],
        trend_position: int,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """Reclaim only a qualifying producer's proper three-child suffix.

        The existing first-three-child correction above has priority and is
        intentionally left unchanged.  This companion rule is narrower in a
        different direction: the producer must have children before the
        suffix, and only its final three continuous odd children may be
        merged.  A complete v2 role parse then decides whether the last
        center has actually produced a terminal BSP.  Connector and leave
        prices are never used as center DD/GG facts.
        """
        blocks = [dict(value) for value in source_blocks]
        source_type = str(source_row.get("source_type") or "")
        if source_type not in red_source_types:
            return blocks, None
        if len(blocks) <= 3:
            return blocks, None
        protected_fields = (
            "pending",
            "blocked",
            "projection_blocked",
            "is_pending",
            "is_blocked",
            "created_by_repair_event_id",
        )
        if any(
            source_row.get(field) not in (None, False, "", [], (), {})
            for field in protected_fields
        ):
            return blocks, None

        suffix = blocks[-3:]
        if any(
            value.get(field) not in (None, False, "", [], (), {})
            for value in suffix
            for field in protected_fields
        ):
            return blocks, None
        suffix_counts = [int(value.get("segment_count") or 0) for value in suffix]
        if any(count < 3 or count % 2 == 0 for count in suffix_counts):
            return blocks, None
        suffix_directions = [str(value.get("direction") or "") for value in suffix]
        if not (
            suffix_directions[0] == suffix_directions[2]
            and suffix_directions[0] != suffix_directions[1]
        ):
            return blocks, None

        suffix_indices = [
            int(index)
            for value in suffix
            for index in value.get("segment_indices") or []
        ]
        if not suffix_indices or suffix_indices != list(
            range(suffix_indices[0], suffix_indices[-1] + 1)
        ):
            return blocks, None
        if suffix_indices[-1] != int(source_row.get("end_seg_idx", -1)):
            return blocks, None

        candidate = _legal_simple_walk_candidate(
            {
                "center_id": -1,
                "parent_trend_id": int(source_row.get("parent_trend_id", -1)),
            },
            suffix_indices,
            segment_by_idx,
            0,
            len(suffix_indices),
        )
        if candidate is None:
            return blocks, None
        source_direction = str(source_row.get("direction") or "")
        if str(candidate.get("direction") or "") != source_direction:
            return blocks, None
        if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
            return blocks, None
        if not _l0_v2_candidate_is_hard_clean(
            candidate,
            segment_by_idx=segment_by_idx,
        ):
            return blocks, None

        role_payload = _detect_complete_walk_internal_centers_v2(
            [segment_by_idx[index] for index in suffix_indices]
        )
        if not bool(role_payload.get("valid")):
            return blocks, None
        centers_v2 = [
            dict(value)
            for value in role_payload.get("centers") or []
            if isinstance(value, Mapping)
        ]
        if not centers_v2:
            return blocks, None

        last_center = centers_v2[-1]
        member_dd_gg = last_center.get("member_dd_gg")
        if not isinstance(member_dd_gg, (list, tuple)) or len(member_dd_gg) != 2:
            return blocks, None
        try:
            member_dd = float(member_dd_gg[0])
            member_gg = float(member_dd_gg[1])
        except (TypeError, ValueError):
            return blocks, None
        if member_dd > member_gg:
            return blocks, None

        terminal_offsets = [
            int(offset)
            for offset in role_payload.get("terminal_leave_relative_offsets") or []
            if 0 <= int(offset) < len(suffix_indices)
        ]
        walk_direction = str(role_payload.get("walk_direction") or "")
        if walk_direction not in {"up", "down"}:
            return blocks, None

        def terminal_bsp_facts() -> dict[str, Any]:
            """Find the first leave exit and first reverse confirmation.

            The DD/GG threshold is the last v2 center's effective member
            envelope.  Once a same-direction leave exits that envelope, the
            first reverse-direction segment is the only confirmation checked:
            touching or returning to the envelope means no terminal BSP.
            """
            opposite = "down" if walk_direction == "up" else "up"
            leave_offset: int | None = None
            leave_row: Mapping[str, Any] | None = None
            for offset in terminal_offsets:
                row = segment_by_idx[suffix_indices[offset]]
                if _segment_direction_label(row) != walk_direction:
                    continue
                endpoint = float(row.get("p2", 0.0))
                exits = endpoint > member_gg if walk_direction == "up" else endpoint < member_dd
                if exits:
                    leave_offset = int(offset)
                    leave_row = row
                    break

            facts: dict[str, Any] = {
                "has_terminal_bsp": False,
                "threshold_member_dd_gg": [float(member_dd), float(member_gg)],
                "walk_direction": walk_direction,
                "terminal_leave_relative_offsets": list(terminal_offsets),
                "terminal_leave_count": int(len(terminal_offsets)),
                "first_exit_relative_offset": leave_offset,
                "first_exit_seg_idx": (
                    int(suffix_indices[leave_offset]) if leave_offset is not None else None
                ),
                "first_exit_direction": walk_direction if leave_row is not None else None,
                "first_reverse_relative_offset": None,
                "first_reverse_seg_idx": None,
                "reverse_touches_or_returns_to_member_dd_gg": None,
                "reason": "no_first_leave_exit",
            }
            if leave_offset is None:
                return facts

            for offset in terminal_offsets:
                if int(offset) <= int(leave_offset):
                    continue
                row = segment_by_idx[suffix_indices[offset]]
                if _segment_direction_label(row) != opposite:
                    continue
                low, high = _seg_low(row), _seg_high(row)
                touches = bool(low <= member_gg and high >= member_dd)
                facts.update(
                    {
                        "first_reverse_relative_offset": int(offset),
                        "first_reverse_seg_idx": int(suffix_indices[offset]),
                        "reverse_touches_or_returns_to_member_dd_gg": touches,
                        "has_terminal_bsp": bool(not touches),
                        "reason": (
                            "first_reverse_touches_or_returns_to_member_dd_gg"
                            if touches
                            else "first_reverse_stays_outside_member_dd_gg"
                        ),
                    }
                )
                return facts
            facts["reason"] = "no_first_reverse_confirmation"
            return facts

        bsp_facts = terminal_bsp_facts()
        center_count = int(len(centers_v2))
        connector_count = int(len(role_payload.get("connector_relative_offsets") or []))
        terminal_leave_count = int(len(terminal_offsets))
        if bool(bsp_facts.get("has_terminal_bsp")):
            return blocks, None

        if center_count >= 2:
            branch = "multiple_independent_centers_without_terminal_bsp"
        elif (
            center_count == 1
            and connector_count >= 3
            and terminal_leave_count >= 3
        ):
            branch = "single_center_connector_and_terminal_leave_without_bsp"
        else:
            return blocks, None

        merged = {
            "block_id": 0,
            "label": f"{source_row['label']}.G0",
            "start_seg_idx": int(candidate["start_seg_idx"]),
            "end_seg_idx": int(candidate["end_seg_idx"]),
            "segment_indices": list(suffix_indices),
            "segment_count": int(len(suffix_indices)),
            "direction": source_direction,
            "start_price": float(
                segment_by_idx[suffix_indices[0]].get(
                    "p1", _seg_low(segment_by_idx[suffix_indices[0]])
                )
            ),
            "end_price": float(
                segment_by_idx[suffix_indices[-1]].get(
                    "p2", _seg_high(segment_by_idx[suffix_indices[-1]])
                )
            ),
            "start_is_expected_extreme": bool(candidate.get("start_is_expected_extreme")),
            "end_is_expected_extreme": bool(candidate.get("end_is_expected_extreme")),
            "strict_endpoint_extreme_score": int(candidate.get("strict_endpoint_extreme_score") or 0),
            "strict_endpoint_extreme_level": str(candidate.get("strict_endpoint_extreme_level") or ""),
            "pivot_window_count": int(candidate.get("pivot_window_count") or 0),
        }
        replacement = [*[dict(value) for value in blocks[:-3]], merged]
        for block_id, value in enumerate(replacement):
            value["block_id"] = int(block_id)
            value["label"] = f"{source_row['label']}.G{block_id}"
        original_ranges = [
            [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
            for value in suffix
        ]
        replacement_ranges = [
            [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
            for value in replacement
        ]
        producer_range = [
            int(source_row.get("start_seg_idx", suffix_indices[0])),
            int(source_row.get("end_seg_idx", suffix_indices[-1])),
        ]
        proof = {
            "repair_event_id": (
                f"red-parent-suffix-role-cut-retract-"
                f"{int(suffix_indices[0])}-{int(suffix_indices[-1])}"
            ),
            "repair_type": "red_parent_suffix_role_cut_retract",
            "event_source_type": "red_parent_suffix_role_cut_retract",
            "producer_event_type": "pending_ggdd_red_parent_split",
            "producer_event_id": (
                f"red-parent-{int(source_row.get('stage1_trend_id', -1))}-"
                f"{producer_range[0]}-{producer_range[1]}"
            ),
            "producer_range": producer_range,
            "source_range": [int(suffix_indices[0]), int(suffix_indices[-1])],
            "event_range": [int(suffix_indices[0]), int(suffix_indices[-1])],
            "source_ranges": original_ranges,
            "replacement_ranges": [
                [int(suffix_indices[0]), int(suffix_indices[-1])]
            ],
            "deleted_cut_indices": [
                int(suffix[0]["end_seg_idx"]),
                int(suffix[1]["end_seg_idx"]),
            ],
            "preserved_producer_ranges": replacement_ranges[:-1],
            "source_unit_count": int(len(blocks)),
            "suffix_child_count": 3,
            "branch": branch,
            "decision_asof": int(producer_range[1]),
            "source_units_snapshot": [dict(value) for value in suffix],
            "selected_blocks_pre_freeze": [dict(merged)],
            "v2_facts": {
                "valid": bool(role_payload.get("valid")),
                "center_count": center_count,
                "connector_relative_offsets": [
                    int(value) for value in role_payload.get("connector_relative_offsets") or []
                ],
                "terminal_leave_relative_offsets": list(terminal_offsets),
                "centers": [dict(value) for value in centers_v2],
                "segment_roles": [
                    dict(value) for value in role_payload.get("segment_roles") or []
                ],
            },
            "terminal_bsp": bsp_facts,
            "frozen_created_here": True,
        }
        return replacement, proof

    for trend_position, trend in enumerate(stage1_rows):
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
        original_split_block_ranges = [
            [int(block["start_seg_idx"]), int(block["end_seg_idx"])]
            for block in split_blocks
        ]
        split_blocks, role_cut_retract = retract_false_role_conflict_cuts(
            source_row=row,
            source_blocks=split_blocks,
            trend_position=trend_position,
        )
        if role_cut_retract is None:
            split_blocks, role_cut_retract = (
                retract_unchanged_parent_minimal_five_child_prefix_cuts(
                    source_row=row,
                    source_blocks=split_blocks,
                    trend_position=trend_position,
                )
            )
        if role_cut_retract is None:
            split_blocks, role_cut_retract = retract_false_role_conflict_suffix_cuts(
                source_row=row,
                source_blocks=split_blocks,
                trend_position=trend_position,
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
                "pre_role_cut_retract_split_block_ranges": original_split_block_ranges,
                "role_cut_retract_event": role_cut_retract,
                "rule": (
                    "bounded_ggdd_simple_walks_with_producer_local_v2_role_cut_retract"
                    if role_cut_retract is not None
                    else "audit_only_split_red_pending_parent_trend_by_bounded_ggdd_simple_walks"
                ),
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
            "role_cut_retract": "first_three_child_parent_residual_role_retract_has_priority;proper_suffix_three_child_role_retract_is_allowed_only_for_a_red_producer_with_more_than_three_children_and_no_terminal_bsp",
            "role_suffix_cut_retract": "proper_suffix_only_last_three_continuous_odd_A_B_A_children;merged_suffix_must_be_legal_positive_source_direction_v2_hard_clean;accept_multi_center_without_terminal_bsp_or_single_center_with_at_least_three_connectors_and_three_terminal_leaves_without_terminal_bsp;member_DD_GG_only",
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
    ruleset: str | None = None,
    fixed_classification_head: bool = False,
) -> dict[str, Any]:
    """Production entry: V18 whole-priority at every level; explicit V8 retained.

    Set CHAN_L0_RULESET=ver8 (or pass ruleset="ver8" here) for an unchanged
    staged-classifier baseline. V9 never consumes manual labels or old cuts.
    """
    from .l0_whole_priority import classify_l0_whole_priority, selected_l0_ruleset

    selected = selected_l0_ruleset() if ruleset is None else str(ruleset).lower()
    if selected not in {"ver8", "ver9"}:
        raise ValueError("ruleset must be ver8 or ver9")
    token = str(base_level).upper()
    higher_level = token.startswith("L") and token[1:].isdigit() and int(token[1:]) > 0
    if selected == "ver9":
        if int(internal_center_core_segment_count) != 3:
            raise ValueError("V9 requires the agreed three-segment internal center core")
        return classify_l0_whole_priority(
            l0_segments,
            symbol=symbol,
            base_level=base_level,
            fixed_classification_head=fixed_classification_head,
        )
    result = classify_l0_same_level_walks_v8(
        l0_segments, symbol=symbol, base_level=base_level,
        center_core_segment_count=center_core_segment_count,
        internal_center_core_segment_count=internal_center_core_segment_count,
        paired_extension_members=bool(selected == "ver9" and token == "L1"),
    )
    if selected == "ver9" and token == "L1":
        # Center annotation rebuilds price fields.  Restore the input lifecycle
        # facts needed by the V16 L1 third-class point confirmation gate.
        source_by_idx = {
            int(row["idx"]): row
            for row in l0_segments
            if row.get("idx") is not None
        }
        lifecycle_fields = {
            "is_sure",
            "confirmation_status",
            "confirmation_reason",
            "confirmation_state",
            "confirmation_metadata",
            "source_all_atoms_sure",
            "source_followed_by_boundary_pending",
            "source_atoms_all_confirmed",
            "source_atom_unconfirmed_indices",
            "source_walk_right_boundary_pending",
            "source_walk_right_boundary_pending_range",
        }
        for annotated in result.get("segments") or []:
            source = source_by_idx.get(int(annotated["idx"]))
            if source is None:
                continue
            for field in lifecycle_fields:
                if field in source:
                    annotated[field] = source[field]
        result.setdefault("rules", {})[
            "l1_confirmation_fields"
        ] = "preserved_by_idx_for_v16_third_bsp"
    return result


def classify_l0_same_level_walks_v8(
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    symbol: str = "",
    base_level: str = "L0",
    center_core_segment_count: int = 4,
    internal_center_core_segment_count: int = 3,
    paired_extension_members: bool = False,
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
        paired_extension_members=bool(paired_extension_members),
    )
    parent_internal["preliminary_trends"] = preliminary_trends
    parent_internal.setdefault("rules", {})["parent_boundary"] = "frozen_read_only"

    upgrade_a_split = audit_l0_complex_center_simple_walk_splits(parent_internal)
    stage1 = build_l0_stage1_same_level_trends_after_upgrade_a(parent_internal, upgrade_a_split)
    stage3 = split_l0_stage1_pending_ggdd_parent_trends(parent_internal, stage1)
    # Keep the immutable Upgrade-A audit available to the final producer so a
    # narrowly proven tail-role rephase can be tied to its real lineage rather
    # than rediscovered by scanning arbitrary final walks.
    stage3["upgrade_a_split_payload"] = upgrade_a_split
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
            "paired_extension_members": bool(paired_extension_members),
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
    unit = {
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
        "strict_start_endpoint_is_extreme": bool(block.get("strict_start_endpoint_is_extreme")),
        "strict_end_endpoint_is_extreme": bool(block.get("strict_end_endpoint_is_extreme")),
        "start_is_expected_strict_extreme": bool(block.get("start_is_expected_strict_extreme")),
        "end_is_expected_strict_extreme": bool(block.get("end_is_expected_strict_extreme")),
        "first_segment_spans_full_range": bool(block.get("first_segment_spans_full_range")),
        "last_segment_spans_full_range": bool(block.get("last_segment_spans_full_range")),
        "pivot_window_count": int(block.get("pivot_window_count") or 0),
        # The final unit is the user-facing trace point for a solver decision.
        # Preserve these fields when a shared partition profile rebuilt it.
        "partition_profile": str(block.get("partition_profile") or ""),
        "partition_endpoint_status": str(block.get("partition_endpoint_status") or ""),
    }
    for field in (
        "decision_asof_seg_idx",
        "confirmation_l0_seg_idx",
        "created_by_repair_event_id",
        "created_by_repair_type",
    ):
        value = block.get(field)
        if value is not None:
            unit[field] = int(value) if field.endswith("_seg_idx") else str(value)
    return unit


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
            "strict_start_endpoint_is_extreme": bool(candidate.get("strict_start_endpoint_is_extreme")),
            "strict_end_endpoint_is_extreme": bool(candidate.get("strict_end_endpoint_is_extreme")),
            "start_is_expected_strict_extreme": bool(candidate.get("start_is_expected_strict_extreme")),
            "end_is_expected_strict_extreme": bool(candidate.get("end_is_expected_strict_extreme")),
            "first_segment_spans_full_range": bool(candidate.get("first_segment_spans_full_range")),
            "last_segment_spans_full_range": bool(candidate.get("last_segment_spans_full_range")),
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
        if not _l0_v2_candidate_is_hard_clean(
            row,
            segment_by_idx=segment_by_idx,
        ):
            return None
        row["l0_v2_hard_structure_violations"] = []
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


def _apply_visual_endpoint_fields(
    candidate: dict[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> None:
    """Recompute endpoint fields from each segment's visible p1/p2 range."""
    rows = [
        segment_by_idx[int(value)]
        for value in candidate.get("segment_indices") or []
        if int(value) in segment_by_idx
    ]
    if not rows:
        return
    lows = [min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))) for row in rows]
    highs = [max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0))) for row in rows]
    block_low, block_high = min(lows), max(highs)
    direction = str(candidate.get("direction") or "")
    start_price, end_price = float(rows[0].get("p1", 0.0)), float(rows[-1].get("p2", 0.0))
    if direction == "up":
        start_expected = abs(lows[0] - block_low) <= 1e-10
        end_expected = abs(highs[-1] - block_high) <= 1e-10
        start_strict = abs(start_price - block_low) <= 1e-10
        end_strict = abs(end_price - block_high) <= 1e-10
    else:
        start_expected = abs(highs[0] - block_high) <= 1e-10
        end_expected = abs(lows[-1] - block_low) <= 1e-10
        start_strict = abs(start_price - block_high) <= 1e-10
        end_strict = abs(end_price - block_low) <= 1e-10
    strict_score = int(start_strict) + int(end_strict)
    candidate.update(
        {
            "start_is_expected_extreme": bool(start_expected),
            "end_is_expected_extreme": bool(end_expected),
            "endpoint_extreme_score": int(start_expected) + int(end_expected),
            "strict_start_endpoint_is_extreme": bool(start_strict),
            "strict_end_endpoint_is_extreme": bool(end_strict),
            "start_is_expected_strict_extreme": bool(start_strict),
            "end_is_expected_strict_extreme": bool(end_strict),
            "strict_endpoint_extreme_score": int(strict_score),
            "strict_endpoint_extreme_level": (
                "both_strict" if strict_score == 2 else "one_strict" if strict_score == 1 else "none_strict"
            ),
            "first_segment_spans_full_range": bool(
                abs(lows[0] - block_low) <= 1e-10
                and abs(highs[0] - block_high) <= 1e-10
            ),
            "last_segment_spans_full_range": bool(
                abs(lows[-1] - block_low) <= 1e-10
                and abs(highs[-1] - block_high) <= 1e-10
            ),
            "endpoint_extreme_basis": "visual_p1_p2_endpoints",
        }
    )


def _long_walk_endpoint_is_qualified(
    candidate: Mapping[str, Any],
    *,
    allow_first_segment_exception: bool = False,
    allow_last_segment_exception: bool = False,
) -> bool:
    """Return whether a simple walk satisfies its long-walk endpoint rule."""
    if int(candidate.get("segment_count") or 0) < 5:
        return True
    if int(candidate.get("strict_endpoint_extreme_score") or 0) >= 2:
        return True
    if (
        allow_first_segment_exception
        and bool(candidate.get("first_segment_spans_full_range"))
        and bool(candidate.get("start_is_expected_strict_extreme"))
    ):
        return True
    return bool(
        allow_last_segment_exception
        and bool(candidate.get("last_segment_spans_full_range"))
        and bool(candidate.get("end_is_expected_strict_extreme"))
    )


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
    allow_l1_endpoint_exceptions: bool = False,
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
        allow_first_segment_full_range_terminal_exception=bool(allow_l1_endpoint_exceptions),
        allow_last_segment_full_range_initial_exception=bool(allow_l1_endpoint_exceptions),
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
        if not _l0_v2_candidate_is_hard_clean(
            candidate,
            segment_by_idx=segment_by_idx,
        ):
            return None
        row = dict(candidate)
        if allow_l1_endpoint_exceptions:
            _apply_visual_endpoint_fields(row, segment_by_idx)
        row["l0_v2_hard_structure_violations"] = []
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
    allow_l1_endpoint_exceptions: bool = False,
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
        bool(allow_l1_endpoint_exceptions),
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
            allow_l1_endpoint_exceptions=allow_l1_endpoint_exceptions,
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
    allow_l1_endpoint_exceptions: bool = False,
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
    if allow_l1_endpoint_exceptions:
        for unit in units:
            if str(unit.get("unit_type") or "") == "walk":
                _apply_visual_endpoint_fields(unit, segment_by_idx)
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
            if segment_count >= 5 and not _long_walk_endpoint_is_qualified(
                unit,
                allow_first_segment_exception=allow_l1_endpoint_exceptions,
                allow_last_segment_exception=allow_l1_endpoint_exceptions,
            ):
                return True
        return False

    def has_long_weak_walk(window_units: Sequence[Mapping[str, Any]]) -> bool:
        return any(
            str(unit.get("unit_type") or "") == "walk"
            and int(unit.get("segment_count") or 0) >= 5
            and not _long_walk_endpoint_is_qualified(
                unit,
                allow_first_segment_exception=allow_l1_endpoint_exceptions,
                allow_last_segment_exception=allow_l1_endpoint_exceptions,
            )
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
            and _long_walk_endpoint_is_qualified(
                block,
                allow_first_segment_exception=allow_l1_endpoint_exceptions,
                allow_last_segment_exception=allow_l1_endpoint_exceptions,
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
            if segment_count >= 5 and not _long_walk_endpoint_is_qualified(
                row,
                allow_first_segment_exception=allow_l1_endpoint_exceptions,
                allow_last_segment_exception=allow_l1_endpoint_exceptions,
            ):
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

    def partition_cut_indices(rows: Sequence[Mapping[str, Any]]) -> set[int]:
        cuts: set[int] = set()
        ordered = list(rows)
        for left, right in zip(ordered, ordered[1:]):
            left_end = int(left.get("end_seg_idx", -1))
            right_start = int(right.get("start_seg_idx", -1))
            if left_end >= 0 and right_start == left_end + 1:
                cuts.add(left_end)
        return cuts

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

                window_has_non_walk = any(
                    str(unit.get("unit_type") or "") != "walk"
                    for unit in window_units
                )
                solution = _cached_terminal_extreme_solution(
                    solution_cache,
                    domain_segment_indices=domain_indices,
                    segment_by_idx=segment_by_idx,
                    allowed_block_lengths=allowed_block_lengths,
                    preferred_first_direction=str(window_units[0].get("direction") or ""),
                    require_strict_long_endpoints=has_long_weak_walk(window_units),
                    max_output_blocks=(
                        len(window_units)
                        if not window_has_non_walk
                        else len(window_units) + 2
                    ),
                    allow_l1_endpoint_exceptions=allow_l1_endpoint_exceptions,
                )
                if solution is None:
                    continue
                blocks = [dict(block) for block in solution.get("blocks") or []]
                if not blocks:
                    continue
                if any(
                    not _l0_v2_candidate_is_hard_clean(
                        block,
                        segment_by_idx=segment_by_idx,
                    )
                    for block in blocks
                ):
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
                # A window composed entirely of confirmed walks cannot gain
                # output cardinality in this terminal pass.  Residual or
                # explicit boundary-pending windows retain the existing small
                # allowance for two additional blocks.
                max_allowed_blocks = (
                    len(window_units)
                    if not window_has_non_walk
                    else len(window_units) + 2
                )
                if len(blocks) > max_allowed_blocks:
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
        source_range = [
            int(window_units[0]["start_seg_idx"]),
            int(window_units[-1]["end_seg_idx"]),
        ]
        before_cuts = partition_cut_indices(units)
        trial_units = [*units[:start_pos], *rebuilt, *units[end_pos + 1 :]]
        after_cuts = partition_cut_indices(trial_units)
        outside_before = sorted(
            cut
            for cut in before_cuts
            if cut < source_range[0] or cut >= source_range[1]
        )
        outside_after = sorted(
            cut
            for cut in after_cuts
            if cut < source_range[0] or cut >= source_range[1]
        )
        if outside_before != outside_after:
            break
        repairs.append(
            {
                "repair_type": "terminal_extreme_rebalance",
                "source_final_unit_ids": [int(row.get("final_unit_id", -1)) for row in window_units],
                "source_labels": [str(row.get("label") or "") for row in window_units],
                "source_range": source_range,
                "outside_partition_cuts_before": outside_before,
                "outside_partition_cuts_after": outside_after,
                "outside_partition_cuts_unchanged": True,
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
        units = trial_units
        units.sort(key=lambda row: (int(row["start_seg_idx"]), int(row["end_seg_idx"]), int(row.get("final_unit_id", 0))))

    # A finite input tail is allowed to remain pending.  Full-cover partitioning
    # must not absorb a real internal high/low merely to avoid a final 1-2 segment
    # fragment.  For the physical suffix only, prefer two or more strict,
    # alternating walks plus a short pending tail over one weak long walk.
    if units:
        suffix = units[-1]
        suffix_indices = unit_indices(suffix)
        suffix_is_weak_long_walk = (
            not allow_l1_endpoint_exceptions
            and not is_protected(suffix)
            and str(suffix.get("unit_type") or "") == "walk"
            and len(suffix_indices) >= 7
            and not _long_walk_endpoint_is_qualified(
                suffix,
                allow_first_segment_exception=allow_l1_endpoint_exceptions,
                allow_last_segment_exception=allow_l1_endpoint_exceptions,
            )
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
                max_output_blocks=1 + 2,
                allow_right_boundary_pending=True,
                allowed_right_pending_lengths=(1, 2),
                pre_pending_min_endpoint_extreme_score=2,
                pre_pending_min_strict_endpoint_score=1,
                allow_l1_endpoint_exceptions=allow_l1_endpoint_exceptions,
            )
            pending_count = int((solution or {}).get("right_boundary_pending_count") or 0)
            blocks = [dict(block) for block in (solution or {}).get("blocks") or []]
            if any(
                not _l0_v2_candidate_is_hard_clean(
                    block,
                    segment_by_idx=segment_by_idx,
                )
                for block in blocks
            ):
                blocks = []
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
    allow_l1_endpoint_exceptions: bool = False,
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
    if allow_l1_endpoint_exceptions:
        for unit in units:
            if str(unit.get("unit_type") or "") == "walk":
                _apply_visual_endpoint_fields(unit, segment_by_idx)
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
            and (
                not allow_l1_endpoint_exceptions
                or not _long_walk_endpoint_is_qualified(
                    row,
                    allow_first_segment_exception=True,
                    allow_last_segment_exception=True,
                )
            )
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
        if allow_l1_endpoint_exceptions:
            if (
                bool(block.get("first_segment_spans_full_range"))
                and bool(block.get("start_is_expected_strict_extreme"))
            ):
                return True, "first_segment_spans_full_range_terminal_exception"
            if (
                bool(block.get("last_segment_spans_full_range"))
                and bool(block.get("end_is_expected_strict_extreme"))
            ):
                return True, "last_segment_spans_full_range_initial_exception"
            return False, "long_block_non_extreme"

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
                elif status in {
                    "first_segment_spans_full_range_terminal_exception",
                    "last_segment_spans_full_range_initial_exception",
                }:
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
                if allow_l1_endpoint_exceptions:
                    block = dict(block)
                    _apply_visual_endpoint_fields(block, segment_by_idx)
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
            allow_last_segment_full_range_initial_exception=bool(allow_l1_endpoint_exceptions),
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
            if not _l0_v2_candidate_is_hard_clean(
                candidate,
                segment_by_idx=segment_by_idx,
            ):
                return None
            row = dict(candidate)
            if allow_l1_endpoint_exceptions:
                _apply_visual_endpoint_fields(row, segment_by_idx)
            row["l0_v2_hard_structure_violations"] = []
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
    payload = {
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
    for field in (
        "decision_asof_seg_idx",
        "confirmation_l0_seg_idx",
        "created_by_repair_event_id",
        "created_by_repair_type",
    ):
        value = unit.get(field)
        if value is not None:
            payload[field] = int(value) if field.endswith("_seg_idx") else str(value)
    return payload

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
    allow_l1_endpoint_exceptions: bool = False,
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
    units, terminal_repairs = _terminal_extreme_rebalance_final_units(
        units,
        segment_by_idx=segment_by_idx,
        allow_l1_endpoint_exceptions=allow_l1_endpoint_exceptions,
    )
    repairs.extend(terminal_repairs)
    units, forward_repairs = _forward_recompose_endpoint_exception_units(
        units,
        segment_by_idx=segment_by_idx,
        allow_l1_endpoint_exceptions=allow_l1_endpoint_exceptions,
    )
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
    stage1_by_id = {
        int(row["stage1_trend_id"]): row
        for row in stage1_trends
        if row.get("stage1_trend_id") is not None
    }
    preliminary_by_id = {
        int(row["trend_id"]): dict(row)
        for row in stage5_payload.get("preliminary_trends") or []
        if row.get("trend_id") is not None
    }
    upgrade_a_audit_by_center_id = {
        int(row["center_id"]): dict(row)
        for row in (
            (stage5_payload.get("upgrade_a_split_payload") or {}).get(
                "complex_center_audits"
            )
            or []
        )
        if row.get("center_id") is not None
    }

    red_by_stage1_id = {
        int(row["source_stage1_trend_id"]): dict(row)
        for row in stage5_payload.get("red_parent_splits") or []
        if row.get("source_stage1_trend_id") is not None
    }
    red_role_cut_retract_events = [
        dict(row["role_cut_retract_event"])
        for row in stage5_payload.get("red_parent_splits") or []
        if isinstance(row.get("role_cut_retract_event"), Mapping)
    ]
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

    def apply_upgrade_a_tail_role_rephase(
        source_units: Sequence[Mapping[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Shift one audit-owned Upgrade-A tail across its direct dependency.

        The trigger is lineage-first: an Upgrade-A audit tail, its same-parent
        residual, and one already-materialized right guard.  Only the fixed
        +2/+2 phase shift is considered, and it must append exactly two leave
        roles to the first walk while improving total favorable movement.
        """
        units = [dict(value) for value in source_units]
        events: list[dict[str, Any]] = []
        position = 0
        while position + 2 < len(units):
            triplet = units[position : position + 3]
            if any(str(value.get("unit_type") or "") != "walk" for value in triplet):
                position += 1
                continue
            if any(
                int(left.get("end_seg_idx", -1)) + 1
                != int(right.get("start_seg_idx", -2))
                for left, right in zip(triplet, triplet[1:])
            ):
                position += 1
                continue
            first_ids = [int(value) for value in triplet[0].get("source_stage1_trend_ids") or []]
            second_ids = [int(value) for value in triplet[1].get("source_stage1_trend_ids") or []]
            if len(first_ids) != 1 or len(second_ids) != 1:
                position += 1
                continue
            first_stage1 = stage1_by_id.get(first_ids[0], {})
            second_stage1 = stage1_by_id.get(second_ids[0], {})
            if str(first_stage1.get("source_type") or "") != "upgrade_a_split":
                position += 1
                continue
            if str(second_stage1.get("source_type") or "") != "parent_residual":
                position += 1
                continue
            if int(first_stage1.get("parent_trend_id", -1)) != int(
                second_stage1.get("parent_trend_id", -2)
            ):
                position += 1
                continue
            center_id = first_stage1.get("source_center_id")
            audit = upgrade_a_audit_by_center_id.get(int(center_id)) if center_id is not None else None
            if not audit or not bool(audit.get("can_fully_split")):
                position += 1
                continue
            if int(audit.get("split_domain_end_seg_idx", -1)) != int(
                triplet[0].get("end_seg_idx", -2)
            ):
                position += 1
                continue
            protected_fields = (
                "pending",
                "blocked",
                "projection_blocked",
                "is_pending",
                "is_blocked",
                "created_by_repair_event_id",
            )
            if any(
                value.get(field) not in (None, False, "", [], (), {})
                for value in triplet
                for field in protected_fields
            ):
                position += 1
                continue
            source_indices = [
                [int(index) for index in value.get("segment_indices") or []]
                for value in triplet
            ]
            if (
                any(len(indices) < 3 or len(indices) % 2 == 0 for indices in source_indices)
                or len(source_indices[1]) != 3
                or len(source_indices[2]) < 5
            ):
                position += 1
                continue
            domain = [index for indices in source_indices for index in indices]
            if domain != list(range(domain[0], domain[-1] + 1)):
                position += 1
                continue
            replacement_indices = [
                [*source_indices[0], *source_indices[1][:2]],
                [source_indices[1][-1], *source_indices[2][:2]],
                source_indices[2][2:],
            ]
            candidates: list[dict[str, Any]] = []
            for indices in replacement_indices:
                candidate = _legal_simple_walk_candidate(
                    {"center_id": -1, "parent_trend_id": -1},
                    indices,
                    segment_by_idx,
                    0,
                    len(indices),
                )
                if candidate is None or not _l0_v2_candidate_is_hard_clean(
                    candidate,
                    segment_by_idx=segment_by_idx,
                ):
                    candidates = []
                    break
                if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                    candidates = []
                    break
                candidates.append(dict(candidate))
            if len(candidates) != 3:
                position += 1
                continue
            old_directions = [str(value.get("direction") or "") for value in triplet]
            new_directions = [str(value.get("direction") or "") for value in candidates]
            if new_directions != old_directions or any(
                left == right for left, right in zip(new_directions, new_directions[1:])
            ):
                position += 1
                continue
            if position <= 0 or position + 3 >= len(units):
                position += 1
                continue
            if (
                str(units[position - 1].get("direction") or "") == new_directions[0]
                or str(units[position + 3].get("direction") or "") == new_directions[-1]
            ):
                position += 1
                continue
            old_first_roles = _detect_complete_walk_internal_centers_v2(
                [segment_by_idx[index] for index in source_indices[0]]
            )
            new_first_roles = _detect_complete_walk_internal_centers_v2(
                [segment_by_idx[index] for index in replacement_indices[0]]
            )
            if not bool(old_first_roles.get("valid")) or not bool(new_first_roles.get("valid")):
                position += 1
                continue
            if set(
                _walk_structure_violations(
                    source_indices[0],
                    segment_by_idx,
                    source_centers=None,
                )
            ) != {"center_dd_gg_overlap"}:
                position += 1
                continue
            old_role_names = [
                str(value.get("role") or "")
                for value in old_first_roles.get("segment_roles") or []
            ]
            new_role_names = [
                str(value.get("role") or "")
                for value in new_first_roles.get("segment_roles") or []
            ]
            if new_role_names != [*old_role_names, "leave", "leave"]:
                position += 1
                continue
            old_move = sum(
                _candidate_favorable_move(value, segment_by_idx) for value in triplet
            )
            new_move = sum(
                _candidate_favorable_move(value, segment_by_idx) for value in candidates
            )
            if new_move <= old_move + 1e-10:
                position += 1
                continue

            event_id = (
                f"upgrade-a-tail-role-rephase-{int(triplet[0]['start_seg_idx'])}-"
                f"{int(triplet[2]['end_seg_idx'])}"
            )
            replacement_units: list[dict[str, Any]] = []
            for block_position, (candidate, indices) in enumerate(
                zip(candidates, replacement_indices)
            ):
                owner_ids: list[int] = []
                for source_unit, source_part in zip(triplet, source_indices):
                    if not set(indices).intersection(source_part):
                        continue
                    for owner_id in source_unit.get("source_stage1_trend_ids") or []:
                        owner_id = int(owner_id)
                        if owner_id not in owner_ids:
                            owner_ids.append(owner_id)
                row = _block_to_final_unit(
                    unit_id=0,
                    label=f"UA{indices[0]}-{indices[-1]}",
                    source_layer="upgrade_a_tail_role_rephase",
                    source_stage1_trend_ids=owner_ids,
                    block=candidate,
                    segment_by_idx=segment_by_idx,
                    frozen=True,
                )
                row.update(
                    {
                        "created_by_repair_event_id": event_id,
                        "upgrade_a_tail_role_rephase_block_position": int(block_position),
                        "frozen_created_here": True,
                    }
                )
                replacement_units.append(row)
            source_ranges = [
                [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
                for value in triplet
            ]
            replacement_ranges = [
                [int(value["start_seg_idx"]), int(value["end_seg_idx"])]
                for value in replacement_units
            ]
            event = {
                "repair_event_id": event_id,
                "repair_type": "upgrade_a_tail_role_rephase",
                "event_source_type": "upgrade_a_tail_role_rephase",
                "producer_event_type": "upgrade_a_split_complex_center_audit",
                "producer_event_id": f"upgrade-a-center-{int(center_id)}",
                "event_range": [source_ranges[0][0], source_ranges[-1][1]],
                "source_range": [source_ranges[0][0], source_ranges[-1][1]],
                "source_ranges": source_ranges,
                "replacement_ranges": replacement_ranges,
                "source_units_snapshot": [dict(value) for value in triplet],
                "selected_blocks_pre_freeze": [dict(value) for value in replacement_units],
                "frozen_created_here": True,
                "role_conflict_proof": {
                    "audit_can_fully_split": True,
                    "audit_split_domain_end_seg_idx": int(
                        audit["split_domain_end_seg_idx"]
                    ),
                    "legacy_violations": ["center_dd_gg_overlap"],
                    "old_first_roles": old_role_names,
                    "new_first_roles": new_role_names,
                    "boundary_shift": [2, 2],
                    "favorable_move_delta": float(new_move - old_move),
                },
            }
            units[position : position + 3] = replacement_units
            events.append(event)
            position += 3
        for unit_id, value in enumerate(units):
            value["final_unit_id"] = int(unit_id)
        return units, events

    def apply_upgrade_a_terminal_parent_suffix_retract(
        source_units: Sequence[Mapping[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Retract a red terminal split proved to remain one parent walk.

        The gate is lineage-first and suffix-only.  It never scans an
        arbitrary A-B-A window: the red pair must be the final Stage1 child of
        one four-child Upgrade-A parent, and the only additional input is its
        already-materialized direct left walk.  Center envelopes come from the
        v2 member/extension roles, excluding connector and leave prices.
        """
        units = [dict(value) for value in source_units]
        events: list[dict[str, Any]] = []
        stage1_by_parent: dict[int, list[dict[str, Any]]] = {}
        for row in stage1_trends:
            parent_id = row.get("parent_trend_id")
            if parent_id is None:
                continue
            stage1_by_parent.setdefault(int(parent_id), []).append(dict(row))
        for children in stage1_by_parent.values():
            children.sort(
                key=lambda row: (
                    int(row.get("start_seg_idx", 0)),
                    int(row.get("stage1_trend_id", 0)),
                )
            )

        for parent_id, children in sorted(stage1_by_parent.items()):
            if len(children) != 4:
                continue
            if [str(row.get("source_type") or "") for row in children] != [
                "parent_residual",
                "upgrade_a_split",
                "upgrade_a_split",
                "parent_residual",
            ]:
                continue
            if int(children[0].get("segment_count") or 0) != 1:
                continue
            parent = preliminary_by_id.get(int(parent_id))
            parent_direction = str((parent or {}).get("direction") or "")
            if parent_direction not in {"up", "down"}:
                continue

            terminal_child = children[-1]
            terminal_stage1_id = int(terminal_child["stage1_trend_id"])
            red = red_by_stage1_id.get(terminal_stage1_id)
            if not red:
                continue
            split_blocks = [
                dict(row)
                for row in red.get("split_blocks") or []
                if isinstance(row, Mapping)
            ]
            if len(split_blocks) != 2:
                continue
            red_ranges = [
                [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                for row in split_blocks
            ]
            if (
                red_ranges[0][1] + 1 != red_ranges[1][0]
                or red_ranges[0][0] != int(terminal_child["start_seg_idx"])
                or red_ranges[1][1] != int(terminal_child["end_seg_idx"])
            ):
                continue

            ordered = sorted(
                units,
                key=lambda row: (
                    int(row.get("start_seg_idx", 0)),
                    int(row.get("end_seg_idx", 0)),
                    int(row.get("final_unit_id", 0)),
                ),
            )
            red_positions = [
                position
                for position, row in enumerate(ordered)
                if [
                    int(row.get("start_seg_idx", -1)),
                    int(row.get("end_seg_idx", -1)),
                ]
                in red_ranges
            ]
            if len(red_positions) != 2 or red_positions[1] != red_positions[0] + 1:
                continue
            if red_positions[0] <= 0:
                continue
            position = red_positions[0] - 1
            triplet = ordered[position : position + 3]
            if len(triplet) != 3 or any(
                str(row.get("unit_type") or "") != "walk" for row in triplet
            ):
                continue
            if [
                [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                for row in triplet[1:]
            ] != red_ranges:
                continue
            if any(
                int(left["end_seg_idx"]) + 1 != int(right["start_seg_idx"])
                for left, right in zip(triplet, triplet[1:])
            ):
                continue
            if int(triplet[-1]["end_seg_idx"]) != int(terminal_child["end_seg_idx"]):
                continue
            if int(triplet[0]["start_seg_idx"]) < int(children[0]["start_seg_idx"]):
                continue

            directions = [str(row.get("direction") or "") for row in triplet]
            if (
                directions[0] != directions[2]
                or directions[0] == directions[1]
                or directions[0] != parent_direction
            ):
                continue
            source_indices = [
                [int(value) for value in row.get("segment_indices") or []]
                for row in triplet
            ]
            merged_indices = [value for part in source_indices for value in part]
            if not merged_indices or merged_indices != list(
                range(merged_indices[0], merged_indices[-1] + 1)
            ):
                continue
            candidate = _legal_simple_walk_candidate(
                {"center_id": -1, "parent_trend_id": int(parent_id)},
                merged_indices,
                segment_by_idx,
                0,
                len(merged_indices),
            )
            if candidate is None:
                continue
            if str(candidate.get("direction") or "") != parent_direction:
                continue
            if int(candidate.get("strict_endpoint_extreme_score") or 0) < 2:
                continue
            if _candidate_favorable_move(candidate, segment_by_idx) <= 1e-10:
                continue
            hard_violations = _l0_v2_hard_structure_violations(
                candidate,
                segment_by_idx=segment_by_idx,
            )
            if hard_violations != []:
                continue
            role_payload = _detect_complete_walk_internal_centers_v2(
                [segment_by_idx[index] for index in merged_indices]
            )
            centers = [
                dict(row)
                for row in role_payload.get("centers") or []
                if isinstance(row, Mapping)
            ]
            if not bool(role_payload.get("valid")) or len(centers) < 2:
                continue
            if any(int(row.get("member_count") or 0) >= 9 for row in centers):
                continue
            terminal_offsets = [
                int(value)
                for value in role_payload.get("terminal_leave_relative_offsets") or []
            ]
            if terminal_offsets != [len(merged_indices) - 1]:
                continue

            event_id = (
                f"upgrade-a-terminal-parent-suffix-retract-{merged_indices[0]}-"
                f"{merged_indices[-1]}"
            )
            owner_ids: list[int] = []
            for row in triplet:
                for raw_owner in row.get("source_stage1_trend_ids") or []:
                    owner = int(raw_owner)
                    if owner not in owner_ids:
                        owner_ids.append(owner)
            merged_unit = _block_to_final_unit(
                unit_id=0,
                label=f"UATS{merged_indices[0]}-{merged_indices[-1]}",
                source_layer="upgrade_a_terminal_parent_suffix_retract",
                source_stage1_trend_ids=owner_ids,
                block=candidate,
                segment_by_idx=segment_by_idx,
                frozen=True,
            )
            merged_unit.update(
                {
                    "created_by_repair_event_id": event_id,
                    "frozen_created_here": True,
                    "parent_trend_id": int(parent_id),
                }
            )
            source_ranges = [
                [int(row["start_seg_idx"]), int(row["end_seg_idx"])]
                for row in triplet
            ]
            event_range = [int(merged_indices[0]), int(merged_indices[-1])]
            child_facts = [
                {
                    "stage1_trend_id": int(row["stage1_trend_id"]),
                    "source_type": str(row.get("source_type") or ""),
                    "range": [
                        int(row["start_seg_idx"]),
                        int(row["end_seg_idx"]),
                    ],
                    "segment_count": int(row.get("segment_count") or 0),
                }
                for row in children
            ]
            event = {
                "repair_event_id": event_id,
                "repair_type": "upgrade_a_terminal_parent_suffix_retract",
                "event_source_type": "upgrade_a_terminal_parent_suffix_retract",
                "event_range": event_range,
                "source_range": list(event_range),
                "source_ranges": source_ranges,
                "replacement_ranges": [list(event_range)],
                "deleted_cut_indices": [source_ranges[0][1], source_ranges[1][1]],
                "parent_trend_id": int(parent_id),
                "parent_direction": parent_direction,
                "red_producer_stage1_trend_id": int(terminal_stage1_id),
                "decision_asof": int(terminal_child["end_seg_idx"]),
                "decision_asof_seg_idx": int(terminal_child["end_seg_idx"]),
                "stage1_child_facts": child_facts,
                "source_units_snapshot": [dict(row) for row in triplet],
                "selected_blocks_pre_freeze": [dict(merged_unit)],
                "frozen_created_here": True,
                "v2_structure_facts": {
                    "valid": True,
                    "hard_structure_violations": [],
                    "center_count": int(len(centers)),
                    "centers": centers,
                    "connector_relative_offsets": [
                        int(value)
                        for value in role_payload.get("connector_relative_offsets") or []
                    ],
                    "leave_relative_offsets": [
                        int(value)
                        for value in role_payload.get("leave_relative_offsets") or []
                    ],
                    "terminal_leave_relative_offsets": terminal_offsets,
                    "terminal_bsp": False,
                },
            }
            ordered[position : position + 3] = [merged_unit]
            units = ordered
            events.append(event)

        units.sort(
            key=lambda row: (
                int(row.get("start_seg_idx", 0)),
                int(row.get("end_seg_idx", 0)),
                int(row.get("final_unit_id", 0)),
            )
        )
        for unit_id, row in enumerate(units):
            row["final_unit_id"] = int(unit_id)
        return units, events

    def apply_completed_center_tail_pair_boundary_rephase(
        source_units: Sequence[Mapping[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Move one mature donor prefix to a completed center tail.

        This is a geometry/role rule, not a lineage label rule.  The direct
        same-direction guard plus a following unit prove that the donor is no
        longer the live boundary.  Only the unique +2 phase which preserves
        both legal walks and improves strict endpoints may be published.
        """

        def candidate_for(
            indices: Sequence[int],
            *,
            expected_direction: str,
        ) -> tuple[dict[str, Any], dict[str, Any]] | None:
            candidate = _legal_simple_walk_candidate(
                {"center_id": -1, "parent_trend_id": -1},
                [int(value) for value in indices],
                segment_by_idx,
                0,
                len(indices),
            )
            if candidate is None:
                return None
            if str(candidate.get("direction") or "") != str(expected_direction):
                return None
            favorable = _candidate_favorable_move(candidate, segment_by_idx)
            if favorable <= 1e-10:
                return None
            hard_violations = _l0_v2_hard_structure_violations(
                candidate,
                segment_by_idx=segment_by_idx,
            )
            if hard_violations != []:
                return None
            roles = _detect_complete_walk_internal_centers_v2(
                [segment_by_idx[int(index)] for index in indices]
            )
            if not bool(roles.get("valid")):
                return None
            return dict(candidate), dict(roles)

        def role_names(payload: Mapping[str, Any]) -> list[str]:
            return [
                str(row.get("role") or "")
                for row in payload.get("segment_roles") or []
                if isinstance(row, Mapping)
            ]

        def center_member_dd_gg(center: Mapping[str, Any]) -> list[float] | None:
            raw = center.get("member_dd_gg")
            if not isinstance(raw, (list, tuple)) or len(raw) != 2:
                return None
            try:
                return [float(raw[0]), float(raw[1])]
            except (TypeError, ValueError):
                return None

        def compact_role_facts(
            payload: Mapping[str, Any],
            *,
            segment_count: int,
            hard_violations: Sequence[str] | None = None,
            donated_remainder_count: int | None = None,
        ) -> dict[str, Any]:
            centers = [
                dict(row)
                for row in payload.get("centers") or []
                if isinstance(row, Mapping)
            ]
            first = centers[0] if centers else {}
            result = {
                "valid": bool(payload.get("valid")),
                "segment_count": int(segment_count),
                "center_count": int(len(centers)),
                "core_length": int(len(first.get("core_relative_offsets") or [])),
                "extension_length": int(
                    len(first.get("extension_relative_offsets") or [])
                ),
                "member_count": int(first.get("member_count") or 0),
                "member_relative_offsets": [
                    int(value) for value in first.get("member_relative_offsets") or []
                ],
                "member_only_dd_gg": center_member_dd_gg(first),
                "connector_relative_offsets": [
                    int(value)
                    for value in payload.get("connector_relative_offsets") or []
                ],
                "terminal_leave_relative_offsets": [
                    int(value)
                    for value in payload.get("terminal_leave_relative_offsets") or []
                ],
                "protected_structure_violations": [
                    str(value)
                    for value in payload.get("protected_structure_violations") or []
                ],
                "hard_structure_violations": [
                    str(value) for value in hard_violations or []
                ],
                "role_names": role_names(payload),
            }
            if donated_remainder_count is not None:
                result["donated_remainder_count"] = int(donated_remainder_count)
            return result

        units = [dict(value) for value in source_units]
        units.sort(
            key=lambda row: (
                int(row.get("start_seg_idx", 0)),
                int(row.get("end_seg_idx", 0)),
                int(row.get("final_unit_id", 0)),
            )
        )
        events: list[dict[str, Any]] = []
        protected_fields = (
            "pending",
            "blocked",
            "projection_blocked",
            "is_pending",
            "is_blocked",
            "created_by_repair_event_id",
        )
        position = 0
        while position + 3 < len(units):
            left, donor, guard, post_guard = units[position : position + 4]
            if any(
                str(row.get("unit_type") or "") != "walk"
                for row in (left, donor, guard)
            ):
                position += 1
                continue
            if str(post_guard.get("unit_type") or "") != "walk":
                position += 1
                continue
            if any(
                int(first.get("end_seg_idx", -1)) + 1
                != int(second.get("start_seg_idx", -2))
                for first, second in ((left, donor), (donor, guard))
            ):
                position += 1
                continue
            if int(guard.get("end_seg_idx", -1)) + 1 != int(
                post_guard.get("start_seg_idx", -2)
            ):
                position += 1
                continue
            directions = [
                str(row.get("direction") or "") for row in (left, donor, guard)
            ]
            if directions[0] != directions[2] or directions[0] == directions[1]:
                position += 1
                continue
            if str(post_guard.get("direction") or "") == directions[2]:
                position += 1
                continue
            if any(
                row.get(field) not in (None, False, "", [], (), {})
                for row in (left, donor, guard)
                for field in protected_fields
            ):
                position += 1
                continue

            left_indices = [int(value) for value in left.get("segment_indices") or []]
            donor_indices = [int(value) for value in donor.get("segment_indices") or []]
            if len(left_indices) < 5 or len(donor_indices) < 5:
                position += 1
                continue
            if donor_indices[2:] == [] or len(donor_indices[2:]) < 3:
                position += 1
                continue

            old_left_result = candidate_for(
                left_indices,
                expected_direction=directions[0],
            )
            old_donor_result = candidate_for(
                donor_indices,
                expected_direction=directions[1],
            )
            if old_left_result is None or old_donor_result is None:
                position += 1
                continue
            old_left_candidate, old_left_roles = old_left_result
            old_donor_candidate, old_donor_roles = old_donor_result
            old_left_centers = [
                dict(row)
                for row in old_left_roles.get("centers") or []
                if isinstance(row, Mapping)
            ]
            old_donor_centers = [
                dict(row)
                for row in old_donor_roles.get("centers") or []
                if isinstance(row, Mapping)
            ]
            if len(old_left_centers) != 1 or len(old_donor_centers) != 1:
                position += 1
                continue
            old_left_center = old_left_centers[0]
            old_donor_center = old_donor_centers[0]
            if (
                len(old_left_center.get("core_relative_offsets") or []) != 3
                or len(old_left_center.get("extension_relative_offsets") or []) != 2
                or int(old_left_center.get("member_count") or 0) != 5
                or [
                    int(value)
                    for value in old_left_roles.get("connector_relative_offsets") or []
                ]
                != [0]
                or [
                    int(value)
                    for value in old_left_roles.get("terminal_leave_relative_offsets") or []
                ]
                != [len(left_indices) - 1]
                or list(old_left_roles.get("protected_structure_violations") or [])
            ):
                position += 1
                continue
            if (
                int(old_donor_center.get("member_count") or 0) != 3
                or old_donor_center.get("extension_relative_offsets")
                or len(old_donor_roles.get("terminal_leave_relative_offsets") or []) != 1
            ):
                position += 1
                continue

            plus_left_indices = [*left_indices, *donor_indices[:2]]
            plus_donor_indices = donor_indices[2:]
            plus_left_result = candidate_for(
                plus_left_indices,
                expected_direction=directions[0],
            )
            plus_donor_result = candidate_for(
                plus_donor_indices,
                expected_direction=directions[1],
            )
            if plus_left_result is None or plus_donor_result is None:
                position += 1
                continue
            plus_left_candidate, plus_left_roles = plus_left_result
            plus_donor_candidate, plus_donor_roles = plus_donor_result
            plus_left_centers = [
                dict(row)
                for row in plus_left_roles.get("centers") or []
                if isinstance(row, Mapping)
            ]
            if len(plus_left_centers) != 1:
                position += 1
                continue
            if role_names(plus_left_roles) != [
                *role_names(old_left_roles),
                "leave",
                "leave",
            ]:
                position += 1
                continue
            if (
                plus_left_centers[0].get("member_relative_offsets")
                != old_left_center.get("member_relative_offsets")
                or center_member_dd_gg(plus_left_centers[0])
                != center_member_dd_gg(old_left_center)
            ):
                position += 1
                continue

            old_scores = [
                int(old_left_candidate.get("strict_endpoint_extreme_score") or 0),
                int(old_donor_candidate.get("strict_endpoint_extreme_score") or 0),
            ]
            plus_scores = [
                int(plus_left_candidate.get("strict_endpoint_extreme_score") or 0),
                int(plus_donor_candidate.get("strict_endpoint_extreme_score") or 0),
            ]
            if old_scores != [2, 1] or plus_scores != [2, 2]:
                position += 1
                continue
            old_favorable = sum(
                _candidate_favorable_move(value, segment_by_idx)
                for value in (old_left_candidate, old_donor_candidate)
            )
            plus_favorable = sum(
                _candidate_favorable_move(value, segment_by_idx)
                for value in (plus_left_candidate, plus_donor_candidate)
            )
            if plus_favorable <= old_favorable + 1e-10:
                position += 1
                continue

            minus_is_competing = False
            if len(left_indices) >= 5:
                minus_left_indices = left_indices[:-2]
                minus_donor_indices = [*left_indices[-2:], *donor_indices]
                minus_left_result = candidate_for(
                    minus_left_indices,
                    expected_direction=directions[0],
                )
                minus_donor_result = candidate_for(
                    minus_donor_indices,
                    expected_direction=directions[1],
                )
                if minus_left_result is not None and minus_donor_result is not None:
                    minus_scores = [
                        int(
                            minus_left_result[0].get(
                                "strict_endpoint_extreme_score"
                            )
                            or 0
                        ),
                        int(
                            minus_donor_result[0].get(
                                "strict_endpoint_extreme_score"
                            )
                            or 0
                        ),
                    ]
                    minus_favorable = sum(
                        _candidate_favorable_move(result[0], segment_by_idx)
                        for result in (minus_left_result, minus_donor_result)
                    )
                    minus_is_competing = bool(
                        sum(minus_scores) > sum(old_scores)
                        and minus_favorable > old_favorable + 1e-10
                    )
            if minus_is_competing:
                position += 1
                continue

            event_range = [left_indices[0], donor_indices[-1]]
            source_ranges = [
                [left_indices[0], left_indices[-1]],
                [donor_indices[0], donor_indices[-1]],
            ]
            replacement_ranges = [
                [plus_left_indices[0], plus_left_indices[-1]],
                [plus_donor_indices[0], plus_donor_indices[-1]],
            ]
            event_id = (
                f"completed-center-tail-pair-boundary-rephase-"
                f"{event_range[0]}-{event_range[1]}"
            )

            def rebuilt_unit(
                candidate: Mapping[str, Any],
                indices: Sequence[int],
                *,
                block_position: int,
            ) -> dict[str, Any]:
                owner_ids: list[int] = []
                for source_row in (left, donor):
                    source_set = {
                        int(value) for value in source_row.get("segment_indices") or []
                    }
                    if not source_set.intersection(indices):
                        continue
                    for raw_owner in source_row.get("source_stage1_trend_ids") or []:
                        owner = int(raw_owner)
                        if owner not in owner_ids:
                            owner_ids.append(owner)
                row = _block_to_final_unit(
                    unit_id=0,
                    label=f"CCTR{indices[0]}-{indices[-1]}",
                    source_layer="completed_center_tail_pair_boundary_rephase",
                    source_stage1_trend_ids=owner_ids,
                    block=candidate,
                    segment_by_idx=segment_by_idx,
                    frozen=True,
                )
                row.update(
                    {
                        "created_by_repair_event_id": event_id,
                        "completed_center_tail_pair_block_position": int(
                            block_position
                        ),
                        "frozen_created_here": True,
                    }
                )
                return row

            replacements = [
                rebuilt_unit(
                    plus_left_candidate,
                    plus_left_indices,
                    block_position=0,
                ),
                rebuilt_unit(
                    plus_donor_candidate,
                    plus_donor_indices,
                    block_position=1,
                ),
            ]
            old_left_facts = compact_role_facts(
                old_left_roles,
                segment_count=len(left_indices),
                hard_violations=[],
            )
            old_donor_facts = compact_role_facts(
                old_donor_roles,
                segment_count=len(donor_indices),
                hard_violations=[],
                donated_remainder_count=len(plus_donor_indices),
            )
            new_left_facts = compact_role_facts(
                plus_left_roles,
                segment_count=len(plus_left_indices),
                hard_violations=[],
            )
            new_donor_facts = compact_role_facts(
                plus_donor_roles,
                segment_count=len(plus_donor_indices),
                hard_violations=[],
            )
            event = {
                "repair_event_id": event_id,
                "repair_type": "completed_center_tail_pair_boundary_rephase",
                "event_source_type": "completed_center_tail_pair_boundary_rephase",
                "event_range": list(event_range),
                "source_range": list(event_range),
                "source_ranges": source_ranges,
                "replacement_ranges": replacement_ranges,
                "deleted_cut_indices": [source_ranges[0][1]],
                "added_cut_indices": [replacement_ranges[0][1]],
                "boundary_shift": 2,
                "guard_start_seg_idx": int(guard["start_seg_idx"]),
                "guard_direction": directions[2],
                "observation_horizon": int(max(segment_by_idx)),
                "observation_horizon_seg_idx": int(max(segment_by_idx)),
                "outside_event_cuts_unchanged": True,
                "source_units_snapshot": [dict(left), dict(donor)],
                "selected_blocks_pre_freeze": [dict(row) for row in replacements],
                "frozen_created_here": True,
                "quality_facts": {
                    "old_strict_endpoint_extreme_scores": old_scores,
                    "new_strict_endpoint_extreme_scores": plus_scores,
                    "old_favorable_move_total": float(old_favorable),
                    "new_favorable_move_total": float(plus_favorable),
                    "old_walk_count": 2,
                    "new_walk_count": 2,
                    "minus_two_competing_strict_improvement": False,
                },
                "v2_structure_facts": {
                    "old_left": old_left_facts,
                    "old_donor": old_donor_facts,
                    "new_left": new_left_facts,
                    "new_donor": new_donor_facts,
                },
                "terminal_bsp": {
                    "diagnostic_only": True,
                    "meaning": "third_bsp_ends_center_not_movement",
                },
            }
            units[position : position + 2] = replacements
            events.append(event)
            position += 2

        for unit_id, row in enumerate(units):
            row["final_unit_id"] = int(unit_id)
        return units, events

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

    final_units, upgrade_a_tail_events = apply_upgrade_a_tail_role_rephase(final_units)
    final_units, final_assembly_repairs = _run_l0_same_level_final_assembly(
        final_units,
        segment_by_idx=segment_by_idx,
        allow_l1_endpoint_exceptions=(
            str(stage5_payload.get("base_level") or "L0").upper() == "L1"
        ),
    )
    (
        final_units,
        upgrade_a_terminal_parent_suffix_events,
    ) = apply_upgrade_a_terminal_parent_suffix_retract(final_units)
    (
        final_units,
        completed_center_tail_pair_events,
    ) = apply_completed_center_tail_pair_boundary_rephase(final_units)
    final_assembly_repairs = [
        *red_role_cut_retract_events,
        *upgrade_a_tail_events,
        *final_assembly_repairs,
        *upgrade_a_terminal_parent_suffix_events,
        *completed_center_tail_pair_events,
    ]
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
                "upgrade_a_audit_tail_plus_same_parent_residual_plus_confirmed_right_guard_role_rephase",
                "isolate_physical_prefix_suffix_nonwalk_residual_before_generic_repair_and_reattach_by_provenance",
                "absorb_short_uncovered_gap_if_result_is_legal_simple_walk",
                "merge_adjacent_same_direction_residual_if_result_is_legal_simple_walk",
                "one_segment_residual_repartition_via_shared_solver",
                "terminal_long_walk_extreme_repartition_via_shared_solver_v2_hard_clean_with_all_walk_cardinality_bound",
                "forward_one_group_terminal_exception_via_shared_solver",
                "short_gap_repartition_within_one_adjacent_frozen_stage1_parent_via_shared_solver",
                "internal_nonwalk_unit_self_repartition_via_shared_solver",
                "mark_unresolved_input_prefix_suffix_boundary_pending_without_l1",
                "upgrade_a_same_parent_terminal_red_suffix_retract_after_final_assembly",
                "completed_center_tail_pair_boundary_rephase_after_terminal_suffix_retract",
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


def _simple_walk_candidate_payload(
    center: Mapping[str, Any],
    block_indices: list[int],
    *,
    start_offset: int,
    end_offset: int,
    segment_count: int,
    first_direction: str,
    last_direction: str,
    pivot_window_count: int,
    pivot_windows: list[dict[str, Any]],
    endpoint_flags: tuple[bool, bool, int],
    strict_endpoint_flags: tuple[bool, bool, int, str],
    first_segment_spans_full_range: bool,
    last_segment_spans_full_range: bool,
) -> dict[str, Any]:
    """One payload layout shared by the general and indexed candidate paths."""
    start_extreme, end_extreme, endpoint_extreme_score = endpoint_flags
    (strict_start_extreme, strict_end_extreme,
     strict_endpoint_extreme_score, strict_endpoint_extreme_level) = strict_endpoint_flags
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
        "pivot_window_count": int(pivot_window_count),
        "pivot_windows": pivot_windows,
        "start_is_expected_extreme": bool(start_extreme),
        "end_is_expected_extreme": bool(end_extreme),
        "endpoint_extreme_score": int(endpoint_extreme_score),
        "strict_start_endpoint_is_extreme": bool(strict_start_extreme),
        "strict_end_endpoint_is_extreme": bool(strict_end_extreme),
        "start_is_expected_strict_extreme": bool(strict_start_extreme),
        "end_is_expected_strict_extreme": bool(strict_end_extreme),
        "strict_endpoint_extreme_score": int(strict_endpoint_extreme_score),
        "strict_endpoint_extreme_level": str(strict_endpoint_extreme_level),
        "first_segment_spans_full_range": bool(first_segment_spans_full_range),
        "last_segment_spans_full_range": bool(last_segment_spans_full_range),
        "rule": "odd_length_first_last_same_direction_and_contains_at_least_one_three_segment_overlap_pivot",
    }


class _SimpleWalkCandidateIndex:
    """Call-local facts for the finite builtin rows in one candidate scan.

    The owner proves once that the index and lookup mapping refer to the same
    rows. Only that scan supplies its already-maintained full-price extrema.
    The general candidate function keeps its historical behavior otherwise.
    """
    __slots__ = ("indices", "by_idx", "lows", "highs", "p1s", "p2s",
                 "directions", "pivot_prefix")

    def __init__(self, rows, indices, by_idx, primitive_vectors):
        self.indices, self.by_idx = indices, by_idx
        self.lows, self.highs, self.p1s, self.p2s = primitive_vectors[:4]
        self.directions = [_segment_direction_label(row) for row in rows]
        prefix = [0] * (len(rows) + 1)
        for position in range(len(rows)):
            overlaps = position + 2 < len(rows) and (
                max(self.lows[position:position + 3])
                <= min(self.highs[position:position + 3])
            )
            prefix[position + 1] = prefix[position] + int(overlaps)
        self.pivot_prefix = prefix

    def candidate(self, center, start, end, count, block_low, block_high):
        first_direction = self.directions[start]
        last_direction = self.directions[end]
        if first_direction != last_direction:
            return None
        pivot_count = self.pivot_prefix[end - 1] - self.pivot_prefix[start]
        if not pivot_count:
            return None
        up = first_direction == "up"
        start_ok = abs((self.lows[start] - block_low) if up
                       else (self.highs[start] - block_high)) <= 1e-10
        end_ok = abs((self.highs[end] - block_high) if up
                     else (self.lows[end] - block_low)) <= 1e-10
        strict_start = abs(self.p1s[start] - (block_low if up else block_high)) <= 1e-10
        strict_end = abs(self.p2s[end] - (block_high if up else block_low)) <= 1e-10
        strict_score = int(strict_start) + int(strict_end)
        return _simple_walk_candidate_payload(
            center, self.indices[start:end + 1],
            start_offset=start, end_offset=end, segment_count=count,
            first_direction=first_direction, last_direction=last_direction,
            pivot_window_count=pivot_count,
            # build_candidates discards these windows; all structural proofs
            # still run independently from the complete source rows.
            pivot_windows=[],
            endpoint_flags=(start_ok, end_ok, int(start_ok) + int(end_ok)),
            strict_endpoint_flags=(strict_start, strict_end, strict_score,
                "both_strict" if strict_score == 2 else
                "one_strict" if strict_score == 1 else "none_strict"),
            first_segment_spans_full_range=(
                abs(self.lows[start] - block_low) <= 1e-10
                and abs(self.highs[start] - block_high) <= 1e-10),
            last_segment_spans_full_range=(
                abs(self.lows[end] - block_low) <= 1e-10
                and abs(self.highs[end] - block_high) <= 1e-10),
        )


def _legal_simple_walk_candidate(
    center: Mapping[str, Any],
    source_segment_indices: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    start_offset: int,
    segment_count: int,
    *,
    _prepared_geometry: tuple[_SimpleWalkCandidateIndex, float, float] | None = None,
) -> dict[str, Any] | None:
    end_offset = int(start_offset) + int(segment_count) - 1
    if int(segment_count) < 3 or int(segment_count) % 2 == 0:
        return None
    if int(start_offset) < 0 or end_offset >= len(source_segment_indices):
        return None
    if _prepared_geometry is not None:
        index, block_low, block_high = _prepared_geometry
        if (type(index) is _SimpleWalkCandidateIndex
                and index.indices is source_segment_indices
                and index.by_idx is segment_by_idx):
            return index.candidate(
                center, int(start_offset), end_offset, int(segment_count),
                block_low, block_high,
            )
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
    last_segment_spans_full_range = bool(
        abs(_seg_low(block_segments[-1]) - block_low) <= 1e-10
        and abs(_seg_high(block_segments[-1]) - block_high) <= 1e-10
    )
    return _simple_walk_candidate_payload(
        center, block_indices,
        start_offset=start_offset, end_offset=end_offset,
        segment_count=segment_count, first_direction=first_direction,
        last_direction=last_direction, pivot_window_count=len(pivot_windows),
        pivot_windows=pivot_windows,
        endpoint_flags=(start_extreme, end_extreme, endpoint_extreme_score),
        strict_endpoint_flags=(strict_start_extreme, strict_end_extreme,
            strict_endpoint_extreme_score, strict_endpoint_extreme_level),
        first_segment_spans_full_range=first_segment_spans_full_range,
        last_segment_spans_full_range=last_segment_spans_full_range,
    )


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
