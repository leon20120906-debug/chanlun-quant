from __future__ import annotations

from typing import Any, Mapping

from ...io.models import SegmentRecord, ZSRecord
from .types import LegacyRuleDeps, LegacyRunner, MovementItems


def _split_contiguous_indices(indices: list[int]) -> list[list[int]]:
    ordered = sorted({int(item) for item in indices})
    if not ordered:
        return []
    blocks: list[list[int]] = [[ordered[0]]]
    for idx in ordered[1:]:
        if int(idx) == int(blocks[-1][-1]) + 1:
            blocks[-1].append(int(idx))
        else:
            blocks.append([int(idx)])
    return blocks


def _build_movement_segment_from_indices(
    *,
    segment_idx: int,
    source_segments: list[SegmentRecord],
    segment_indices: list[int],
    movement_type: str,
    movement_direction: str,
    movement_zs_count: int,
    anchor_zs_idx: int | None,
    is_sure: bool,
    end_reason: str,
    deps: LegacyRuleDeps,
) -> SegmentRecord:
    window = deps.pick_segments_by_indices(source_segments, segment_indices)
    if not window:
        raise ValueError("unable to build strict-workflow movement without source segments")
    first = window[0]
    last = window[-1]
    return SegmentRecord(
        idx=int(segment_idx),
        begin_idx=int(first.begin_idx),
        end_idx=int(last.end_idx),
        t1=str(first.t1),
        t2=str(last.t2),
        p1=float(first.p1),
        p2=float(last.p2),
        high=float(max(item.high for item in window)),
        low=float(min(item.low for item in window)),
        dir="UP" if float(last.p2) >= float(first.p1) else "DOWN",
        is_sure=bool(is_sure),
        source_begin_idx=int(window[0].idx),
        source_end_idx=int(window[-1].idx),
        anchor_zs_idx=None if anchor_zs_idx is None else int(anchor_zs_idx),
        movement_type=movement_type,
        movement_direction=movement_direction,
        movement_zs_count=int(movement_zs_count),
        end_reason=end_reason,
        end_bsp_type=None,
    )


