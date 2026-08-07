from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Any, Callable, Mapping, Sequence


SINGLETON_NEXT_EXTREME_REBALANCE_RULE = "singleton_next_extreme_rebalance"
SHORT_ABA_THREE_SEGMENT_MERGE_RULE = "short_aba_three_segment_merge"
POST_OVERLAP_SINGLETON_NEXT_EXTREME_REBALANCE_RULE = "post_overlap_singleton_next_extreme_rebalance"
SINGLETON_NEXT_EXTREME_MAX_CONSUMED_GROUPS = 3
SINGLETON_ORIGINAL_EXTREME_REBALANCE_REASON = "singleton_original_extreme_three_segment_odd_rebalance"
SINGLETON_WINDOW_DIRECTIONAL_EXTREME_REBALANCE_REASON = (
    "singleton_window_directional_extreme_without_break_odd_rebalance"
)
SAME_DIRECTION_RECUT_MAX_PARTITION_CANDIDATES = 4096
PRE_PROJECTION_POST_GROUP_RULE_ORDER = (
    SINGLETON_NEXT_EXTREME_REBALANCE_RULE,
    SHORT_ABA_THREE_SEGMENT_MERGE_RULE,
)
FINALIZATION_POST_GROUP_RULE_ORDER = (
    *PRE_PROJECTION_POST_GROUP_RULE_ORDER,
    POST_OVERLAP_SINGLETON_NEXT_EXTREME_REBALANCE_RULE,
)


@dataclass(frozen=True)
class _StructuralRepairStrategy:
    name: str
    apply: Callable[
        [Sequence[Mapping[str, Any]], Mapping[int, Mapping[str, Any]], int],
        tuple[list[dict[str, Any]], dict[str, Any]],
    ]


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _segment_direction(seg: Mapping[str, Any], fallback: str) -> str:
    direction = str(seg.get("dir") or fallback or "").strip().lower()
    if direction in {"up", "down"}:
        return direction
    return str(fallback or "up").strip().lower() or "up"


def _net_displacement_direction_for_indices(
    *,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    segment_indices: Sequence[int],
    fallback: str,
) -> str:
    ordered = [int(idx) for idx in segment_indices if int(idx) in seg_by_idx]
    if not ordered:
        fallback_dir = str(fallback or "up").strip().lower()
        return fallback_dir if fallback_dir in {"up", "down"} else "up"
    first_seg = seg_by_idx.get(int(ordered[0])) or {}
    last_seg = seg_by_idx.get(int(ordered[-1])) or {}
    p1 = _float(first_seg.get("p1"))
    p2 = _float(last_seg.get("p2"))
    if p2 > p1:
        return "up"
    if p2 < p1:
        return "down"
    return _segment_direction(first_seg, fallback)


