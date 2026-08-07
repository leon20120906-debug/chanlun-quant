from __future__ import annotations

from typing import Any, Iterator, Mapping, Sequence

from ..analysis.complex_group_stage2 import L0TrendBlock
from .refinement_utils import (
    SAME_DIRECTION_RECUT_MAX_PARTITION_CANDIDATES,
    _float,
    _int,
    _net_displacement_direction_for_indices,
    _normalize_group_direction_to_net_displacement,
    _ordered_group_segment_indices,
    _projection_chain_label_base,
    _projection_chain_labels,
    _same_direction_group_pair,
    _segment_direction,
    _segment_endpoint_point,
    _segment_price_range,
)


def _group_projection_path_points(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    ordered_indices = _ordered_group_segment_indices(group=group, seg_by_idx=seg_by_idx)
    if not ordered_indices:
        return []
    first_seg = seg_by_idx.get(int(ordered_indices[0])) or {}
    points: list[dict[str, Any]] = [
        {
            "point_index": 0,
            "seg_idx": int(ordered_indices[0]),
            "anchor_side": "p1",
            "idx": _int(first_seg.get("begin_idx")),
            "t": str(first_seg.get("t1") or ""),
            "price": _float(first_seg.get("p1")),
        }
    ]
    for point_index, seg_idx in enumerate(ordered_indices, start=1):
        seg = seg_by_idx.get(int(seg_idx)) or {}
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


def _resolve_group_projection_extreme_ports(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    points = _group_projection_path_points(group=group, seg_by_idx=seg_by_idx)
    if len(points) < 2:
        return None
    direction = str(group.get("direction") or "").strip().lower()
    if direction not in {"up", "down"}:
        direction = _segment_direction(seg_by_idx.get(int(points[0]["seg_idx"])) or {}, "up")

    best_pair = (0, len(points) - 1)
    best_gain = float("-inf")
    best_span = -1

    if direction == "up":
        best_start = 0
        for end_pos in range(1, len(points)):
            gain = float(points[end_pos]["price"]) - float(points[best_start]["price"])
            span = end_pos - best_start
            if gain > best_gain or (gain == best_gain and span > best_span):
                best_pair = (best_start, end_pos)
                best_gain = float(gain)
                best_span = int(span)
            if float(points[end_pos]["price"]) < float(points[best_start]["price"]):
                best_start = end_pos
    else:
        best_start = 0
        for end_pos in range(1, len(points)):
            gain = float(points[best_start]["price"]) - float(points[end_pos]["price"])
            span = end_pos - best_start
            if gain > best_gain or (gain == best_gain and span > best_span):
                best_pair = (best_start, end_pos)
                best_gain = float(gain)
                best_span = int(span)
            if float(points[end_pos]["price"]) > float(points[best_start]["price"]):
                best_start = end_pos

    start_point = dict(points[best_pair[0]])
    end_point = dict(points[best_pair[1]])
    return {
        "projected_begin_idx": int(start_point["idx"]),
        "projected_end_idx": int(end_point["idx"]),
        "projected_t1": str(start_point["t"]),
        "projected_t2": str(end_point["t"]),
        "projected_p1": float(start_point["price"]),
        "projected_p2": float(end_point["price"]),
        "projected_begin_anchor_seg_idx": int(start_point["seg_idx"]),
        "projected_end_anchor_seg_idx": int(end_point["seg_idx"]),
        "projected_begin_anchor_side": str(start_point["anchor_side"]),
        "projected_end_anchor_side": str(end_point["anchor_side"]),
        "projected_anchor_reason": "max_displacement_extreme_pair",
        "projected_displacement": float(abs(float(end_point["price"]) - float(start_point["price"]))),
        "projected_span_points": int(best_pair[1] - best_pair[0]),
    }


def _annotate_groups_with_projection_extreme_ports(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    annotated: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for raw_group in groups:
        group = dict(raw_group)
        projected = _resolve_group_projection_extreme_ports(group=group, seg_by_idx=seg_by_idx)
        if projected is None:
            annotated.append(group)
            continue
        ordered_indices = _ordered_group_segment_indices(group=group, seg_by_idx=seg_by_idx)
        if not ordered_indices:
            annotated.append(group)
            continue
        first_seg = seg_by_idx.get(int(ordered_indices[0])) or {}
        last_seg = seg_by_idx.get(int(ordered_indices[-1])) or {}
        default_begin_idx = _int(first_seg.get("begin_idx"))
        default_end_idx = _int(last_seg.get("end_idx"))
        default_p1 = _float(first_seg.get("p1"))
        default_p2 = _float(last_seg.get("p2"))
        group.update(projected)
        if (
            int(projected["projected_begin_idx"]) != default_begin_idx
            or int(projected["projected_end_idx"]) != default_end_idx
            or float(projected["projected_p1"]) != default_p1
            or float(projected["projected_p2"]) != default_p2
        ):
            events.append(
                {
                    "label": str(group.get("label") or ""),
                    "direction": str(group.get("direction") or ""),
                    "start_seg_idx": _int(group.get("start_seg_idx")),
                    "end_seg_idx": _int(group.get("end_seg_idx")),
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
                    "projected_begin_anchor_side": str(projected["projected_begin_anchor_side"]),
                    "projected_end_anchor_side": str(projected["projected_end_anchor_side"]),
                    "projected_displacement": float(projected["projected_displacement"]),
                }
            )
        annotated.append(group)
    return annotated, events


def _group_projected_begin_point(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    ordered_indices = _ordered_group_segment_indices(group=group, seg_by_idx=seg_by_idx)
    if not ordered_indices:
        return None
    first_seg_idx = int(ordered_indices[0])
    first_seg = seg_by_idx.get(first_seg_idx) or {}
    return {
        "idx": int(group.get("projected_begin_idx", _int(first_seg.get("begin_idx")))),
        "t": str(group.get("projected_t1", str(first_seg.get("t1") or ""))),
        "price": float(group.get("projected_p1", _float(first_seg.get("p1")))),
        "anchor_seg_idx": int(group.get("projected_begin_anchor_seg_idx", first_seg_idx)),
        "anchor_side": str(group.get("projected_begin_anchor_side", "p1")),
    }


def _group_projected_end_point(
    *,
    group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    ordered_indices = _ordered_group_segment_indices(group=group, seg_by_idx=seg_by_idx)
    if not ordered_indices:
        return None
    last_seg_idx = int(ordered_indices[-1])
    last_seg = seg_by_idx.get(last_seg_idx) or {}
    return {
        "idx": int(group.get("projected_end_idx", _int(last_seg.get("end_idx")))),
        "t": str(group.get("projected_t2", str(last_seg.get("t2") or ""))),
        "price": float(group.get("projected_p2", _float(last_seg.get("p2")))),
        "anchor_seg_idx": int(group.get("projected_end_anchor_seg_idx", last_seg_idx)),
        "anchor_side": str(group.get("projected_end_anchor_side", "p2")),
    }


def _apply_projected_end_point(
    *,
    group: dict[str, Any],
    point: Mapping[str, Any],
) -> None:
    group["projected_end_idx"] = int(point["idx"])
    group["projected_t2"] = str(point["t"])
    group["projected_p2"] = float(point["price"])
    group["projected_end_anchor_seg_idx"] = int(point["anchor_seg_idx"])
    group["projected_end_anchor_side"] = str(point["anchor_side"])


def _apply_projected_begin_point(
    *,
    group: dict[str, Any],
    point: Mapping[str, Any],
) -> None:
    group["projected_begin_idx"] = int(point["idx"])
    group["projected_t1"] = str(point["t"])
    group["projected_p1"] = float(point["price"])
    group["projected_begin_anchor_seg_idx"] = int(point["anchor_seg_idx"])
    group["projected_begin_anchor_side"] = str(point["anchor_side"])


def _stitch_projection_ports_in_time_order(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    if len(ordered) <= 1:
        return ordered, []
    events: list[dict[str, Any]] = []
    for pos in range(len(ordered) - 1):
        left_group = dict(ordered[pos])
        right_group = dict(ordered[pos + 1])
        left_point = _group_projected_end_point(group=left_group, seg_by_idx=seg_by_idx)
        right_point = _group_projected_begin_point(group=right_group, seg_by_idx=seg_by_idx)
        if left_point is None or right_point is None:
            continue
        same_point = (
            int(left_point["idx"]) == int(right_point["idx"])
            and str(left_point["t"]) == str(right_point["t"])
            and float(left_point["price"]) == float(right_point["price"])
        )
        if same_point:
            continue
        left_direction = str(left_group.get("direction") or "").strip().lower()
        if left_direction not in {"up", "down"}:
            left_direction = _net_displacement_direction_for_indices(
                seg_by_idx=seg_by_idx,
                segment_indices=_ordered_group_segment_indices(group=left_group, seg_by_idx=seg_by_idx),
                fallback="up",
            )
        if left_direction == "down":
            selected_point = dict(left_point if float(left_point["price"]) <= float(right_point["price"]) else right_point)
        else:
            selected_point = dict(left_point if float(left_point["price"]) >= float(right_point["price"]) else right_point)
        _apply_projected_end_point(group=left_group, point=selected_point)
        _apply_projected_begin_point(group=right_group, point=selected_point)
        left_group["projected_port_stitched"] = True
        right_group["projected_port_stitched"] = True
        ordered[pos] = left_group
        ordered[pos + 1] = right_group
        events.append(
            {
                "left_label": str(left_group.get("label") or ""),
                "right_label": str(right_group.get("label") or ""),
                "left_direction": str(left_direction),
                "left_old_end_idx": int(left_point["idx"]),
                "left_old_end_price": float(left_point["price"]),
                "right_old_begin_idx": int(right_point["idx"]),
                "right_old_begin_price": float(right_point["price"]),
                "shared_idx": int(selected_point["idx"]),
                "shared_price": float(selected_point["price"]),
                "shared_anchor_seg_idx": int(selected_point["anchor_seg_idx"]),
                "shared_anchor_side": str(selected_point["anchor_side"]),
            }
        )
    return ordered, events


def _build_atomic_blocks(*, start_seg_idx: int, end_seg_idx: int) -> tuple[L0TrendBlock, ...]:
    return tuple(
        L0TrendBlock(
            start_seg_idx=int(seg_idx),
            end_seg_idx=int(seg_idx),
            completion_reason="atomic_release",
        )
        for seg_idx in range(int(start_seg_idx), int(end_seg_idx) + 1)
    )


def _partition_signature(groups: Sequence[Mapping[str, Any]]) -> tuple[tuple[int, int, int], ...]:
    ordered = sorted(
        (
            (
                _int(item.get("start_seg_idx")),
                _int(item.get("end_seg_idx")),
                _int(item.get("segment_count")),
            )
            for item in groups
        ),
        key=lambda item: (item[0], item[1], item[2]),
    )
    return tuple(ordered)


def _rebuild_group_for_range(
    *,
    base_group: Mapping[str, Any],
    start_seg_idx: int,
    end_seg_idx: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    if int(end_seg_idx) < int(start_seg_idx):
        return None
    source_indices = [idx for idx in range(int(start_seg_idx), int(end_seg_idx) + 1) if idx in seg_by_idx]
    if not source_indices:
        return None
    first_seg = seg_by_idx[source_indices[0]]
    price_low, price_high = _segment_price_range(seg_by_idx, source_indices)
    group = dict(base_group)
    group["segment_indices"] = list(source_indices)
    group["start_seg_idx"] = int(source_indices[0])
    group["end_seg_idx"] = int(source_indices[-1])
    group["segment_count"] = int(len(source_indices))
    group["direction"] = _segment_direction(first_seg, str(base_group.get("direction") or "up"))
    group["price_low"] = float(price_low)
    group["price_high"] = float(price_high)
    absorbed = [int(v) for v in list(base_group.get("absorbed_singletons") or [])]
    group["absorbed_singletons"] = [idx for idx in absorbed if source_indices[0] <= idx <= source_indices[-1]]
    return group


def _merge_two_same_direction_groups(
    *,
    left_group: Mapping[str, Any],
    right_group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    normalize_merged_direction_to_net_displacement: bool = False,
) -> dict[str, Any]:
    start_seg_idx = min(_int(left_group.get("start_seg_idx")), _int(right_group.get("start_seg_idx")))
    end_seg_idx = max(_int(left_group.get("end_seg_idx")), _int(right_group.get("end_seg_idx")))
    merged = _rebuild_group_for_range(
        base_group=dict(left_group),
        start_seg_idx=start_seg_idx,
        end_seg_idx=end_seg_idx,
        seg_by_idx=seg_by_idx,
    ) or dict(left_group)
    left_sources = [str(v) for v in list(left_group.get("source_labels") or [])]
    right_sources = [str(v) for v in list(right_group.get("source_labels") or [])]
    merged["source_labels"] = list(dict.fromkeys([*left_sources, *right_sources]))
    left_absorbed = [int(v) for v in list(left_group.get("absorbed_singletons") or [])]
    right_absorbed = [int(v) for v in list(right_group.get("absorbed_singletons") or [])]
    merged["absorbed_singletons"] = sorted(set([*left_absorbed, *right_absorbed]))
    merged["stage2_completion_reason"] = "post_merge_same_direction"
    merged["post_merge_same_direction"] = True
    if bool(normalize_merged_direction_to_net_displacement):
        merged["direction"] = _net_displacement_direction_for_indices(
            seg_by_idx=seg_by_idx,
            segment_indices=[int(v) for v in list(merged.get("segment_indices") or [])],
            fallback=str(merged.get("direction") or "up"),
        )
    return merged


def _merge_adjacent_same_direction_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    normalize_merged_direction_to_net_displacement: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    if not ordered:
        return [], 0
    merged_count = 0
    result: list[dict[str, Any]] = [dict(ordered[0])]
    for candidate in ordered[1:]:
        last = result[-1]
        last_dir = str(last.get("direction") or "").strip().lower()
        cand_dir = str(candidate.get("direction") or "").strip().lower()
        if last_dir in {"up", "down"} and last_dir == cand_dir:
            result[-1] = _merge_two_same_direction_groups(
                left_group=last,
                right_group=candidate,
                seg_by_idx=seg_by_idx,
                normalize_merged_direction_to_net_displacement=bool(
                    normalize_merged_direction_to_net_displacement
                ),
            )
            merged_count += 1
            continue
        result.append(dict(candidate))
    return result, merged_count


def _merge_projection_same_direction_pair(
    *,
    left_group: Mapping[str, Any],
    right_group: Mapping[str, Any],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    merged = _merge_two_same_direction_groups(
        left_group=left_group,
        right_group=right_group,
        seg_by_idx=seg_by_idx,
        normalize_merged_direction_to_net_displacement=True,
    )
    merged_labels = [*_projection_chain_labels(left_group), *_projection_chain_labels(right_group)]
    merged["label"] = (
        f"{_projection_chain_label_base(merged)}"
        f"_RC_{_int(merged.get('start_seg_idx'))}_{_int(merged.get('end_seg_idx'))}"
    )
    merged["stage2_completion_reason"] = "resolved_same_direction_chain"
    merged["resolved_same_direction_chain"] = True
    merged["resolved_same_direction_chain_group_count"] = int(len(merged_labels))
    merged["resolved_same_direction_chain_labels"] = merged_labels
    return merged


def _merge_projection_same_direction_chain(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    chain = [dict(item) for item in groups]
    if not chain:
        raise ValueError("same-direction chain is empty")
    merged = dict(chain[0])
    for item in chain[1:]:
        merged = _merge_projection_same_direction_pair(
            left_group=merged,
            right_group=item,
            seg_by_idx=seg_by_idx,
        )
    return merged


def _segment_p2_points_for_span(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    for seg_idx in range(int(start_seg_idx), int(end_seg_idx) + 1):
        seg = seg_by_idx.get(int(seg_idx))
        if seg is None:
            continue
        points.append(_segment_endpoint_point(seg=seg, anchor_side="p2"))
    return points


def _projection_group_for_indices(
    *,
    base_group: Mapping[str, Any],
    segment_indices: Sequence[int],
    label_suffix: str,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any] | None:
    ordered_indices = [int(idx) for idx in segment_indices if int(idx) in seg_by_idx]
    if not ordered_indices:
        return None
    rebuilt = _rebuild_group_for_range(
        base_group=base_group,
        start_seg_idx=int(ordered_indices[0]),
        end_seg_idx=int(ordered_indices[-1]),
        seg_by_idx=seg_by_idx,
    )
    if rebuilt is None:
        return None
    rebuilt["segment_indices"] = list(ordered_indices)
    rebuilt["start_seg_idx"] = int(ordered_indices[0])
    rebuilt["end_seg_idx"] = int(ordered_indices[-1])
    rebuilt["segment_count"] = int(len(ordered_indices))
    rebuilt["direction"] = _net_displacement_direction_for_indices(
        seg_by_idx=seg_by_idx,
        segment_indices=ordered_indices,
        fallback=str(base_group.get("direction") or "up"),
    )
    base_label = _projection_chain_label_base(base_group)
    rebuilt["label"] = f"{base_label}_SR_{label_suffix}_{ordered_indices[0]}_{ordered_indices[-1]}"
    rebuilt["stage2_completion_reason"] = "same_source_same_direction_recut"
    rebuilt["same_source_same_direction_recut"] = True
    return rebuilt


def _partition_odd_three_blocks(indices: Sequence[int]) -> list[tuple[list[int], list[int], list[int]]]:
    ordered = [int(v) for v in indices]
    n = len(ordered)
    partitions: list[tuple[list[int], list[int], list[int]]] = []
    for first_len in range(3, n - 5 + 1, 2):
        for second_len in range(3, n - first_len - 2 + 1, 2):
            third_len = n - first_len - second_len
            if third_len < 3 or third_len % 2 == 0:
                continue
            partitions.append(
                (
                    ordered[:first_len],
                    ordered[first_len : first_len + second_len],
                    ordered[first_len + second_len :],
                )
            )
    return partitions


def _iter_partition_odd_blocks(
    indices: Sequence[int],
    block_count: int,
    *,
    max_candidates: int = SAME_DIRECTION_RECUT_MAX_PARTITION_CANDIDATES,
) -> Iterator[list[list[int]]]:
    ordered = [int(v) for v in indices]
    if block_count == 3:
        for pos, item in enumerate(_partition_odd_three_blocks(ordered)):
            if pos >= int(max_candidates):
                return
            yield list(item)
        return
    n = len(ordered)
    emitted = 0

    def rec(start: int, remaining_blocks: int, current: list[list[int]]) -> Any:
        nonlocal emitted
        if emitted >= int(max_candidates):
            return
        if remaining_blocks == 1:
            tail = ordered[start:]
            if len(tail) >= 3 and len(tail) % 2 == 1:
                emitted += 1
                yield [*current, tail]
            return
        min_tail = 3 * (remaining_blocks - 1)
        max_len = n - start - min_tail
        for length in range(3, max_len + 1, 2):
            if emitted >= int(max_candidates):
                return
            yield from rec(start + length, remaining_blocks - 1, [*current, ordered[start : start + length]])

    yield from rec(0, int(block_count), [])


def _partition_odd_blocks(indices: Sequence[int], block_count: int) -> list[list[list[int]]]:
    return list(_iter_partition_odd_blocks(indices, block_count))


def _diagnose_adjacent_same_direction_projection_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    events: list[dict[str, Any]] = []
    for pos in range(len(ordered) - 1):
        left = dict(ordered[pos])
        right = dict(ordered[pos + 1])
        if not _same_direction_group_pair(left_group=left, right_group=right):
            continue
        events.append(
            {
                "position": int(pos),
                "direction": str(left.get("direction") or "").strip().lower(),
                "left_label": str(left.get("label") or ""),
                "right_label": str(right.get("label") or ""),
                "left_range": [_int(left.get("start_seg_idx")), _int(left.get("end_seg_idx"))],
                "right_range": [_int(right.get("start_seg_idx")), _int(right.get("end_seg_idx"))],
                "left_source_labels": [str(v) for v in list(left.get("source_labels") or [])],
                "right_source_labels": [str(v) for v in list(right.get("source_labels") or [])],
                "diagnosis": "projection_layer_diagnostic_only_no_boundary_change",
            }
        )
    return events


def _normalize_projection_logical_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    normalize_group_direction_to_endpoint_net_displacement: bool,
) -> list[dict[str, Any]]:
    logical_groups = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    if bool(normalize_group_direction_to_endpoint_net_displacement):
        logical_groups = _normalize_group_direction_to_net_displacement(
            groups=logical_groups,
            seg_by_idx=seg_by_idx,
        )
    return logical_groups


def _apply_projection_ports(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    projection_groups, projection_extreme_port_events = _annotate_groups_with_projection_extreme_ports(
        groups=groups,
        seg_by_idx=seg_by_idx,
    )
    projection_groups, projection_port_stitch_events = _stitch_projection_ports_in_time_order(
        groups=projection_groups,
        seg_by_idx=seg_by_idx,
    )
    return projection_groups, projection_extreme_port_events, projection_port_stitch_events
