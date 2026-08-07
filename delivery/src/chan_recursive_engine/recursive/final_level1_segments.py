from __future__ import annotations

from typing import Any, Mapping

from ..io.models import SegmentRecord

from .final_level1_replacement import _line_direction


def _build_final_l1_segments(
    shapes: list[dict[str, Any]],
    *,
    current_center_replacement_lines: list[dict[str, Any]],
    l1_center_replacement_paths: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    current_center_map = {int(item["center_l1_idx"]): item for item in current_center_replacement_lines}
    l1_center_path_map = {int(item["center_l1_idx"]): item for item in l1_center_replacement_paths}

    final_segments: list[dict[str, Any]] = []
    next_id = 0
    for shape in shapes:
        l1_idx = int(shape["l1_idx"])
        movement_type = str(shape.get("type") or "")

        if movement_type in {"TREND_UP", "TREND_DOWN"}:
            start_idx = float(int(shape["start_idx"]))
            end_idx = float(int(shape["end_idx"]) + 1)
            start_price = float(shape["price_start"])
            end_price = float(shape["price_end"])
            final_segments.append(
                {
                    "final_segment_id": int(next_id),
                    "geometry": "line",
                    "role": "trend",
                    "source_l1_idx": int(l1_idx),
                    "source_type": movement_type,
                    "start_idx": start_idx,
                    "end_idx": end_idx,
                    "start_price": start_price,
                    "end_price": end_price,
                    "direction": _line_direction(start_price, end_price),
                }
            )
            next_id += 1
            continue

        if movement_type != "CONSOLIDATION":
            continue

        current_line = current_center_map.get(int(l1_idx))
        if current_line is not None:
            start_idx = float(current_line["start_idx"])
            end_idx = float(current_line["end_idx"])
            start_price = float(current_line["start_price"])
            end_price = float(current_line["end_price"])
            final_segments.append(
                {
                    "final_segment_id": int(next_id),
                    "geometry": "line",
                    "role": "gray_center_replacement",
                    "source_l1_idx": int(l1_idx),
                    "source_type": "CONSOLIDATION",
                    "center_region_id": (
                        None if current_line.get("center_region_id") is None else int(current_line["center_region_id"])
                    ),
                    "start_idx": start_idx,
                    "end_idx": end_idx,
                    "start_price": start_price,
                    "end_price": end_price,
                    "direction": _line_direction(start_price, end_price),
                }
            )
            next_id += 1
            continue

        l1_path = l1_center_path_map.get(int(l1_idx))
        if l1_path is not None:
            points = list(l1_path.get("points") or [])
            part_count = max(0, len(points) - 1)
            for part_idx, (p1, p2) in enumerate(zip(points, points[1:]), start=1):
                start_idx = float(p1["idx"])
                end_idx = float(p2["idx"])
                start_price = float(p1["price"])
                end_price = float(p2["price"])
                final_segments.append(
                    {
                        "final_segment_id": int(next_id),
                        "geometry": "line",
                        "role": "l1_center_replacement",
                        "source_l1_idx": int(l1_idx),
                        "source_type": "CONSOLIDATION",
                        "center_region_id": (
                            None if l1_path.get("center_region_id") is None else int(l1_path["center_region_id"])
                        ),
                        "mode": str(l1_path.get("mode") or ""),
                        "part_index": int(part_idx),
                        "part_count": int(part_count),
                        "start_idx": start_idx,
                        "end_idx": end_idx,
                        "start_price": start_price,
                        "end_price": end_price,
                        "direction": _line_direction(start_price, end_price),
                    }
                )
                next_id += 1
            continue

        start_idx = float(int(shape["start_idx"]))
        end_idx = float(int(shape["end_idx"]) + 1)
        center_high = float(shape["center_high"])
        center_low = float(shape["center_low"])
        final_segments.append(
            {
                "final_segment_id": int(next_id),
                "geometry": "box",
                "role": "center_box",
                "source_l1_idx": int(l1_idx),
                "source_type": "CONSOLIDATION",
                "center_region_id": (
                    None if shape.get("center_region_id") is None else int(shape["center_region_id"])
                ),
                "level_decision": str(shape.get("center_region_level_decision") or ""),
                "start_idx": start_idx,
                "end_idx": end_idx,
                "high": center_high,
                "low": center_low,
            }
        )
        next_id += 1

    return final_segments


def _collect_adjacent_line_gap_records(final_l1_segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    for left, right in zip(final_l1_segments, final_l1_segments[1:]):
        if str(left.get("geometry")) != "line" or str(right.get("geometry")) != "line":
            continue
        left_end_idx = float(left["end_idx"])
        right_start_idx = float(right["start_idx"])
        left_end_price = float(left["end_price"])
        right_start_price = float(right["start_price"])
        idx_gap = float(right_start_idx - left_end_idx)
        price_gap = float(right_start_price - left_end_price)
        if abs(idx_gap) <= 1e-9 and abs(price_gap) <= 1e-9:
            continue
        gaps.append(
            {
                "left_final_segment_id": int(left["final_segment_id"]),
                "right_final_segment_id": int(right["final_segment_id"]),
                "left_role": str(left.get("role") or ""),
                "right_role": str(right.get("role") or ""),
                "idx_gap": idx_gap,
                "price_gap": price_gap,
            }
        )
    return gaps


def _infer_pivot_side(prev_price: float, pivot_price: float, next_price: float) -> str | None:
    prev_delta = float(pivot_price) - float(prev_price)
    next_delta = float(next_price) - float(pivot_price)
    if prev_delta < 0.0 < next_delta:
        return "low"
    if prev_delta > 0.0 > next_delta:
        return "high"

    endpoint_min = min(float(prev_price), float(next_price))
    endpoint_max = max(float(prev_price), float(next_price))
    if float(pivot_price) <= endpoint_min:
        return "low"
    if float(pivot_price) >= endpoint_max:
        return "high"
    return None


def _pick_extreme_idx_near(
    *,
    candidate_idx: int,
    start_idx: int,
    end_idx: int,
    l0_segments: Mapping[int, Mapping[str, Any]] | None,
    pivot_side: str | None,
    search_radius: int = 2,
) -> int:
    clamped_candidate = max(int(start_idx), min(int(candidate_idx), int(end_idx)))
    if not l0_segments:
        return int(clamped_candidate)

    local_candidates = [
        idx
        for idx in range(clamped_candidate - int(search_radius), clamped_candidate + int(search_radius) + 1)
        if int(start_idx) <= idx <= int(end_idx) and idx in l0_segments
    ]
    if not local_candidates:
        local_candidates = [idx for idx in range(int(start_idx), int(end_idx) + 1) if idx in l0_segments]
    if not local_candidates:
        return int(clamped_candidate)

    if pivot_side == "low":
        target_idx = min(
            local_candidates,
            key=lambda idx: (float(l0_segments[idx]["low"]), abs(idx - clamped_candidate), idx),
        )
    elif pivot_side == "high":
        target_idx = max(
            local_candidates,
            key=lambda idx: (float(l0_segments[idx]["high"]), -abs(idx - clamped_candidate), -idx),
        )
    else:
        target_idx = min(local_candidates, key=lambda idx: (abs(idx - clamped_candidate), idx))
    return int(target_idx)


def _build_ranges_from_boundary_starts(
    *,
    start_idx: int,
    end_idx: int,
    boundary_starts: list[int],
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    cursor = int(start_idx)
    for boundary_start in boundary_starts:
        part_end = int(boundary_start) - 1
        ranges.append((int(cursor), int(part_end)))
        cursor = int(boundary_start)
    ranges.append((int(cursor), int(end_idx)))
    return ranges


def _split_source_range(
    start_idx: int,
    end_idx: int,
    part_count: int,
    *,
    points: list[Mapping[str, Any]] | None = None,
    l0_segments: Mapping[int, Mapping[str, Any]] | None = None,
) -> tuple[list[tuple[int, int]], str, list[int]]:
    start = int(start_idx)
    end = int(end_idx)
    if end < start:
        raise ValueError(f"invalid source range: {start_idx}..{end_idx}")
    total = end - start + 1
    actual_part_count = max(1, min(int(part_count), total))
    if actual_part_count <= 1:
        return [(int(start), int(end))], "single_part", []

    boundary_count = actual_part_count - 1
    boundary_candidates: list[int] = []
    if points and len(points) >= 3:
        interior_points = list(points[1:-1])
        for point_pos, point in enumerate(interior_points):
            if point_pos >= boundary_count:
                break
            raw_boundary_start = int(round(float(point.get("idx", start))))
            raw_boundary_start = max(start + 1, min(raw_boundary_start, end))
            prev_point = points[point_pos]
            next_point = points[point_pos + 2]
            pivot_side = _infer_pivot_side(
                float(prev_point.get("price", 0.0)),
                float(point.get("price", 0.0)),
                float(next_point.get("price", 0.0)),
            )
            snapped_boundary_start = _pick_extreme_idx_near(
                candidate_idx=int(raw_boundary_start),
                start_idx=int(start),
                end_idx=int(end),
                l0_segments=l0_segments,
                pivot_side=pivot_side,
            )
            boundary_candidates.append(int(snapped_boundary_start))

    if len(boundary_candidates) < boundary_count:
        for part_idx in range(1, boundary_count + 1):
            equal_boundary_start = start + (total * part_idx) // actual_part_count
            equal_boundary_start = max(start + 1, min(equal_boundary_start, end))
            boundary_candidates.append(int(equal_boundary_start))

    boundary_candidates = boundary_candidates[:boundary_count]
    if not boundary_candidates:
        return [(int(start), int(end))], "single_part", []

    normalized_boundaries: list[int] = []
    for idx, candidate in enumerate(boundary_candidates):
        min_allowed = start + idx + 1
        max_allowed = end - (boundary_count - idx - 1)
        value = max(min_allowed, min(int(candidate), max_allowed))
        if normalized_boundaries:
            value = max(value, normalized_boundaries[-1] + 1)
        normalized_boundaries.append(int(value))

    for idx in range(len(normalized_boundaries) - 2, -1, -1):
        max_allowed = normalized_boundaries[idx + 1] - 1
        min_allowed = start + idx + 1
        normalized_boundaries[idx] = max(min_allowed, min(int(normalized_boundaries[idx]), int(max_allowed)))

    ranges = _build_ranges_from_boundary_starts(
        start_idx=int(start),
        end_idx=int(end),
        boundary_starts=[int(v) for v in normalized_boundaries],
    )
    split_rule = (
        "path_breakpoint_extreme_snap"
        if points and len(points) >= 3
        else "equal_split_by_part_count"
    )
    return ranges, split_rule, [int(v) for v in normalized_boundaries]


def _make_segment_record(
    *,
    segment_idx: int,
    source_begin_idx: int,
    source_end_idx: int,
    p1: float,
    p2: float,
    l0_segments: Mapping[int, Mapping[str, Any]],
    is_sure: bool,
) -> SegmentRecord:
    range_indices = [idx for idx in range(int(source_begin_idx), int(source_end_idx) + 1) if idx in l0_segments]
    if not range_indices:
        raise ValueError(f"source range has no L0 segments: {source_begin_idx}..{source_end_idx}")

    first = l0_segments[int(range_indices[0])]
    last = l0_segments[int(range_indices[-1])]
    range_high = max(float(l0_segments[idx]["high"]) for idx in range_indices)
    range_low = min(float(l0_segments[idx]["low"]) for idx in range_indices)
    high = max(float(range_high), float(p1), float(p2))
    low = min(float(range_low), float(p1), float(p2))
    direction = "UP" if float(p2) >= float(p1) else "DOWN"
    return SegmentRecord(
        idx=int(segment_idx),
        begin_idx=int(first["begin_idx"]),
        end_idx=int(last["end_idx"]),
        t1=str(first["t1"]),
        t2=str(last["t2"]),
        p1=float(p1),
        p2=float(p2),
        high=float(high),
        low=float(low),
        dir=direction,
        is_sure=bool(is_sure),
        source_begin_idx=int(source_begin_idx),
        source_end_idx=int(source_end_idx),
    )


def _build_final_level1_segment_records(
    shapes: list[dict[str, Any]],
    *,
    current_center_replacement_lines: list[dict[str, Any]],
    l1_center_replacement_paths: list[dict[str, Any]],
    l0_segments: Mapping[int, Mapping[str, Any]],
    l1_segments_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    current_center_map = {int(item["center_l1_idx"]): item for item in current_center_replacement_lines}
    l1_center_path_map = {int(item["center_l1_idx"]): item for item in l1_center_replacement_paths}

    records: list[dict[str, Any]] = []
    annotations: list[dict[str, Any]] = []
    next_idx = 0

    for shape in shapes:
        l1_idx = int(shape["l1_idx"])
        movement_type = str(shape.get("type") or "")
        source_l1_indices = [int(v) for v in shape.get("source_l1_indices") or [l1_idx]]
        is_sure = all(bool(l1_segments_by_idx.get(int(v), {}).get("is_sure", False)) for v in source_l1_indices)

        if movement_type in {"TREND_UP", "TREND_DOWN"}:
            record = _make_segment_record(
                segment_idx=next_idx,
                source_begin_idx=int(shape["start_idx"]),
                source_end_idx=int(shape["end_idx"]),
                p1=float(shape["price_start"]),
                p2=float(shape["price_end"]),
                l0_segments=l0_segments,
                is_sure=is_sure,
            )
            records.append(record.to_dict())
            annotations.append(
                {
                    "idx": int(next_idx),
                    "role": "trend",
                    "source_l1_idx": int(l1_idx),
                    "source_l1_indices": source_l1_indices,
                    "source_type": movement_type,
                }
            )
            next_idx += 1
            continue

        if movement_type != "CONSOLIDATION":
            continue

        current_line = current_center_map.get(int(l1_idx))
        if current_line is not None:
            record = _make_segment_record(
                segment_idx=next_idx,
                source_begin_idx=int(shape["start_idx"]),
                source_end_idx=int(shape["end_idx"]),
                p1=float(current_line["start_price"]),
                p2=float(current_line["end_price"]),
                l0_segments=l0_segments,
                is_sure=is_sure,
            )
            records.append(record.to_dict())
            annotations.append(
                {
                    "idx": int(next_idx),
                    "role": "gray_center_replacement",
                    "source_l1_idx": int(l1_idx),
                    "source_l1_indices": source_l1_indices,
                    "center_region_id": (
                        None if shape.get("center_region_id") is None else int(shape["center_region_id"])
                    ),
                }
            )
            next_idx += 1
            continue

        l1_path = l1_center_path_map.get(int(l1_idx))
        if l1_path is not None:
            points = list(l1_path.get("points") or [])
            part_count = max(0, len(points) - 1)
            source_ranges, split_rule, split_boundary_starts = _split_source_range(
                int(shape["start_idx"]),
                int(shape["end_idx"]),
                part_count,
                points=points,
                l0_segments=l0_segments,
            )
            vertex_prices = [float(point.get("price", 0.0)) for point in points]
            split_boundary_pivot_prices: list[float] = []
            if (
                str(split_rule) == "path_breakpoint_extreme_snap"
                and len(points) >= 3
                and split_boundary_starts
            ):
                max_internal = min(len(points) - 2, len(split_boundary_starts))
                for boundary_idx in range(max_internal):
                    interior_pos = boundary_idx + 1
                    prev_price = float(points[interior_pos - 1].get("price", 0.0))
                    pivot_price = float(points[interior_pos].get("price", 0.0))
                    next_price = float(points[interior_pos + 1].get("price", 0.0))
                    pivot_side = _infer_pivot_side(prev_price, pivot_price, next_price)
                    snapped_idx = _pick_extreme_idx_near(
                        candidate_idx=int(split_boundary_starts[boundary_idx]),
                        start_idx=int(shape["start_idx"]),
                        end_idx=int(shape["end_idx"]),
                        l0_segments=l0_segments,
                        pivot_side=pivot_side,
                    )
                    snapped_price = pivot_price
                    if snapped_idx in l0_segments:
                        if pivot_side == "low":
                            snapped_price = float(l0_segments[snapped_idx]["low"])
                        elif pivot_side == "high":
                            snapped_price = float(l0_segments[snapped_idx]["high"])
                    vertex_prices[interior_pos] = float(snapped_price)
                    split_boundary_pivot_prices.append(float(snapped_price))
            else:
                split_boundary_pivot_prices = [
                    float(points[idx].get("price", 0.0))
                    for idx in range(1, min(len(points) - 1, len(split_boundary_starts) + 1))
                ]
            for part_idx, ((part_start, part_end), (p1, p2)) in enumerate(zip(source_ranges, zip(points, points[1:])), start=1):
                record = _make_segment_record(
                    segment_idx=next_idx,
                    source_begin_idx=int(part_start),
                    source_end_idx=int(part_end),
                    p1=float(vertex_prices[part_idx - 1]),
                    p2=float(vertex_prices[part_idx]),
                    l0_segments=l0_segments,
                    is_sure=is_sure,
                )
                records.append(record.to_dict())
                annotations.append(
                    {
                        "idx": int(next_idx),
                        "role": "l1_center_replacement",
                        "source_l1_idx": int(l1_idx),
                        "source_l1_indices": source_l1_indices,
                        "center_region_id": (
                            None if shape.get("center_region_id") is None else int(shape["center_region_id"])
                        ),
                        "mode": str(l1_path.get("mode") or ""),
                        "part_index": int(part_idx),
                        "part_count": int(len(source_ranges)),
                        "source_range_rule": str(split_rule),
                        "split_boundary_starts": [int(v) for v in split_boundary_starts],
                        "split_boundary_pivot_prices": [float(v) for v in split_boundary_pivot_prices],
                    }
                )
                next_idx += 1
            continue

        record = _make_segment_record(
            segment_idx=next_idx,
            source_begin_idx=int(shape["start_idx"]),
            source_end_idx=int(shape["end_idx"]),
            p1=float(shape["raw_price_start"]),
            p2=float(shape["raw_price_end"]),
            l0_segments=l0_segments,
            is_sure=is_sure,
        )
        records.append(record.to_dict())
        annotations.append(
            {
                "idx": int(next_idx),
                "role": "center_fallback",
                "source_l1_idx": int(l1_idx),
                "source_l1_indices": source_l1_indices,
                "center_region_id": (
                    None if shape.get("center_region_id") is None else int(shape["center_region_id"])
                ),
            }
        )
        next_idx += 1

    return records, annotations


def _collect_adjacent_segment_gap_records(final_l1_segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    for left, right in zip(final_l1_segments, final_l1_segments[1:]):
        left_source_end = int(left["source_end_idx"])
        right_source_begin = int(right["source_begin_idx"])
        idx_gap = int(right_source_begin - left_source_end - 1)
        price_gap = float(float(right["p1"]) - float(left["p2"]))
        if idx_gap == 0 and abs(price_gap) <= 1e-9:
            continue
        gaps.append(
            {
                "left_idx": int(left["idx"]),
                "right_idx": int(right["idx"]),
                "left_source_end_idx": int(left_source_end),
                "right_source_begin_idx": int(right_source_begin),
                "source_idx_gap": int(idx_gap),
                "price_gap": float(price_gap),
            }
        )
    return gaps