def build_movement_items_from_structure_sequence(
    source_segments: list[SegmentRecord],
    source_zs: list[ZSRecord],
    *,
    deps: LegacyRuleDeps,
) -> MovementItems:
    if not source_segments or not source_zs:
        return []

    grouped_zs = deps.group_zs_for_structure_movements(source_zs)
    if not grouped_zs:
        return []

    last_segment_idx = int(source_segments[-1].idx)
    items: MovementItems = []
    previous_end_segment_idx: int | None = None

    for pos, (group_kind, zs_group) in enumerate(grouped_zs):
        if pos == 0:
            start_segment_idx = max(0, int(zs_group[0].start_segment_idx) - 1)
        else:
            start_segment_idx = (
                int(previous_end_segment_idx) + 1
                if previous_end_segment_idx is not None
                else int(zs_group[0].start_segment_idx)
            )

        if group_kind == "initial_overlap_first":
            end_segment_idx = int(zs_group[-1].end_segment_idx) + (1 if len(zs_group) == 1 else 2)
        elif group_kind in {"initial_overlap_rest", "higher_overlap"}:
            end_segment_idx = int(zs_group[-1].end_segment_idx) + 2
        elif group_kind == "lower_first":
            end_segment_idx = int(zs_group[0].end_segment_idx) - 2
        elif group_kind == "lower_middle":
            next_start_segment_idx = (
                int(grouped_zs[pos + 1][1][0].start_segment_idx)
                if pos + 1 < len(grouped_zs)
                else last_segment_idx + 1
            )
            end_segment_idx = next_start_segment_idx - 1
        elif group_kind == "lower_last":
            end_segment_idx = last_segment_idx
        else:
            end_segment_idx = int(zs_group[-1].end_segment_idx)

        if pos < len(grouped_zs) - 1:
            end_segment_idx = deps.find_extremum_boundary_segment_idx(
                source_segments,
                proposed_boundary_segment_idx=int(end_segment_idx),
            )

        end_segment_idx = max(int(end_segment_idx), int(start_segment_idx))
        source_window = deps.pick_segments_in_window(
            source_segments,
            start_segment_idx=int(start_segment_idx),
            end_segment_idx=int(end_segment_idx),
        )
        if not source_window:
            previous_end_segment_idx = end_segment_idx
            continue

        is_sure = bool(all(segment.is_sure for segment in source_window) and all(zs.is_sure for zs in zs_group))
        movement_zs = list(zs_group)
        movement_segment = deps.build_movement_segment(
            segment_idx=len(items),
            source_segments=source_window,
            movement_zs=movement_zs,
            classification_zs=movement_zs,
            is_sure=is_sure,
            end_reason=(
                deps.end_reason_structure_ongoing
                if pos == len(grouped_zs) - 1
                else deps.end_reason_structure_switch
            ),
            end_bsp_type=None,
        )

        if group_kind.startswith("lower_"):
            movement_direction = (
                "UP" if float(source_window[-1].p2) >= float(source_window[0].p1) else "DOWN"
            )
            movement_type = (
                deps.movement_trend_up
                if movement_direction == "UP"
                else deps.movement_trend_down
            )
            movement_segment.movement_type = movement_type
            movement_segment.movement_direction = movement_direction

        next_zs = grouped_zs[pos + 1][1][0] if pos + 1 < len(grouped_zs) else None
        movement_trace = deps.movement_meta(
            movement_segment,
            movement_zs,
            previous_zs=(grouped_zs[pos - 1][1][-1] if pos > 0 else None),
            origin_zs=movement_zs[0],
            next_zs=next_zs,
            takeover_start_segment_idx=(int(end_segment_idx) + 1 if pos < len(grouped_zs) - 1 else None),
            origin_end={
                "reason": (
                    deps.end_reason_structure_switch
                    if pos < len(grouped_zs) - 1
                    else deps.end_reason_structure_ongoing
                ),
                "bsp": None,
                "upgrade_trigger_segment_idx": None,
            },
            trigger_zs=None,
            movement_zs_items=movement_zs,
            classification_zs_items=movement_zs,
        )
        movement_segment.movement_zs_count = len(movement_zs)
        items.append(
            {
                "segment": movement_segment,
                "trace": movement_trace,
                "is_preview": not bool(is_sure),
            }
        )
        previous_end_segment_idx = end_segment_idx

    return items