def _normalize_group_direction_to_net_displacement(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    normalized_groups: list[dict[str, Any]] = []
    for raw_group in groups:
        group = dict(raw_group)
        segment_indices = [int(v) for v in list(group.get("segment_indices") or []) if int(v) in seg_by_idx]
        if not segment_indices:
            start_seg_idx = _int(group.get("start_seg_idx"))
            end_seg_idx = _int(group.get("end_seg_idx"))
            if end_seg_idx >= start_seg_idx:
                segment_indices = [idx for idx in range(start_seg_idx, end_seg_idx + 1) if idx in seg_by_idx]
        if segment_indices:
            group["direction"] = _net_displacement_direction_for_indices(
                seg_by_idx=seg_by_idx,
                segment_indices=segment_indices,
                fallback=str(group.get("direction") or "up"),
            )
        normalized_groups.append(group)
    return normalized_groups


def _ordered_group_segment_indices(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[int]:
    segment_indices = [int(v) for v in list(group.get("segment_indices") or []) if int(v) in seg_by_idx]
    if segment_indices:
        return sorted(segment_indices)
    start_seg_idx = _int(group.get("start_seg_idx"))
    end_seg_idx = _int(group.get("end_seg_idx"))
    if end_seg_idx < start_seg_idx:
        return []
    return [idx for idx in range(start_seg_idx, end_seg_idx + 1) if idx in seg_by_idx]


def _segment_price_range(
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    indices: Sequence[int],
) -> tuple[float, float]:
    ordered = [int(idx) for idx in indices if int(idx) in seg_by_idx]
    if not ordered:
        raise ValueError("segment indices are empty")
    low = min(float(seg_by_idx[idx]["low"]) for idx in ordered)
    high = max(float(seg_by_idx[idx]["high"]) for idx in ordered)
    return float(low), float(high)


def _center_segment_index_set(center: Mapping[str, Any]) -> set[int]:
    raw = list(
        center.get("segment_indices")
        or center.get("evolution_segment_indices")
        or center.get("core_segment_indices")
        or []
    )
    if raw:
        return {int(item) for item in raw}
    start_seg_idx = _int(center.get("start_seg_idx"))
    end_seg_idx = _int(center.get("end_seg_idx"), start_seg_idx)
    if end_seg_idx < start_seg_idx:
        return set()
    return set(range(start_seg_idx, end_seg_idx + 1))


def _center_full_range(center: Mapping[str, Any]) -> tuple[float, float]:
    low = _float(center.get("full_low"), _float(center.get("center_low"), _float(center.get("low"))))
    high = _float(center.get("full_high"), _float(center.get("center_high"), _float(center.get("high"))))
    return float(low), float(high)


def _has_center_full_overlap(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_low, left_high = _center_full_range(left)
    right_low, right_high = _center_full_range(right)
    return min(left_high, right_high) >= max(left_low, right_low)


def _independent_overlap_pair_count(centers: Sequence[Mapping[str, Any]]) -> int:
    ordered = sorted(
        [dict(item) for item in centers],
        key=lambda item: (_int(item.get("start_seg_idx")), _int(item.get("end_seg_idx"))),
    )
    count = 0
    for left_pos in range(len(ordered)):
        for right_pos in range(left_pos + 1, len(ordered)):
            left = ordered[left_pos]
            right = ordered[right_pos]
            left_indices = _center_segment_index_set(left)
            right_indices = _center_segment_index_set(right)
            if not left_indices or not right_indices:
                continue
            if not left_indices.isdisjoint(right_indices):
                continue
            if _has_center_full_overlap(left, right):
                count += 1
    return int(count)


def _clone_group(raw_group: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "label": str(raw_group.get("label") or ""),
        "direction": str(raw_group.get("direction") or "up"),
        "segment_indices": [int(v) for v in list(raw_group.get("segment_indices") or [])],
        "source_labels": [str(v) for v in list(raw_group.get("source_labels") or [])],
        "absorbed_singletons": [int(v) for v in list(raw_group.get("absorbed_singletons") or [])],
        "start_seg_idx": _int(raw_group.get("start_seg_idx")),
        "end_seg_idx": _int(raw_group.get("end_seg_idx")),
        "segment_count": _int(raw_group.get("segment_count")),
        "price_low": _float(raw_group.get("price_low")),
        "price_high": _float(raw_group.get("price_high")),
    }


def _is_valid_odd_block(start_seg_idx: int, end_seg_idx: int) -> bool:
    length = int(end_seg_idx) - int(start_seg_idx) + 1
    return length >= 3 and length % 2 == 1


def _same_direction_group_pair(
    *,
    left_group: Mapping[str, Any],
    right_group: Mapping[str, Any],
) -> bool:
    left_dir = str(left_group.get("direction") or "").strip().lower()
    right_dir = str(right_group.get("direction") or "").strip().lower()
    if left_dir not in {"up", "down"} or left_dir != right_dir:
        return False
    if _int(left_group.get("end_seg_idx")) >= _int(right_group.get("start_seg_idx")):
        return False
    return True


def _projection_chain_labels(group: Mapping[str, Any]) -> list[str]:
    labels = [str(v) for v in list(group.get("resolved_same_direction_chain_labels") or []) if str(v)]
    if labels:
        return labels
    label = str(group.get("label") or "")
    return [label] if label else []


def _projection_chain_label_base(group: Mapping[str, Any]) -> str:
    source_labels = [str(v) for v in list(group.get("source_labels") or []) if str(v)]
    if len(source_labels) == 1:
        return source_labels[0]
    if len(source_labels) >= 2:
        return f"{source_labels[0]}_{source_labels[-1]}"
    labels = _projection_chain_labels(group)
    return labels[0] if labels else "RC"


def _same_direction_extreme_value(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    direction: str,
) -> float | None:
    ordered = _ordered_group_segment_indices(group=group, seg_by_idx=seg_by_idx)
    same_direction_segments = [
        seg_by_idx[int(idx)]
        for idx in ordered
        if int(idx) in seg_by_idx and _segment_direction(seg_by_idx[int(idx)], direction) == direction
    ]
    if not same_direction_segments:
        return None
    if direction == "up":
        return max(
            max(_float(seg.get("high")), _float(seg.get("p1")), _float(seg.get("p2")))
            for seg in same_direction_segments
        )
    if direction == "down":
        return min(
            min(_float(seg.get("low")), _float(seg.get("p1")), _float(seg.get("p2")))
            for seg in same_direction_segments
        )
    return None


def _has_directional_extreme_extension(
    *,
    left_group: Mapping[str, Any],
    right_group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    direction: str,
) -> bool:
    left_extreme = _same_direction_extreme_value(
        group=left_group,
        seg_by_idx=seg_by_idx,
        direction=direction,
    )
    right_extreme = _same_direction_extreme_value(
        group=right_group,
        seg_by_idx=seg_by_idx,
        direction=direction,
    )
    if left_extreme is None or right_extreme is None:
        return False
    if direction == "up":
        return float(right_extreme) > float(left_extreme)
    if direction == "down":
        return float(right_extreme) < float(left_extreme)
    return False


def _directional_extreme_value_for_segment(
    *,
    segment: Mapping[str, Any],
    direction: str,
) -> float:
    if str(direction).strip().lower() == "down":
        return min(_float(segment.get("low")), _float(segment.get("p1")), _float(segment.get("p2")))
    return max(_float(segment.get("high")), _float(segment.get("p1")), _float(segment.get("p2")))


def _directional_extreme_segment_candidates(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    direction: str,
) -> list[tuple[int, float]]:
    normalized_direction = str(direction or "").strip().lower()
    if normalized_direction not in {"up", "down"}:
        return []
    candidates: list[tuple[int, float]] = []
    for seg_idx in _ordered_group_segment_indices(group=group, seg_by_idx=seg_by_idx):
        segment = seg_by_idx.get(int(seg_idx))
        if segment is None:
            continue
        if _segment_direction(segment, normalized_direction) != normalized_direction:
            continue
        candidates.append(
            (
                int(seg_idx),
                _directional_extreme_value_for_segment(
                    segment=segment,
                    direction=normalized_direction,
                ),
            )
        )
    if not candidates:
        return []
    if normalized_direction == "up":
        best_value = max(float(value) for _, value in candidates)
    else:
        best_value = min(float(value) for _, value in candidates)
    return [(int(seg_idx), float(value)) for seg_idx, value in candidates if float(value) == float(best_value)]


def _valid_odd_trend_segment_count(count: int) -> bool:
    return int(count) >= 3 and int(count) % 2 == 1


def _is_expanded_singleton_rebalance_group(group: Mapping[str, Any]) -> bool:
    return (
        bool(group.get("singleton_next_extreme_rebalance"))
        and str(group.get("singleton_next_extreme_role") or "").strip() == "expanded_singleton"
    )


def _directional_extreme_value_for_range(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    direction: str,
) -> float | None:
    values: list[float] = []
    for seg_idx in range(int(start_seg_idx), int(end_seg_idx) + 1):
        segment = seg_by_idx.get(int(seg_idx))
        if segment is None:
            continue
        values.append(
            _directional_extreme_value_for_segment(
                segment=segment,
                direction=str(direction).strip().lower(),
            )
        )
    if not values:
        return None
    if str(direction).strip().lower() == "down":
        return float(min(values))
    return float(max(values))


def _source_labels_from_groups(groups: Sequence[Mapping[str, Any]]) -> list[str]:
    return list(
        dict.fromkeys(
            label
            for group in groups
            for label in [str(v) for v in list(group.get("source_labels") or []) if str(v)]
        )
    )


def _segment_endpoint_point(
    *,
    seg: Mapping[str, Any],
    anchor_side: str,
) -> dict[str, Any]:
    if str(anchor_side) == "p1":
        return {
            "idx": _int(seg.get("begin_idx")),
            "t": str(seg.get("t1") or ""),
            "price": _float(seg.get("p1")),
            "anchor_seg_idx": _int(seg.get("idx")),
            "anchor_side": "p1",
        }
    return {
        "idx": _int(seg.get("end_idx")),
        "t": str(seg.get("t2") or ""),
        "price": _float(seg.get("p2")),
        "anchor_seg_idx": _int(seg.get("idx")),
        "anchor_side": "p2",
    }


def _opposite_direction(direction: str) -> str:
    return "down" if str(direction).strip().lower() == "up" else "up"


def _direction_sequence_is_valid(
    *,
    groups: Sequence[Mapping[str, Any]],
) -> bool:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    for left, right in zip(ordered, ordered[1:]):
        left_dir = str(left.get("direction") or "").strip().lower()
        right_dir = str(right.get("direction") or "").strip().lower()
        if left_dir in {"up", "down"} and left_dir == right_dir:
            return False
    return True


def _source_label_key(group: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(v) for v in list(group.get("source_labels") or []) if str(v))


def _shared_source_label_key(groups: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    shared: set[str] | None = None
    for group in groups:
        labels = {str(v) for v in list(group.get("source_labels") or []) if str(v)}
        if not labels:
            return ()
        if shared is None:
            shared = set(labels)
        else:
            shared &= labels
        if not shared:
            return ()
    return tuple(sorted(shared or set()))


def _source_labels_overlap(left_group: Mapping[str, Any], right_group: Mapping[str, Any]) -> bool:
    return bool(_shared_source_label_key([left_group, right_group]))


def _is_overlap_related_reason(reason: Any) -> bool:
    text = str(reason or "").strip().lower()
    if not text:
        return False
    return "overlap" in text
