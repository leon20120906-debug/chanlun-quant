from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from .chan_core.ZS.center_engine import build_trend_split_pipeline, build_zs_list
from .chan_core.ZS.inter_center_trend_processor import build_inter_center_trend_process
from .io.models import SegmentRecord, ZSRecord
from .levels import STRUCTURE_CENTER, STRUCTURE_EXPANSION, STRUCTURE_CONNECTOR, STRICT_CENTER_L1_UPGRADE_SEGMENT_COUNT


def _annotate_segment_structure(segment_records: list[SegmentRecord], zs_records: list[ZSRecord]) -> list[SegmentRecord]:
    if not segment_records:
        return []
    if not zs_records:
        return [
            replace(
                segment,
                structure_type=STRUCTURE_CONNECTOR,
                structure_owner_zs_idx=None,
            )
            for segment in segment_records
        ]

    ordered_zs = sorted(zs_records, key=lambda item: (int(item.start_segment_idx), int(item.end_segment_idx), int(item.idx)))

    annotated: list[SegmentRecord] = []
    for segment in segment_records:
        owner = None
        for zs in reversed(ordered_zs):
            if int(zs.start_segment_idx) <= int(segment.idx) <= int(zs.end_segment_idx):
                owner = zs
                break
        if owner is None:
            annotated.append(
                replace(
                    segment,
                    structure_type=STRUCTURE_CONNECTOR,
                    structure_owner_zs_idx=None,
                )
            )
            continue

        is_expansion = bool(float(segment.high) > float(owner.zg) or float(segment.low) < float(owner.zd))
        annotated.append(
            replace(
                segment,
                structure_type=STRUCTURE_EXPANSION if is_expansion else STRUCTURE_CENTER,
                structure_owner_zs_idx=int(owner.idx),
            )
        )
    return annotated


def _segment_to_inter_center_input(segment: SegmentRecord) -> dict[str, Any]:
    direction = str(segment.dir or "").strip().lower()
    if direction not in {"up", "down"}:
        direction = "up" if float(segment.p2) >= float(segment.p1) else "down"
    return {
        "index": int(segment.idx),
        "orig_index": int(segment.idx),
        "begin_idx": int(segment.begin_idx),
        "end_idx": int(segment.end_idx),
        "start_time": segment.t1,
        "end_time": segment.t2,
        "start_price": float(segment.p1),
        "end_price": float(segment.p2),
        "high": float(segment.high),
        "low": float(segment.low),
        "direction": direction,
    }


def _direction_from_segment_indices(indices: list[int], segment_records: Mapping[int, SegmentRecord]) -> str:
    if not indices:
        return "up"
    first = segment_records[int(indices[0])]
    last = segment_records[int(indices[-1])]
    return "up" if float(last.p2) >= float(first.p1) else "down"


def _make_non_center_range_item(
    *,
    range_id: int,
    indices: list[int],
    segment_records: Mapping[int, SegmentRecord],
    source: str,
    base_interval_start_seg_index: int | None = None,
    base_interval_end_seg_index: int | None = None,
    group_id: int | None = None,
    parity: str | None = None,
) -> dict[str, Any]:
    return {
        "range_id": int(range_id),
        "source": str(source),
        "group_id": None if group_id is None else int(group_id),
        "parity": parity,
        "base_interval_start_seg_index": (
            None if base_interval_start_seg_index is None else int(base_interval_start_seg_index)
        ),
        "base_interval_end_seg_index": (
            None if base_interval_end_seg_index is None else int(base_interval_end_seg_index)
        ),
        "segment_indices": {int(item) for item in indices if int(item) in segment_records},
        "assigned_segment_indices": set(),
    }


def _finalize_non_center_range_item(
    item: dict[str, Any],
    *,
    segment_records: Mapping[int, SegmentRecord],
) -> dict[str, Any] | None:
    indices = sorted({int(idx) for idx in item.get("segment_indices", set()) if int(idx) in segment_records})
    if not indices:
        return None
    return {
        "range_id": int(item["range_id"]),
        "source": str(item.get("source") or "inter_center_interval"),
        "group_id": None if item.get("group_id") is None else int(item["group_id"]),
        "parity": item.get("parity"),
        "start_seg_index": int(indices[0]),
        "end_seg_index": int(indices[-1]),
        "segment_indices": [int(idx) for idx in indices],
        "segment_count": len(indices),
        "direction": _direction_from_segment_indices(indices, segment_records),
        "base_interval_start_seg_index": (
            None if item.get("base_interval_start_seg_index") is None else int(item["base_interval_start_seg_index"])
        ),
        "base_interval_end_seg_index": (
            None if item.get("base_interval_end_seg_index") is None else int(item["base_interval_end_seg_index"])
        ),
        "assigned_segment_indices": sorted(
            {int(idx) for idx in item.get("assigned_segment_indices", set()) if int(idx) in segment_records}
        ),
    }