def build_movement_items_from_strict_workflow(
    source_segments: list[SegmentRecord],
    strict_center_module: Mapping[str, Any],
    *,
    deps: LegacyRuleDeps,
) -> MovementItems:
    if not source_segments:
        return []

    center_regions = list(strict_center_module.get("center_regions") or [])
    non_center_ranges = list(strict_center_module.get("non_center_trend_ranges") or [])
    center_breakdowns = list(strict_center_module.get("center_breakdowns") or [])
    if not center_regions and not non_center_ranges:
        return []

    breakdowns_by_region: dict[int, list[dict[str, Any]]] = {}
    for item in center_breakdowns:
        region_id = item.get("region_id")
        if region_id is None:
            continue
        breakdowns_by_region.setdefault(int(region_id), []).append(dict(item))

    structural_items: list[dict[str, Any]] = []
    for raw_range in non_center_ranges:
        direction = str(raw_range.get("direction") or "").strip().lower()
        movement_type = deps.movement_trend_up if direction == "up" else deps.movement_trend_down
        movement_direction = "UP" if direction == "up" else "DOWN"
        for block in _split_contiguous_indices(list(raw_range.get("segment_indices") or [])):
            structural_items.append(
                {
                    "kind": "non_center_range",
                    "start_seg_index": int(block[0]),
                    "end_seg_index": int(block[-1]),
                    "segment_indices": [int(item) for item in block],
                    "movement_type": movement_type,
                    "movement_direction": movement_direction,
                    "payload": dict(raw_range),
                }
            )

    for raw_region in center_regions:
        indices = [int(item) for item in list(raw_region.get("internal_segment_indices") or [])]
        if not indices:
            continue
        structural_items.append(
            {
                "kind": "center_region",
                "start_seg_index": int(indices[0]),
                "end_seg_index": int(indices[-1]),
                "segment_indices": [int(item) for item in indices],
                "movement_type": deps.movement_consolidation,
                "movement_direction": deps.movement_none,
                "payload": dict(raw_region),
            }
        )

    if not structural_items:
        return []

    structural_items.sort(
        key=lambda item: (
            int(item["start_seg_index"]),
            int(item["end_seg_index"]),
            0 if item["kind"] == "center_region" else 1,
        )
    )

    merged_structural_items: list[dict[str, Any]] = []
    for item in structural_items:
        if (
            merged_structural_items
            and item["kind"] == "non_center_range"
            and merged_structural_items[-1]["kind"] == "non_center_range"
            and str(item["movement_direction"]) == str(merged_structural_items[-1]["movement_direction"])
            and int(merged_structural_items[-1]["end_seg_index"]) + 1 >= int(item["start_seg_index"])
        ):
            merged_structural_items[-1]["segment_indices"] = sorted(
                {
                    *merged_structural_items[-1]["segment_indices"],
                    *item["segment_indices"],
                }
            )
            merged_structural_items[-1]["start_seg_index"] = int(merged_structural_items[-1]["segment_indices"][0])
            merged_structural_items[-1]["end_seg_index"] = int(merged_structural_items[-1]["segment_indices"][-1])
            merged_structural_items[-1].setdefault("merged_range_ids", []).append(
                int(item["payload"].get("range_id", -1))
            )
            continue
        copied = dict(item)
        if copied["kind"] == "non_center_range":
            copied["merged_range_ids"] = [int(copied["payload"].get("range_id", -1))]
        merged_structural_items.append(copied)

    items: MovementItems = []
    for pos, item in enumerate(merged_structural_items):
        segment_indices = [int(idx) for idx in item["segment_indices"]]
        source_window = deps.pick_segments_by_indices(source_segments, segment_indices)
        if not source_window:
            continue

        is_sure = bool(all(segment.is_sure for segment in source_window))
        end_reason = (
            deps.end_reason_structure_ongoing
            if pos == len(merged_structural_items) - 1
            else deps.end_reason_structure_switch
        )
        payload = item["payload"]
        if item["kind"] == "center_region":
            region_id = int(payload.get("region_id", -1))
            zs_windows = [
                {
                    "idx": int(zs_item["zs_id"]),
                    "start_segment_idx": int(zs_item["start_seg_index"]),
                    "end_segment_idx": int(zs_item["end_seg_index"]),
                    "zg": float(zs_item["zg"]),
                    "zd": float(zs_item["zd"]),
                }
                for zs_item in breakdowns_by_region.get(region_id, [])
            ]
            zs_indices = [int(item["idx"]) for item in zs_windows]
            segment = _build_movement_segment_from_indices(
                segment_idx=pos,
                source_segments=source_segments,
                segment_indices=segment_indices,
                movement_type=deps.movement_consolidation,
                movement_direction=deps.movement_none,
                movement_zs_count=len(zs_indices),
                anchor_zs_idx=(zs_indices[-1] if zs_indices else None),
                is_sure=is_sure,
                end_reason=end_reason,
                deps=deps,
            )
            trace = {
                "segment_idx": int(pos),
                "source_begin_idx": int(segment.source_begin_idx),
                "source_end_idx": int(segment.source_end_idx),
                "movement_type": segment.movement_type,
                "movement_direction": segment.movement_direction,
                "movement_zs_count": int(segment.movement_zs_count or 0),
                "zs_indices": list(zs_indices),
                "movement_zs_indices": list(zs_indices),
                "zs_windows": zs_windows,
                "previous_zs_idx": (zs_indices[0] if zs_indices else None),
                "origin_zs_idx": (zs_indices[0] if zs_indices else None),
                "next_zs_idx": (zs_indices[-1] if zs_indices else None),
                "takeover_start_segment_idx": (
                    int(merged_structural_items[pos + 1]["start_seg_index"])
                    if pos < len(merged_structural_items) - 1
                    else None
                ),
                "end_reason": end_reason,
                "end_bsp_type": None,
                "is_sure": bool(is_sure),
                "movement_classification_zs_indices": list(zs_indices),
                "origin_center_end_reason": payload.get("level_decision_reason"),
                "origin_center_end_bsp_type": None,
                "origin_center_end_bsp_segment_idx": None,
                "origin_center_end_bsp_bar_idx": None,
                "origin_center_upgrade_trigger_segment_idx": None,
                "workflow_item_type": "center_region",
                "workflow_region_id": region_id,
                "center_region_level_decision": payload.get("level_decision"),
                "center_region_level_decision_reason": payload.get("level_decision_reason"),
            }
        else:
            segment = _build_movement_segment_from_indices(
                segment_idx=pos,
                source_segments=source_segments,
                segment_indices=segment_indices,
                movement_type=str(item["movement_type"]),
                movement_direction=str(item["movement_direction"]),
                movement_zs_count=0,
                anchor_zs_idx=None,
                is_sure=is_sure,
                end_reason=end_reason,
                deps=deps,
            )
            trace = {
                "segment_idx": int(pos),
                "source_begin_idx": int(segment.source_begin_idx),
                "source_end_idx": int(segment.source_end_idx),
                "movement_type": segment.movement_type,
                "movement_direction": segment.movement_direction,
                "movement_zs_count": 0,
                "zs_indices": [],
                "movement_zs_indices": [],
                "zs_windows": [],
                "previous_zs_idx": None,
                "origin_zs_idx": None,
                "next_zs_idx": None,
                "takeover_start_segment_idx": (
                    int(merged_structural_items[pos + 1]["start_seg_index"])
                    if pos < len(merged_structural_items) - 1
                    else None
                ),
                "end_reason": end_reason,
                "end_bsp_type": None,
                "is_sure": bool(is_sure),
                "movement_classification_zs_indices": [],
                "origin_center_end_reason": None,
                "origin_center_end_bsp_type": None,
                "origin_center_end_bsp_segment_idx": None,
                "origin_center_end_bsp_bar_idx": None,
                "origin_center_upgrade_trigger_segment_idx": None,
                "workflow_item_type": "non_center_range",
                "workflow_range_ids": [
                    int(item_id) for item_id in item.get("merged_range_ids", []) if int(item_id) >= 0
                ],
                "workflow_range_source": payload.get("source"),
            }

        items.append(
            {
                "segment": segment,
                "trace": trace,
                "is_preview": not bool(is_sure),
            }
        )
    return items


def build_movement_items_from_centers(
    source_segments: list[SegmentRecord],
    source_zs: list[ZSRecord],
    *,
    strict_center_module: Mapping[str, Any] | None = None,
    deps: LegacyRuleDeps,
) -> tuple[MovementItems, str]:
    strict_center_module = dict(strict_center_module or {})
    if strict_center_module.get("rule") == deps.strict_rule_id:
        strict_items = build_movement_items_from_strict_workflow(
            source_segments,
            strict_center_module,
            deps=deps,
        )
        if strict_items:
            return strict_items, "strict_inter_center_workflow"
    if not source_segments or not source_zs:
        return [], "legacy_structure_sequence"
    return (
        build_movement_items_from_structure_sequence(
            source_segments,
            source_zs,
            deps=deps,
        ),
        "legacy_structure_sequence",
    )


def run_legacy_l0_to_l1_rules(
    *,
    source_segments: list[SegmentRecord],
    source_zs: list[ZSRecord],
    strict_center_module: Mapping[str, Any] | None = None,
    legacy_runner: LegacyRunner,
) -> tuple[MovementItems, str]:
    return legacy_runner(
        source_segments,
        source_zs,
        strict_center_module=strict_center_module,
    )

