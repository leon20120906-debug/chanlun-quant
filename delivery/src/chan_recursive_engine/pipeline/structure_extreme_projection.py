from __future__ import annotations

from typing import Any, Mapping, Sequence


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


def _segment_direction(seg: Mapping[str, Any], fallback: str = "up") -> str:
    direction = str(seg.get("dir") or fallback or "").strip().lower()
    if direction in {"up", "down"}:
        return direction
    p1 = _float(seg.get("p1"))
    p2 = _float(seg.get("p2"))
    if p2 > p1:
        return "up"
    if p2 < p1:
        return "down"
    fallback_text = str(fallback or "up").strip().lower()
    return fallback_text if fallback_text in {"up", "down"} else "up"


def _source_index_lookup(source_segments: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    return {_int(seg.get("idx")): dict(seg) for seg in source_segments}


def _ordered_group_indices(
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[int]:
    explicit = sorted({_int(idx) for idx in list(group.get("segment_indices") or []) if _int(idx) in seg_by_idx})
    if explicit:
        return explicit
    start_idx = _int(group.get("start_seg_idx"))
    end_idx = _int(group.get("end_seg_idx"))
    if end_idx < start_idx:
        return []
    return [idx for idx in range(start_idx, end_idx + 1) if idx in seg_by_idx]


def _segment_price_range(
    indices: Sequence[int],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[float, float]:
    low = min(_float(seg_by_idx[_int(idx)].get("low")) for idx in indices)
    high = max(_float(seg_by_idx[_int(idx)].get("high")) for idx in indices)
    return low, high


def _projection_path_points(
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    indices = _ordered_group_indices(group, seg_by_idx)
    if not indices:
        return []

    first = seg_by_idx[indices[0]]
    points = [
        {
            "point_index": 0,
            "seg_idx": int(indices[0]),
            "anchor_side": "p1",
            "idx": _int(first.get("begin_idx")),
            "t": str(first.get("t1") or ""),
            "price": _float(first.get("p1")),
        }
    ]
    for point_index, seg_idx in enumerate(indices, start=1):
        seg = seg_by_idx[int(seg_idx)]
        points.append(
            {
                "point_index": int(point_index),
                "seg_idx": int(seg_idx),
                "anchor_side": "p2",
                "idx": _int(seg.get("end_idx")),
                "t": str(seg.get("t2") or ""),
                "price": _float(seg.get("p2")),
            }
        )
    return points


def _max_displacement_extreme_pair(
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    points = _projection_path_points(group, seg_by_idx)
    if len(points) < 2:
        return None

    direction = str(group.get("direction") or "").strip().lower()
    if direction not in {"up", "down"}:
        direction = _segment_direction(seg_by_idx[_int(points[0]["seg_idx"])])

    best_pair = (0, len(points) - 1)
    best_gain = float("-inf")
    best_span = -1
    best_start = 0

    for end_pos in range(1, len(points)):
        if direction == "up":
            gain = _float(points[end_pos]["price"]) - _float(points[best_start]["price"])
        else:
            gain = _float(points[best_start]["price"]) - _float(points[end_pos]["price"])

        span = end_pos - best_start
        if gain > best_gain or (gain == best_gain and span > best_span):
            best_pair = (best_start, end_pos)
            best_gain = float(gain)
            best_span = int(span)

        if direction == "up":
            if _float(points[end_pos]["price"]) < _float(points[best_start]["price"]):
                best_start = end_pos
        elif _float(points[end_pos]["price"]) > _float(points[best_start]["price"]):
            best_start = end_pos

    start = dict(points[best_pair[0]])
    end = dict(points[best_pair[1]])
    return {
        "projected_begin_idx": int(start["idx"]),
        "projected_end_idx": int(end["idx"]),
        "projected_t1": str(start["t"]),
        "projected_t2": str(end["t"]),
        "projected_p1": float(start["price"]),
        "projected_p2": float(end["price"]),
        "projected_begin_anchor_seg_idx": int(start["seg_idx"]),
        "projected_end_anchor_seg_idx": int(end["seg_idx"]),
        "projected_begin_anchor_side": str(start["anchor_side"]),
        "projected_end_anchor_side": str(end["anchor_side"]),
        "projected_anchor_reason": "structure_boundary_max_displacement_extreme_pair",
        "projected_displacement": abs(float(end["price"]) - float(start["price"])),
        "projected_span_points": int(best_pair[1] - best_pair[0]),
    }


def _base_group_record(
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    indices = _ordered_group_indices(group, seg_by_idx)
    if not indices:
        return None
    low, high = _segment_price_range(indices, seg_by_idx)
    record = dict(group)
    record["segment_indices"] = list(indices)
    record["start_seg_idx"] = int(indices[0])
    record["end_seg_idx"] = int(indices[-1])
    record["segment_count"] = int(len(indices))
    record["price_low"] = float(low)
    record["price_high"] = float(high)
    record["direction"] = str(record.get("direction") or _segment_direction(seg_by_idx[indices[0]])).lower()
    return record


def _annotate_projection_ports(
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    annotated: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for raw_group in groups:
        group = _base_group_record(raw_group, seg_by_idx)
        if group is None:
            continue
        projected = _max_displacement_extreme_pair(group, seg_by_idx)
        if projected is None:
            annotated.append(group)
            continue

        first = seg_by_idx[int(group["segment_indices"][0])]
        last = seg_by_idx[int(group["segment_indices"][-1])]
        default_begin_idx = _int(first.get("begin_idx"))
        default_end_idx = _int(last.get("end_idx"))
        default_p1 = _float(first.get("p1"))
        default_p2 = _float(last.get("p2"))
        group.update(projected)
        changed = (
            int(projected["projected_begin_idx"]) != default_begin_idx
            or int(projected["projected_end_idx"]) != default_end_idx
            or float(projected["projected_p1"]) != default_p1
            or float(projected["projected_p2"]) != default_p2
        )
        if changed:
            events.append(
                {
                    "label": str(group.get("label") or ""),
                    "direction": str(group.get("direction") or ""),
                    "start_seg_idx": int(group["start_seg_idx"]),
                    "end_seg_idx": int(group["end_seg_idx"]),
                    "segment_count": int(group["segment_count"]),
                    "default_begin_idx": int(default_begin_idx),
                    "default_end_idx": int(default_end_idx),
                    "default_p1": float(default_p1),
                    "default_p2": float(default_p2),
                    "projected_begin_idx": int(projected["projected_begin_idx"]),
                    "projected_end_idx": int(projected["projected_end_idx"]),
                    "projected_p1": float(projected["projected_p1"]),
                    "projected_p2": float(projected["projected_p2"]),
                    "projected_begin_anchor_seg_idx": int(projected["projected_begin_anchor_seg_idx"]),
                    "projected_end_anchor_seg_idx": int(projected["projected_end_anchor_seg_idx"]),
                    "projected_displacement": float(projected["projected_displacement"]),
                }
            )
        annotated.append(group)
    return annotated, events


def _point_from_group(
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    side: str,
) -> dict[str, Any] | None:
    indices = _ordered_group_indices(group, seg_by_idx)
    if not indices:
        return None
    if side == "end":
        default_seg = seg_by_idx[int(indices[-1])]
        return {
            "idx": _int(group.get("projected_end_idx", default_seg.get("end_idx"))),
            "t": str(group.get("projected_t2", default_seg.get("t2") or "")),
            "price": _float(group.get("projected_p2", default_seg.get("p2"))),
            "anchor_seg_idx": _int(group.get("projected_end_anchor_seg_idx", indices[-1])),
            "anchor_side": str(group.get("projected_end_anchor_side", "p2")),
        }
    default_seg = seg_by_idx[int(indices[0])]
    return {
        "idx": _int(group.get("projected_begin_idx", default_seg.get("begin_idx"))),
        "t": str(group.get("projected_t1", default_seg.get("t1") or "")),
        "price": _float(group.get("projected_p1", default_seg.get("p1"))),
        "anchor_seg_idx": _int(group.get("projected_begin_anchor_seg_idx", indices[0])),
        "anchor_side": str(group.get("projected_begin_anchor_side", "p1")),
    }


def _apply_point(group: dict[str, Any], point: Mapping[str, Any], side: str) -> None:
    if side == "end":
        group["projected_end_idx"] = int(point["idx"])
        group["projected_t2"] = str(point["t"])
        group["projected_p2"] = float(point["price"])
        group["projected_end_anchor_seg_idx"] = int(point["anchor_seg_idx"])
        group["projected_end_anchor_side"] = str(point["anchor_side"])
        return
    group["projected_begin_idx"] = int(point["idx"])
    group["projected_t1"] = str(point["t"])
    group["projected_p1"] = float(point["price"])
    group["projected_begin_anchor_seg_idx"] = int(point["anchor_seg_idx"])
    group["projected_begin_anchor_side"] = str(point["anchor_side"])


def _stitch_adjacent_projection_ports(
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(group) for group in groups], key=lambda item: _int(item.get("start_seg_idx")))
    events: list[dict[str, Any]] = []
    for pos in range(len(ordered) - 1):
        left = dict(ordered[pos])
        right = dict(ordered[pos + 1])
        left_point = _point_from_group(left, seg_by_idx, "end")
        right_point = _point_from_group(right, seg_by_idx, "begin")
        if left_point is None or right_point is None:
            continue
        if (
            int(left_point["idx"]) == int(right_point["idx"])
            and str(left_point["t"]) == str(right_point["t"])
            and float(left_point["price"]) == float(right_point["price"])
        ):
            continue

        left_direction = str(left.get("direction") or "").strip().lower()
        if left_direction == "down":
            shared = left_point if float(left_point["price"]) <= float(right_point["price"]) else right_point
        else:
            shared = left_point if float(left_point["price"]) >= float(right_point["price"]) else right_point

        _apply_point(left, shared, "end")
        _apply_point(right, shared, "begin")
        left["projection_port_stitched"] = True
        right["projection_port_stitched"] = True
        ordered[pos] = left
        ordered[pos + 1] = right
        events.append(
            {
                "left_label": str(left.get("label") or ""),
                "right_label": str(right.get("label") or ""),
                "left_direction": left_direction,
                "shared_idx": int(shared["idx"]),
                "shared_price": float(shared["price"]),
                "shared_anchor_seg_idx": int(shared["anchor_seg_idx"]),
                "shared_anchor_side": str(shared["anchor_side"]),
                "rule": "stitch_adjacent_projection_ports_without_moving_group_boundary",
            }
        )
    return ordered, events


def _single_segment_groups(groups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "label": str(group.get("label") or ""),
            "start_seg_idx": _int(group.get("start_seg_idx")),
            "end_seg_idx": _int(group.get("end_seg_idx")),
            "segment_count": _int(group.get("segment_count")),
        }
        for group in groups
        if _int(group.get("segment_count")) == 1
    ]


def build_structure_extreme_projection_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    source_segments: Sequence[Mapping[str, Any]],
    stitch_adjacent_ports: bool = True,
) -> dict[str, Any]:
    """Keep structural group boundaries and move only projected draw endpoints to extremes."""

    seg_by_idx = _source_index_lookup(source_segments)
    logical_groups = [
        group
        for group in (
            _base_group_record(raw_group, seg_by_idx)
            for raw_group in sorted(groups, key=lambda item: _int(item.get("start_seg_idx")))
        )
        if group is not None
    ]
    projection_groups, extreme_events = _annotate_projection_ports(logical_groups, seg_by_idx)
    stitch_events: list[dict[str, Any]] = []
    if bool(stitch_adjacent_ports):
        projection_groups, stitch_events = _stitch_adjacent_projection_ports(projection_groups, seg_by_idx)

    singleton_groups = _single_segment_groups(projection_groups)
    return {
        "strategy": "structure_boundary_extreme_projection_v1",
        "rule": "preserve_group_start_end_segments_and_use_extremes_only_for_projected_draw_ports",
        "group_count": int(len(projection_groups)),
        "single_segment_group_count": int(len(singleton_groups)),
        "single_segment_groups": singleton_groups,
        "projection_extreme_port_adjustment_count": int(len(extreme_events)),
        "projection_extreme_port_events": extreme_events,
        "projection_port_stitch_count": int(len(stitch_events)),
        "projection_port_stitch_events": stitch_events,
        "refined_groups_for_l1": projection_groups,
    }


__all__ = ["build_structure_extreme_projection_groups"]