def _build_initial_non_center_trend_ranges(
    segment_records: list[SegmentRecord],
) -> tuple[Any, list[dict[str, Any]]]:
    inter_center_process = build_inter_center_trend_process(
        [_segment_to_inter_center_input(item) for item in segment_records]
    )
    segment_by_idx = {int(item.idx): item for item in segment_records}
    initial_ranges: list[dict[str, Any]] = []
    for interval in sorted(
        inter_center_process.parity_extreme_intervals,
        key=lambda item: (int(item.interval_start_seg_index), int(item.interval_end_seg_index)),
    ):
        indices = [
            idx
            for idx in range(int(interval.interval_start_seg_index), int(interval.interval_end_seg_index) + 1)
            if idx in segment_by_idx
        ]
        if not indices:
            continue
        initial_ranges.append(
            _make_non_center_range_item(
                range_id=len(initial_ranges),
                indices=indices,
                segment_records=segment_by_idx,
                source="inter_center_interval",
                base_interval_start_seg_index=int(interval.interval_start_seg_index),
                base_interval_end_seg_index=int(interval.interval_end_seg_index),
                group_id=int(interval.group_id),
                parity=str(interval.parity),
            )
        )
    return inter_center_process, initial_ranges


def _build_center_candidate_windows(
    segment_records: list[SegmentRecord],
    non_center_ranges: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not segment_records:
        return []
    segment_by_idx = {int(item.idx): item for item in segment_records}
    first_segment_idx = min(segment_by_idx)
    last_segment_idx = max(segment_by_idx)
    if not non_center_ranges:
        return [
            {
                "window_id": 0,
                "start_seg_index": int(first_segment_idx),
                "end_seg_index": int(last_segment_idx),
                "segment_indices": [idx for idx in range(int(first_segment_idx), int(last_segment_idx) + 1) if idx in segment_by_idx],
                "left_non_center_range_id": None,
                "right_non_center_range_id": None,
            }
        ]

    ordered_ranges = sorted(
        [
            {
                "range_id": int(item["range_id"]),
                "start_seg_index": int(item["base_interval_start_seg_index"]),
                "end_seg_index": int(item["base_interval_end_seg_index"]),
            }
            for item in non_center_ranges
            if item.get("base_interval_start_seg_index") is not None and item.get("base_interval_end_seg_index") is not None
        ],
        key=lambda item: (int(item["start_seg_index"]), int(item["end_seg_index"]), int(item["range_id"])),
    )
    if not ordered_ranges:
        return [
            {
                "window_id": 0,
                "start_seg_index": int(first_segment_idx),
                "end_seg_index": int(last_segment_idx),
                "segment_indices": [idx for idx in range(int(first_segment_idx), int(last_segment_idx) + 1) if idx in segment_by_idx],
                "left_non_center_range_id": None,
                "right_non_center_range_id": None,
            }
        ]

    windows: list[dict[str, Any]] = []
    cursor = int(first_segment_idx)
    previous_range_id: int | None = None
    for item in ordered_ranges:
        range_start = int(item["start_seg_index"])
        range_end = int(item["end_seg_index"])
        if cursor < range_start:
            indices = [idx for idx in range(cursor, range_start) if idx in segment_by_idx]
            if indices:
                windows.append(
                    {
                        "window_id": len(windows),
                        "start_seg_index": int(indices[0]),
                        "end_seg_index": int(indices[-1]),
                        "segment_indices": [int(idx) for idx in indices],
                        "left_non_center_range_id": previous_range_id,
                        "right_non_center_range_id": int(item["range_id"]),
                    }
                )
        cursor = max(cursor, range_end + 1)
        previous_range_id = int(item["range_id"])

    if cursor <= int(last_segment_idx):
        indices = [idx for idx in range(cursor, int(last_segment_idx) + 1) if idx in segment_by_idx]
        if indices:
            windows.append(
                {
                    "window_id": len(windows),
                    "start_seg_index": int(indices[0]),
                    "end_seg_index": int(indices[-1]),
                    "segment_indices": [int(idx) for idx in indices],
                    "left_non_center_range_id": previous_range_id,
                    "right_non_center_range_id": None,
                }
            )
    return windows


def _attach_indices_to_non_center_range(
    non_center_ranges: list[dict[str, Any]],
    *,
    range_id: int | None,
    indices: list[int],
) -> bool:
    if range_id is None or not indices:
        return False
    target = next((item for item in non_center_ranges if int(item["range_id"]) == int(range_id)), None)
    if target is None:
        return False
    target["segment_indices"].update(int(item) for item in indices)
    target["assigned_segment_indices"].update(int(item) for item in indices)
    return True


def _append_orphan_non_center_range(
    non_center_ranges: list[dict[str, Any]],
    *,
    indices: list[int],
    segment_records: Mapping[int, SegmentRecord],
) -> int | None:
    if not indices:
        return None
    new_range_id = max((int(item["range_id"]) for item in non_center_ranges), default=-1) + 1
    new_item = _make_non_center_range_item(
        range_id=new_range_id,
        indices=indices,
        segment_records=segment_records,
        source="orphan_non_center_assignment",
    )
    new_item["assigned_segment_indices"].update(int(item) for item in indices)
    non_center_ranges.append(new_item)
    return int(new_range_id)


def _assign_indices_to_neighbor_ranges(
    indices: list[int],
    *,
    preferred: str,
    left_range_id: int | None,
    right_range_id: int | None,
    non_center_ranges: list[dict[str, Any]],
    segment_records: Mapping[int, SegmentRecord],
) -> dict[str, Any]:
    ordered = [int(item) for item in indices]
    if not ordered:
        return {
            "left_range_id": left_range_id,
            "right_range_id": right_range_id,
            "left_indices": [],
            "right_indices": [],
            "orphan_range_id": None,
            "orphan_indices": [],
        }

    left_indices: list[int] = []
    right_indices: list[int] = []
    orphan_range_id: int | None = None
    orphan_indices: list[int] = []

    if preferred == "split" and left_range_id is not None and right_range_id is not None:
        midpoint = max(1, len(ordered) // 2)
        left_indices = ordered[:midpoint]
        right_indices = ordered[midpoint:]
        _attach_indices_to_non_center_range(non_center_ranges, range_id=left_range_id, indices=left_indices)
        _attach_indices_to_non_center_range(non_center_ranges, range_id=right_range_id, indices=right_indices)
    else:
        primary_range_id = left_range_id if preferred == "left" else right_range_id
        secondary_range_id = right_range_id if preferred == "left" else left_range_id
        if not _attach_indices_to_non_center_range(non_center_ranges, range_id=primary_range_id, indices=ordered):
            if not _attach_indices_to_non_center_range(non_center_ranges, range_id=secondary_range_id, indices=ordered):
                orphan_range_id = _append_orphan_non_center_range(
                    non_center_ranges,
                    indices=ordered,
                    segment_records=segment_records,
                )
                orphan_indices = list(ordered)
            elif preferred == "left":
                right_indices = ordered
            else:
                left_indices = ordered
        elif preferred == "left":
            left_indices = ordered
        else:
            right_indices = ordered

    return {
        "left_range_id": left_range_id,
        "right_range_id": right_range_id,
        "left_indices": [int(item) for item in left_indices],
        "right_indices": [int(item) for item in right_indices],
        "orphan_range_id": orphan_range_id,
        "orphan_indices": [int(item) for item in orphan_indices],
    }


def _build_inter_center_first_center_partition(
    segment_records: list[SegmentRecord],
) -> tuple[list[Any], dict[str, Any]]:
    if not segment_records:
        return [], {
            "initial_non_center_trend_ranges": [],
            "non_center_trend_ranges": [],
            "center_candidate_windows": [],
            "center_regions": [],
            "center_breakdowns": [],
            "inter_center_trend": {
                "raw_parity_group_count": 0,
                "expanded_parity_group_count": 0,
                "parity_group_count": 0,
                "parity_interval_count": 0,
                "raw_parity_groups": [],
                "parity_groups": [],
                "parity_extreme_intervals": [],
            },
        }

    segment_by_idx = {int(item.idx): item for item in segment_records}
    inter_center_process, non_center_range_items = _build_initial_non_center_trend_ranges(segment_records)
    initial_non_center_ranges = [
        item
        for item in (
            _finalize_non_center_range_item(raw_item, segment_records=segment_by_idx)
            for raw_item in non_center_range_items
        )
        if item is not None
    ]
    center_candidate_windows = _build_center_candidate_windows(segment_records, non_center_range_items)

    all_centers: list[Any] = []
    center_regions: list[dict[str, Any]] = []
    center_breakdowns: list[dict[str, Any]] = []
    next_center_id = 0

    for window in center_candidate_windows:
        window_indices = [int(idx) for idx in window["segment_indices"] if int(idx) in segment_by_idx]
        if not window_indices:
            window["analysis_status"] = "empty_window"
            window["center_ids"] = []
            continue

        left_range_id = window.get("left_non_center_range_id")
        right_range_id = window.get("right_non_center_range_id")
        window_segments = [segment_by_idx[int(idx)] for idx in window_indices]

        if len(window_segments) < 3:
            assignment = _assign_indices_to_neighbor_ranges(
                window_indices,
                preferred="split",
                left_range_id=left_range_id,
                right_range_id=right_range_id,
                non_center_ranges=non_center_range_items,
                segment_records=segment_by_idx,
            )
            window["analysis_status"] = "too_short_assigned_to_neighbors"
            window["center_ids"] = []
            window["assignment"] = assignment
            continue

        window_centers = build_zs_list(window_segments)
        if not window_centers:
            assignment = _assign_indices_to_neighbor_ranges(
                window_indices,
                preferred="split",
                left_range_id=left_range_id,
                right_range_id=right_range_id,
                non_center_ranges=non_center_range_items,
                segment_records=segment_by_idx,
            )
            window["analysis_status"] = "no_center_assigned_to_neighbors"
            window["center_ids"] = []
            window["assignment"] = assignment
            continue

        for center in window_centers:
            center.zs_id = next_center_id
            next_center_id += 1
        window_centers = sorted(
            window_centers,
            key=lambda item: (int(item.start_seg_index), int(item.end_seg_index), int(item.zs_id)),
        )
        all_centers.extend(window_centers)

        leading_indices = [idx for idx in window_indices if idx < int(window_centers[0].start_seg_index)]
        trailing_indices = [idx for idx in window_indices if idx > int(window_centers[-1].end_seg_index)]
        leading_assignment = _assign_indices_to_neighbor_ranges(
            leading_indices,
            preferred="left",
            left_range_id=left_range_id,
            right_range_id=right_range_id,
            non_center_ranges=non_center_range_items,
            segment_records=segment_by_idx,
        )
        trailing_assignment = _assign_indices_to_neighbor_ranges(
            trailing_indices,
            preferred="right",
            left_range_id=left_range_id,
            right_range_id=right_range_id,
            non_center_ranges=non_center_range_items,
            segment_records=segment_by_idx,
        )

        assigned_indices = {
            *leading_assignment["left_indices"],
            *leading_assignment["right_indices"],
            *leading_assignment["orphan_indices"],
            *trailing_assignment["left_indices"],
            *trailing_assignment["right_indices"],
            *trailing_assignment["orphan_indices"],
        }
        internal_connector_indices: list[int] = []
        for left_center, right_center in zip(window_centers, window_centers[1:]):
            internal_connector_indices.extend(
                [
                    idx
                    for idx in window_indices
                    if int(left_center.end_seg_index) < int(idx) < int(right_center.start_seg_index)
                ]
            )

        region_internal_indices = [idx for idx in window_indices if int(idx) not in assigned_indices]
        region_level_l1 = any(
            int(item.segment_count) > STRICT_CENTER_L1_UPGRADE_SEGMENT_COUNT for item in window_centers
        ) or len(window_centers) >= 2
        if any(int(item.segment_count) > STRICT_CENTER_L1_UPGRADE_SEGMENT_COUNT for item in window_centers):
            level_decision_reason = "oscillation_segment_count_gt_9"
        elif len(window_centers) >= 2:
            level_decision_reason = "multiple_centers_in_window"
        else:
            level_decision_reason = "still_current_level"

        region_id = len(center_regions)
        center_regions.append(
            {
                "region_id": int(region_id),
                "window_id": int(window["window_id"]),
                "start_seg_index": int(window_indices[0]),
                "end_seg_index": int(window_indices[-1]),
                "window_segment_indices": [int(item) for item in window_indices],
                "internal_segment_indices": [int(item) for item in region_internal_indices],
                "internal_connector_indices": [int(item) for item in internal_connector_indices],
                "center_ids": [int(item.zs_id) for item in window_centers],
                "center_count": len(window_centers),
                "leading_assigned_segment_indices": [
                    int(item)
                    for item in [
                        *leading_assignment["left_indices"],
                        *leading_assignment["right_indices"],
                        *leading_assignment["orphan_indices"],
                    ]
                ],
                "trailing_assigned_segment_indices": [
                    int(item)
                    for item in [
                        *trailing_assignment["left_indices"],
                        *trailing_assignment["right_indices"],
                        *trailing_assignment["orphan_indices"],
                    ]
                ],
                "left_non_center_range_id": left_range_id,
                "right_non_center_range_id": right_range_id,
                "level_decision": "L1" if region_level_l1 else "CURRENT",
                "level_decision_reason": level_decision_reason,
            }
        )

        for center in window_centers:
            internal_segment_indices = [
                idx
                for idx in range(int(center.start_seg_index), int(center.end_seg_index) + 1)
                if idx in segment_by_idx
            ]
            center_segment_indices: list[int] = []
            expansion_segment_indices: list[int] = []
            for idx in internal_segment_indices:
                segment = segment_by_idx[int(idx)]
                is_expansion = bool(float(segment.high) > float(center.zg) or float(segment.low) < float(center.zd))
                if is_expansion:
                    expansion_segment_indices.append(int(idx))
                else:
                    center_segment_indices.append(int(idx))
            center_breakdowns.append(
                {
                    "zs_id": int(center.zs_id),
                    "region_id": int(region_id),
                    "start_seg_index": int(center.start_seg_index),
                    "end_seg_index": int(center.end_seg_index),
                    "core_start_seg_index": int(center.core_start_seg_index),
                    "core_end_seg_index": int(center.core_end_seg_index),
                    "zg": float(center.zg),
                    "zd": float(center.zd),
                    "gg": float(center.gg),
                    "dd": float(center.dd),
                    "segment_count": int(center.segment_count),
                    "internal_segment_indices": [int(item) for item in internal_segment_indices],
                    "center_segment_indices": [int(item) for item in center_segment_indices],
                    "expansion_segment_indices": [int(item) for item in expansion_segment_indices],
                    "center_segment_count": len(center_segment_indices),
                    "expansion_segment_count": len(expansion_segment_indices),
                    "left_non_center_range_id": left_range_id,
                    "right_non_center_range_id": right_range_id,
                    "level_decision": (
                        "L1"
                        if int(center.segment_count) > STRICT_CENTER_L1_UPGRADE_SEGMENT_COUNT
                        else ("L1" if len(window_centers) >= 2 else "CURRENT")
                    ),
                    "level_decision_reason": (
                        "oscillation_segment_count_gt_9"
                        if int(center.segment_count) > STRICT_CENTER_L1_UPGRADE_SEGMENT_COUNT
                        else ("multiple_centers_in_window" if len(window_centers) >= 2 else "still_current_level")
                    ),
                }
            )

        window["analysis_status"] = "confirmed_center_region"
        window["center_ids"] = [int(item.zs_id) for item in window_centers]
        window["leading_assignment"] = leading_assignment
        window["trailing_assignment"] = trailing_assignment

    finalized_non_center_ranges = [
        item
        for item in (
            _finalize_non_center_range_item(raw_item, segment_records=segment_by_idx)
            for raw_item in non_center_range_items
        )
        if item is not None
    ]
    finalized_non_center_ranges.sort(
        key=lambda item: (int(item["start_seg_index"]), int(item["end_seg_index"]), int(item["range_id"]))
    )

    return all_centers, {
        "initial_non_center_trend_ranges": initial_non_center_ranges,
        "non_center_trend_ranges": finalized_non_center_ranges,
        "center_candidate_windows": center_candidate_windows,
        "center_regions": center_regions,
        "center_breakdowns": center_breakdowns,
        "inter_center_trend": inter_center_process.to_dict(),
    }


def _annotate_strict_segment_structure(
    segment_records: list[SegmentRecord],
) -> tuple[list[SegmentRecord], dict[str, Any]]:
    if not segment_records:
        empty_meta = {
            "rule": "inter_center_first_then_center_partition_v1",
            "structure_rule": "strict_center_expansion_connector_v2",
            "confirmed_zs_count": 0,
            "initial_non_center_trend_range_count": 0,
            "trend_scoped_confirmed_zs_count": 0,
            "trend_termination_count": 0,
            "split_anchor_count": 0,
            "center_candidate_window_count": 0,
            "center_region_count": 0,
            "non_center_trend_range_count": 0,
            "l1_candidate_center_count": 0,
            "structure_counts": {
                STRUCTURE_CENTER: 0,
                STRUCTURE_EXPANSION: 0,
                STRUCTURE_CONNECTOR: 0,
            },
            "initial_non_center_trend_ranges": [],
            "base_confirmed_zs": [],
            "center_candidate_windows": [],
            "center_regions": [],
            "center_breakdowns": [],
            "non_center_trend_ranges": [],
            "trend_terminations": [],
            "trend_scoped_confirmed_zs": [],
            "split_anchors": [],
            "inter_center_trend": {
                "raw_parity_group_count": 0,
                "expanded_parity_group_count": 0,
                "parity_group_count": 0,
                "parity_interval_count": 0,
                "raw_parity_groups": [],
                "parity_groups": [],
                "parity_extreme_intervals": [],
            },
        }
        return [], empty_meta

    strict_pipeline = build_trend_split_pipeline(segment_records)
    strict_centers, workflow_meta = _build_inter_center_first_center_partition(segment_records)
    strict_centers = sorted(
        strict_centers,
        key=lambda item: (int(item.start_seg_index), int(item.end_seg_index), int(item.zs_id)),
    )

    annotated: list[SegmentRecord] = []
    for segment in segment_records:
        owner = None
        for zs in reversed(strict_centers):
            if int(zs.start_seg_index) <= int(segment.idx) <= int(zs.end_seg_index):
                owner = zs
                break
        if owner is None:
            annotated.append(
                replace(
                    segment,
                    strict_structure_type=STRUCTURE_CONNECTOR,
                    strict_structure_owner_zs_idx=None,
                )
            )
            continue

        is_expansion = bool(float(segment.high) > float(owner.zg) or float(segment.low) < float(owner.zd))
        annotated.append(
            replace(
                segment,
                strict_structure_type=STRUCTURE_EXPANSION if is_expansion else STRUCTURE_CENTER,
                strict_structure_owner_zs_idx=int(owner.zs_id),
            )
        )

    strict_meta = {
        "rule": "inter_center_first_then_center_partition_v1",
        "structure_rule": "strict_center_expansion_connector_v2",
        "workflow_steps": [
            "inter_center_trend_processor_locates_non_center_ranges",
            "center_module_analyzes_complement_windows",
            "final_classifier_consumes_non_center_and_center_regions",
        ],
        "confirmed_zs_count": len(strict_centers),
        "initial_non_center_trend_range_count": len(workflow_meta["initial_non_center_trend_ranges"]),
        "trend_scoped_confirmed_zs_count": len(strict_pipeline.trend_scoped_confirmed_zs),
        "trend_termination_count": len(strict_pipeline.trend_terminations),
        "split_anchor_count": len(strict_pipeline.split_anchors),
        "center_candidate_window_count": len(workflow_meta["center_candidate_windows"]),
        "center_region_count": len(workflow_meta["center_regions"]),
        "non_center_trend_range_count": len(workflow_meta["non_center_trend_ranges"]),
        "l1_candidate_center_count": sum(
            1
            for item in workflow_meta["center_regions"]
            if str(item["level_decision"]).upper() == "L1"
        ),
        "structure_counts": {
            STRUCTURE_CENTER: sum(1 for item in annotated if item.strict_structure_type == STRUCTURE_CENTER),
            STRUCTURE_EXPANSION: sum(1 for item in annotated if item.strict_structure_type == STRUCTURE_EXPANSION),
            STRUCTURE_CONNECTOR: sum(1 for item in annotated if item.strict_structure_type == STRUCTURE_CONNECTOR),
        },
        "initial_non_center_trend_ranges": workflow_meta["initial_non_center_trend_ranges"],
        "base_confirmed_zs": [item.to_dict() for item in strict_centers],
        "center_candidate_windows": workflow_meta["center_candidate_windows"],
        "center_regions": workflow_meta["center_regions"],
        "center_breakdowns": workflow_meta["center_breakdowns"],
        "non_center_trend_ranges": workflow_meta["non_center_trend_ranges"],
        "trend_terminations": [item.to_dict() for item in strict_pipeline.trend_terminations],
        "trend_scoped_confirmed_zs": [item.to_dict() for item in strict_pipeline.trend_scoped_confirmed_zs],
        "split_anchors": [item.to_dict() for item in strict_pipeline.split_anchors],
        "inter_center_trend": workflow_meta["inter_center_trend"],
    }
    return annotated, strict_meta
