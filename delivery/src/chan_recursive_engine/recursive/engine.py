# ============================================================
# SECTION: Imports & Constants — Movement types, stop/end reasons, rule identifiers, and configuration values
# ============================================================

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from ..levels import build_level_from_segments
from ..io.models import (
    LevelResult,
    RecursiveResult,
    SegmentRecord,
    ZSRecord,
    build_recursive_info,
    make_level_result,
)
from ..pipeline.l0_to_l1_rules.legacy import (
    build_movement_items_from_centers as _legacy_build_movement_items_from_centers,
)
from ..pipeline.l0_to_l1_rules.registry import run_l0_to_l1_rules
from ..pipeline.l0_to_l1_rules.types import LegacyRuleDeps
from .final_level1 import build_final_promoted_bundle_from_layers


MOVEMENT_CONSOLIDATION = "CONSOLIDATION"
MOVEMENT_TREND_UP = "TREND_UP"
MOVEMENT_TREND_DOWN = "TREND_DOWN"
MOVEMENT_COMPOSITE = "COMPOSITE"
MOVEMENT_UNKNOWN = "UNKNOWN"
MOVEMENT_NONE = "NONE"
STOP_REASON_HIGHER_LEVEL_PENDING = "higher_level_promotion_not_implemented"
END_REASON_ONGOING_WAIT_CENTER = "ongoing_wait_new_external_zs"
END_REASON_STRUCTURE_SWITCH = "structure_relation_change"
END_REASON_STRUCTURE_ONGOING = "ongoing_structure"
TREND_RELATION_RULE = "strict_gap_between_centers"
CENTER_ZONE_RULE = "fixed_initial_three_segment_overlap"
STRUCTURE_MOVEMENT_BOUNDARY_RULE = "center_expansion_connector_sequence"
STRUCTURE_PROMOTION_RULE = "movement_state_machine_l0_v8_structure_sequence"
STRICT_WORKFLOW_BOUNDARY_RULE = "inter_center_non_center_then_center_partition"
STRICT_WORKFLOW_PROMOTION_RULE = "movement_state_machine_l0_v9_inter_center_first"
CENTER_UPGRADE_OVERLAP_LIMIT = 9
OVERLAP_CLUSTER_INTERNAL_SPLIT_GAP = 3


# ============================================================
# SECTION: ZS Building — Overlap range calculation, layer ZS construction, and upgrade trigger detection
# ============================================================

def _segments_overlap_range(segments: list[SegmentRecord]) -> tuple[float, float] | None:
    zd = max(seg.low for seg in segments)
    zg = min(seg.high for seg in segments)
    if zd > zg:
        return None
    return zd, zg


# 保留现有上层输出用的递推后中枢构造方式；本次改动重点在 L0 -> L1 走势划分。
def _build_layer_zs(segments: list[SegmentRecord]) -> tuple[list[ZSRecord], list[ZSRecord]]:
    if len(segments) < 3:
        return [], []

    merged: list[ZSRecord] = []
    current: ZSRecord | None = None
    for start in range(len(segments) - 2):
        window = segments[start:start + 3]
        overlap = _segments_overlap_range(window)
        if overlap is None:
            if current is not None:
                merged.append(current)
                current = None
            continue
        zd, zg = overlap
        candidate = ZSRecord(
            idx=0,
            begin_idx=window[0].begin_idx,
            end_idx=window[-1].end_idx,
            t1=window[0].t1,
            t2=window[-1].t2,
            zg=zg,
            zd=zd,
            gg=max(seg.high for seg in window),
            dd=min(seg.low for seg in window),
            is_sure=all(seg.is_sure for seg in window),
            start_segment_idx=window[0].idx,
            end_segment_idx=window[-1].idx,
            segment_count=len(window),
        )
        if current is None:
            current = candidate
            continue
        same_flow = candidate.start_segment_idx <= current.end_segment_idx + 1
        overlap_again = not (candidate.zg < current.zd or candidate.zd > current.zg)
        if same_flow and overlap_again:
            next_zd = max(current.zd, candidate.zd)
            next_zg = min(current.zg, candidate.zg)
            if next_zd <= next_zg:
                current = replace(
                    current,
                    end_idx=candidate.end_idx,
                    t2=candidate.t2,
                    zg=next_zg,
                    zd=next_zd,
                    gg=max(current.gg, candidate.gg),
                    dd=min(current.dd, candidate.dd),
                    is_sure=current.is_sure and candidate.is_sure,
                    end_segment_idx=candidate.end_segment_idx,
                    segment_count=(candidate.end_segment_idx - current.start_segment_idx + 1),
                )
                continue
        merged.append(current)
        current = candidate

    if current is not None:
        merged.append(current)

    for idx, item in enumerate(merged):
        item.idx = idx

    confirmed = [item for item in merged if item.is_sure]
    preview = [item for item in merged if not item.is_sure]
    return confirmed, preview


def _zs_upgrade_trigger_segment_idx(zs: ZSRecord) -> int | None:
    if zs.is_one_bi_zs:
        return None
    if int(zs.segment_count) <= CENTER_UPGRADE_OVERLAP_LIMIT:
        return None
    return int(zs.start_segment_idx) + CENTER_UPGRADE_OVERLAP_LIMIT


# ============================================================
# SECTION: ZS Relation & Classification — Movement type and direction from ZS relation chains
# ============================================================

def _zs_relation(prev_zs: ZSRecord, next_zs: ZSRecord) -> str:
    if next_zs.zd > prev_zs.zg:
        return "HIGHER"
    if next_zs.zg < prev_zs.zd:
        return "LOWER"
    return "OVERLAP"


def _classify_movement(zs_items: list[ZSRecord]) -> tuple[str, str]:
    if not zs_items:
        return MOVEMENT_UNKNOWN, MOVEMENT_NONE
    if len(zs_items) == 1:
        return MOVEMENT_CONSOLIDATION, MOVEMENT_NONE
    relations = [_zs_relation(prev_zs, next_zs) for prev_zs, next_zs in zip(zs_items, zs_items[1:])]
    if relations and all(rel == "HIGHER" for rel in relations):
        return MOVEMENT_TREND_UP, "UP"
    if relations and all(rel == "LOWER" for rel in relations):
        return MOVEMENT_TREND_DOWN, "DOWN"
    if relations and all(rel == "OVERLAP" for rel in relations):
        return MOVEMENT_CONSOLIDATION, MOVEMENT_NONE
    return MOVEMENT_COMPOSITE, MOVEMENT_NONE


def _classify_movement_from_chain(zs_items: list[ZSRecord]) -> tuple[str, str]:
    if not zs_items:
        return MOVEMENT_UNKNOWN, MOVEMENT_NONE
    if len(zs_items) == 1:
        return MOVEMENT_CONSOLIDATION, MOVEMENT_NONE
    relations = [_zs_relation(prev_zs, next_zs) for prev_zs, next_zs in zip(zs_items, zs_items[1:])]
    if relations and all(rel == "HIGHER" for rel in relations):
        return MOVEMENT_TREND_UP, "UP"
    if relations and all(rel == "LOWER" for rel in relations):
        return MOVEMENT_TREND_DOWN, "DOWN"
    if relations and all(rel == "OVERLAP" for rel in relations):
        return MOVEMENT_CONSOLIDATION, MOVEMENT_NONE
    return MOVEMENT_CONSOLIDATION, MOVEMENT_NONE


# ============================================================
# SECTION: Lookup Utilities — Segment/ZS index lookups and window-based segment filtering
# ============================================================

def _segment_lookup(segments: list[SegmentRecord]) -> dict[int, SegmentRecord]:
    return {segment.idx: segment for segment in segments}


def _zs_lookup(zs_items: list[ZSRecord]) -> dict[int, ZSRecord]:
    return {int(zs.idx): zs for zs in zs_items}


def _pick_segments_in_window(
    segments: list[SegmentRecord],
    *,
    start_segment_idx: int,
    end_segment_idx: int,
) -> list[SegmentRecord]:
    return [segment for segment in segments if start_segment_idx <= segment.idx <= end_segment_idx]


def _pick_segments_by_indices(
    segments: list[SegmentRecord],
    indices: list[int],
) -> list[SegmentRecord]:
    if not indices:
        return []
    segment_by_idx = {int(segment.idx): segment for segment in segments}
    return [segment_by_idx[int(idx)] for idx in sorted({int(idx) for idx in indices}) if int(idx) in segment_by_idx]


# ============================================================
# SECTION: Boundary & Extremum Finding — Locating local price extrema for segment boundary refinement
# ============================================================

def _find_extremum_boundary_segment_idx(
    source_segments: list[SegmentRecord],
    *,
    proposed_boundary_segment_idx: int,
    lookback: int = 3,
) -> int:
    segment_by_idx = _segment_lookup(source_segments)
    ordered_indices = sorted(segment_by_idx)
    if len(ordered_indices) < 3:
        return int(proposed_boundary_segment_idx)

    min_idx = ordered_indices[0]
    max_idx = ordered_indices[-2]
    candidate_start = max(min_idx + 1, int(proposed_boundary_segment_idx) - int(lookback))
    candidate_end = min(max_idx, int(proposed_boundary_segment_idx) + int(lookback))

    best_idx: int | None = None
    best_score: tuple[int, float] | None = None

    for idx in range(candidate_start, candidate_end + 1):
        prev_seg = segment_by_idx.get(idx - 1)
        curr_seg = segment_by_idx.get(idx)
        next_seg = segment_by_idx.get(idx + 1)
        if prev_seg is None or curr_seg is None or next_seg is None:
            continue

        prev_price = float(prev_seg.p2)
        curr_price = float(curr_seg.p2)
        next_price = float(next_seg.p2)
        is_local_high = curr_price >= prev_price and curr_price >= next_price
        is_local_low = curr_price <= prev_price and curr_price <= next_price
        if not (is_local_high or is_local_low):
            continue

        strength = abs(curr_price - prev_price) + abs(curr_price - next_price)
        score = (abs(idx - int(proposed_boundary_segment_idx)), -strength)
        if best_score is None or score < best_score:
            best_score = score
            best_idx = idx

    return int(best_idx if best_idx is not None else proposed_boundary_segment_idx)


def _trace_zs_items(trace: Mapping[str, Any], zs_by_idx: Mapping[int, ZSRecord], key: str) -> list[ZSRecord]:
    items: list[ZSRecord] = []
    seen: set[int] = set()
    for raw_idx in trace.get(key, []) or []:
        zs = zs_by_idx.get(int(raw_idx))
        if zs is None or int(zs.idx) in seen:
            continue
        seen.add(int(zs.idx))
        items.append(zs)
    items.sort(key=lambda item: int(item.idx))
    return items


def _pick_boundary_extremum_segment_idx(
    source_segments: list[SegmentRecord],
    *,
    proposed_boundary_segment_idx: int,
    candidate_start_segment_idx: int,
    candidate_end_segment_idx: int,
    extremum_kind: str,
) -> int:
    segment_by_idx = _segment_lookup(source_segments)
    ordered_indices = sorted(segment_by_idx)
    if len(ordered_indices) < 2:
        return int(proposed_boundary_segment_idx)

    min_idx = ordered_indices[0]
    max_idx = ordered_indices[-1] - 1
    start_idx = max(int(candidate_start_segment_idx), int(min_idx))
    end_idx = min(int(candidate_end_segment_idx), int(max_idx))
    if start_idx > end_idx:
        return int(proposed_boundary_segment_idx)

    candidates: list[tuple[int, float]] = []
    for idx in range(start_idx, end_idx + 1):
        segment = segment_by_idx.get(idx)
        next_segment = segment_by_idx.get(idx + 1)
        if segment is None or next_segment is None:
            continue
        price = float(segment.p2)
        candidates.append((idx, price))

    if not candidates:
        return int(proposed_boundary_segment_idx)

    proposed_idx = int(proposed_boundary_segment_idx)
    if extremum_kind == "LOW":
        boundary_idx, _ = min(candidates, key=lambda item: (item[1], abs(item[0] - proposed_idx), item[0]))
        return int(boundary_idx)

    boundary_idx, _ = max(candidates, key=lambda item: (item[1], -abs(item[0] - proposed_idx), -item[0]))
    return int(boundary_idx)


# ============================================================
# SECTION: ZS Window Operations — Overlap checks and window-based ZS filtering
# ============================================================

def _segment_overlaps_center(segment: SegmentRecord, zs: ZSRecord) -> bool:
    return not (segment.high < zs.zd or segment.low > zs.zg)


def _zs_overlaps_segment_window(zs: ZSRecord, *, start_segment_idx: int, end_segment_idx: int) -> bool:
    return not (int(zs.end_segment_idx) < int(start_segment_idx) or int(zs.start_segment_idx) > int(end_segment_idx))


def _zs_for_segment_window(
    source_zs: list[ZSRecord],
    *,
    start_segment_idx: int,
    end_segment_idx: int,
) -> list[ZSRecord]:
    return [
        zs
        for zs in source_zs
        if _zs_overlaps_segment_window(zs, start_segment_idx=start_segment_idx, end_segment_idx=end_segment_idx)
    ]


# ============================================================
# SECTION: Movement Building — Segment construction, metadata generation, and trace merging
# ============================================================

def _build_movement_segment(
    *,
    segment_idx: int,
    source_segments: list[SegmentRecord],
    movement_zs: list[ZSRecord],
    classification_zs: list[ZSRecord] | None = None,
    is_sure: bool,
    end_reason: str,
    end_bsp_type: str | None,
) -> SegmentRecord:
    classification_basis = classification_zs if classification_zs is not None and len(classification_zs) >= 2 else movement_zs
    movement_type, movement_direction = _classify_movement_from_chain(classification_basis)
    first_segment = source_segments[0]
    last_segment = source_segments[-1]
    high = max(segment.high for segment in source_segments)
    low = min(segment.low for segment in source_segments)
    return SegmentRecord(
        idx=int(segment_idx),
        begin_idx=int(first_segment.begin_idx),
        end_idx=int(last_segment.end_idx),
        t1=str(first_segment.t1),
        t2=str(last_segment.t2),
        p1=float(first_segment.p1),
        p2=float(last_segment.p2),
        high=float(high),
        low=float(low),
        dir="UP" if float(last_segment.p2) >= float(first_segment.p1) else "DOWN",
        is_sure=bool(is_sure),
        source_begin_idx=int(first_segment.idx),
        source_end_idx=int(last_segment.idx),
        anchor_zs_idx=movement_zs[-1].idx if movement_zs else None,
        movement_type=movement_type,
        movement_direction=movement_direction,
        movement_zs_count=len(movement_zs),
        end_reason=end_reason,
        end_bsp_type=end_bsp_type,
    )


def _movement_meta(
    segment: SegmentRecord,
    zs_items: list[ZSRecord],
    *,
    movement_zs_items: list[ZSRecord] | None = None,
    classification_zs_items: list[ZSRecord] | None = None,
    previous_zs: ZSRecord | None,
    origin_zs: ZSRecord,
    next_zs: ZSRecord | None,
    takeover_start_segment_idx: int | None,
    origin_end: Mapping[str, Any] | None,
    trigger_zs: ZSRecord | None = None,
) -> dict[str, Any]:
    origin_end = dict(origin_end or {})
    third_bsp = origin_end.get("bsp")
    meta = {
        "segment_idx": segment.idx,
        "source_begin_idx": segment.source_begin_idx,
        "source_end_idx": segment.source_end_idx,
        "movement_type": segment.movement_type,
        "movement_direction": segment.movement_direction,
        "movement_zs_count": segment.movement_zs_count,
        "zs_indices": [int(zs.idx) for zs in zs_items],
        "movement_zs_indices": [int(zs.idx) for zs in (movement_zs_items or zs_items)],
        "zs_windows": [
            {
                "idx": int(zs.idx),
                "start_segment_idx": int(zs.start_segment_idx),
                "end_segment_idx": int(zs.end_segment_idx),
                "zg": float(zs.zg),
                "zd": float(zs.zd),
            }
            for zs in zs_items
        ],
        "previous_zs_idx": int(previous_zs.idx) if previous_zs is not None else None,
        "origin_zs_idx": int(origin_zs.idx),
        "next_zs_idx": int(next_zs.idx) if next_zs is not None else None,
        "takeover_start_segment_idx": int(takeover_start_segment_idx) if takeover_start_segment_idx is not None else None,
        "end_reason": segment.end_reason,
        "end_bsp_type": segment.end_bsp_type,
        "is_sure": bool(segment.is_sure),
        "movement_classification_zs_indices": [int(zs.idx) for zs in (classification_zs_items or movement_zs_items or zs_items)],
        "origin_center_end_reason": origin_end.get("reason"),
        "origin_center_end_bsp_type": third_bsp.type if third_bsp is not None else None,
        "origin_center_end_bsp_segment_idx": int(third_bsp.segment_idx) if third_bsp is not None else None,
        "origin_center_end_bsp_bar_idx": int(third_bsp.bar_idx) if third_bsp is not None else None,
        "origin_center_upgrade_trigger_segment_idx": origin_end.get("upgrade_trigger_segment_idx"),
    }
    if trigger_zs is not None:
        meta["upgrade_zs_idx"] = int(trigger_zs.idx)
        meta["upgrade_trigger_segment_idx"] = _zs_upgrade_trigger_segment_idx(trigger_zs)
        meta["upgrade_zs_segment_count"] = int(trigger_zs.segment_count)
    return meta


def _merge_trace(
    merged_segment: SegmentRecord,
    previous_trace: Mapping[str, Any],
    current_trace: Mapping[str, Any],
    zs_items: list[ZSRecord],
) -> dict[str, Any]:
    trace = {
        "segment_idx": merged_segment.idx,
        "source_begin_idx": merged_segment.source_begin_idx,
        "source_end_idx": merged_segment.source_end_idx,
        "movement_type": merged_segment.movement_type,
        "movement_direction": merged_segment.movement_direction,
        "movement_zs_count": merged_segment.movement_zs_count,
        "zs_indices": [int(zs.idx) for zs in zs_items],
        "movement_zs_indices": [
            *list(previous_trace.get("movement_zs_indices") or []),
            *list(current_trace.get("movement_zs_indices") or []),
        ],
        "zs_windows": [
            {
                "idx": int(zs.idx),
                "start_segment_idx": int(zs.start_segment_idx),
                "end_segment_idx": int(zs.end_segment_idx),
                "zg": float(zs.zg),
                "zd": float(zs.zd),
            }
            for zs in zs_items
        ],
        "previous_zs_idx": previous_trace.get("previous_zs_idx"),
        "origin_zs_idx": current_trace.get("origin_zs_idx"),
        "next_zs_idx": current_trace.get("next_zs_idx"),
        "takeover_start_segment_idx": previous_trace.get("takeover_start_segment_idx") or current_trace.get("takeover_start_segment_idx"),
        "end_reason": merged_segment.end_reason,
        "end_bsp_type": merged_segment.end_bsp_type,
        "is_sure": bool(merged_segment.is_sure),
        "movement_classification_zs_indices": [
            *list(previous_trace.get("movement_classification_zs_indices") or []),
            *list(current_trace.get("movement_classification_zs_indices") or []),
        ],
        "origin_center_end_reason": current_trace.get("origin_center_end_reason"),
        "origin_center_end_bsp_type": current_trace.get("origin_center_end_bsp_type"),
        "origin_center_end_bsp_segment_idx": current_trace.get("origin_center_end_bsp_segment_idx"),
        "origin_center_end_bsp_bar_idx": current_trace.get("origin_center_end_bsp_bar_idx"),
        "origin_center_upgrade_trigger_segment_idx": current_trace.get("origin_center_upgrade_trigger_segment_idx"),
    }
    for key in [
        "upgrade_zs_idx",
        "upgrade_trigger_segment_idx",
        "upgrade_zs_segment_count",
    ]:
        if current_trace.get(key) is not None:
            trace[key] = current_trace.get(key)
        elif previous_trace.get(key) is not None:
            trace[key] = previous_trace.get(key)
    return trace


# ============================================================
# SECTION: Structure Sequence Movement — Overlap cluster splitting, ZS grouping for structure-based movement construction
# ============================================================

def _split_overlap_cluster_for_structure_movements(cluster_zs: list[ZSRecord]) -> list[list[ZSRecord]]:
    if not cluster_zs:
        return []

    groups: list[list[ZSRecord]] = [[cluster_zs[0]]]
    for previous_zs, current_zs in zip(cluster_zs, cluster_zs[1:]):
        gap = int(current_zs.start_segment_idx) - int(previous_zs.end_segment_idx) - 1
        if gap >= OVERLAP_CLUSTER_INTERNAL_SPLIT_GAP:
            groups.append([current_zs])
            continue
        groups[-1].append(current_zs)
    return groups


def _group_zs_for_structure_movements(source_zs: list[ZSRecord]) -> list[tuple[str, list[ZSRecord]]]:
    if not source_zs:
        return []

    groups: list[tuple[str, list[ZSRecord]]] = []

    initial_overlap: list[ZSRecord] = [source_zs[0]]
    index = 0
    while index + 1 < len(source_zs) and _zs_relation(source_zs[index], source_zs[index + 1]) == "OVERLAP":
        initial_overlap.append(source_zs[index + 1])
        index += 1

    groups.append(("initial_overlap_first", [initial_overlap[0]]))
    if len(initial_overlap) > 1:
        groups.append(("initial_overlap_rest", initial_overlap[1:]))

    if index + 1 >= len(source_zs):
        return groups

    if _zs_relation(source_zs[index], source_zs[index + 1]) == "HIGHER":
        higher_overlap: list[ZSRecord] = [source_zs[index + 1]]
        index += 1
        while index + 1 < len(source_zs) and _zs_relation(source_zs[index], source_zs[index + 1]) != "LOWER":
            higher_overlap.append(source_zs[index + 1])
            index += 1
        groups.append(("higher_overlap", higher_overlap))

    remaining = source_zs[index + 1:]
    if remaining:
        for pos, zs in enumerate(remaining):
            if pos == 0:
                kind = "lower_first"
            elif pos == len(remaining) - 1:
                kind = "lower_last"
            else:
                kind = "lower_middle"
            groups.append((kind, [zs]))
    return groups


def _build_zs_overlap_clusters(source_zs: list[ZSRecord]) -> tuple[list[dict[str, Any]], dict[int, int]]:
    if not source_zs:
        return [], {}

    clusters: list[dict[str, Any]] = []
    cluster_by_zs: dict[int, int] = {}
    current_cluster: list[ZSRecord] = [source_zs[0]]

    for previous_zs, current_zs in zip(source_zs, source_zs[1:]):
        if _zs_relation(previous_zs, current_zs) == "OVERLAP":
            current_cluster.append(current_zs)
            continue

        cluster_idx = len(clusters)
        for zs in current_cluster:
            cluster_by_zs[int(zs.idx)] = cluster_idx
        clusters.append(
            {
                "idx": cluster_idx,
                "zs_indices": [int(zs.idx) for zs in current_cluster],
                "start_segment_idx": int(current_cluster[0].start_segment_idx),
                "end_segment_idx": int(current_cluster[-1].end_segment_idx),
                "zs_count": len(current_cluster),
            }
        )
        current_cluster = [current_zs]

    cluster_idx = len(clusters)
    for zs in current_cluster:
        cluster_by_zs[int(zs.idx)] = cluster_idx
    clusters.append(
        {
            "idx": cluster_idx,
            "zs_indices": [int(zs.idx) for zs in current_cluster],
            "start_segment_idx": int(current_cluster[0].start_segment_idx),
            "end_segment_idx": int(current_cluster[-1].end_segment_idx),
            "zs_count": len(current_cluster),
        }
    )
    return clusters, cluster_by_zs


def _build_overlap_cluster_subgroup_lookup(source_zs: list[ZSRecord]) -> dict[int, dict[str, int]]:
    clusters, _ = _build_zs_overlap_clusters(source_zs)
    zs_by_idx = _zs_lookup(source_zs)
    subgroup_by_zs: dict[int, dict[str, int]] = {}

    for cluster in clusters:
        cluster_zs = [zs_by_idx[int(zs_idx)] for zs_idx in cluster["zs_indices"] if int(zs_idx) in zs_by_idx]
        subgroups = _split_overlap_cluster_for_structure_movements(cluster_zs)
        for subgroup_index, zs_group in enumerate(subgroups):
            for zs in zs_group:
                subgroup_by_zs[int(zs.idx)] = {
                    "cluster_id": int(cluster["idx"]),
                    "subgroup_index": int(subgroup_index),
                    "subgroup_count": int(len(subgroups)),
                    "cluster_zs_count": int(len(cluster_zs)),
                }
    return subgroup_by_zs


def _build_movement_items_from_structure_sequence(
    source_segments: list[SegmentRecord],
    source_zs: list[ZSRecord],
) -> list[dict[str, Any]]:
    if not source_segments or not source_zs:
        return []

    grouped_zs = _group_zs_for_structure_movements(source_zs)
    if not grouped_zs:
        return []

    last_segment_idx = int(source_segments[-1].idx)
    items: list[dict[str, Any]] = []
    previous_end_segment_idx: int | None = None

    for pos, (group_kind, zs_group) in enumerate(grouped_zs):
        if pos == 0:
            start_segment_idx = max(0, int(zs_group[0].start_segment_idx) - 1)
        else:
            start_segment_idx = int(previous_end_segment_idx) + 1 if previous_end_segment_idx is not None else int(zs_group[0].start_segment_idx)

        if group_kind == "initial_overlap_first":
            end_segment_idx = int(zs_group[-1].end_segment_idx) + (1 if len(zs_group) == 1 else 2)
        elif group_kind in {"initial_overlap_rest", "higher_overlap"}:
            end_segment_idx = int(zs_group[-1].end_segment_idx) + 2
        elif group_kind == "lower_first":
            end_segment_idx = int(zs_group[0].end_segment_idx) - 2
        elif group_kind == "lower_middle":
            next_start_segment_idx = int(grouped_zs[pos + 1][1][0].start_segment_idx) if pos + 1 < len(grouped_zs) else last_segment_idx + 1
            end_segment_idx = next_start_segment_idx - 1
        elif group_kind == "lower_last":
            end_segment_idx = last_segment_idx
        else:
            end_segment_idx = int(zs_group[-1].end_segment_idx)

        if pos < len(grouped_zs) - 1:
            end_segment_idx = _find_extremum_boundary_segment_idx(
                source_segments,
                proposed_boundary_segment_idx=int(end_segment_idx),
            )

        end_segment_idx = max(int(end_segment_idx), int(start_segment_idx))
        source_window = _pick_segments_in_window(
            source_segments,
            start_segment_idx=int(start_segment_idx),
            end_segment_idx=int(end_segment_idx),
        )
        if not source_window:
            previous_end_segment_idx = end_segment_idx
            continue

        is_sure = bool(all(segment.is_sure for segment in source_window) and all(zs.is_sure for zs in zs_group))
        movement_zs = list(zs_group)
        movement_segment = _build_movement_segment(
            segment_idx=len(items),
            source_segments=source_window,
            movement_zs=movement_zs,
            classification_zs=movement_zs,
            is_sure=is_sure,
            end_reason=END_REASON_STRUCTURE_ONGOING if pos == len(grouped_zs) - 1 else END_REASON_STRUCTURE_SWITCH,
            end_bsp_type=None,
        )

        if group_kind.startswith("lower_"):
            movement_direction = "UP" if float(source_window[-1].p2) >= float(source_window[0].p1) else "DOWN"
            movement_type = MOVEMENT_TREND_UP if movement_direction == "UP" else MOVEMENT_TREND_DOWN
            movement_segment = replace(
                movement_segment,
                movement_type=movement_type,
                movement_direction=movement_direction,
            )

        next_zs = grouped_zs[pos + 1][1][0] if pos + 1 < len(grouped_zs) else None
        movement_trace = _movement_meta(
            movement_segment,
            movement_zs,
            previous_zs=(grouped_zs[pos - 1][1][-1] if pos > 0 else None),
            origin_zs=movement_zs[0],
            next_zs=next_zs,
            takeover_start_segment_idx=(int(end_segment_idx) + 1 if pos < len(grouped_zs) - 1 else None),
            origin_end={"reason": END_REASON_STRUCTURE_SWITCH if pos < len(grouped_zs) - 1 else END_REASON_STRUCTURE_ONGOING, "bsp": None, "upgrade_trigger_segment_idx": None},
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


# ============================================================
# SECTION: Strict Workflow Movement — Inter-center trend partitioning, structural item merging, center-region movement construction
# ============================================================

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
) -> SegmentRecord:
    window = _pick_segments_by_indices(source_segments, segment_indices)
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


def _build_movement_items_from_strict_workflow(
    source_segments: list[SegmentRecord],
    strict_center_module: Mapping[str, Any],
) -> list[dict[str, Any]]:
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
        movement_type = MOVEMENT_TREND_UP if direction == "up" else MOVEMENT_TREND_DOWN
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
                "movement_type": MOVEMENT_CONSOLIDATION,
                "movement_direction": MOVEMENT_NONE,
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

    items: list[dict[str, Any]] = []
    for pos, item in enumerate(merged_structural_items):
        segment_indices = [int(idx) for idx in item["segment_indices"]]
        source_window = _pick_segments_by_indices(source_segments, segment_indices)
        if not source_window:
            continue

        is_sure = bool(all(segment.is_sure for segment in source_window))
        end_reason = END_REASON_STRUCTURE_ONGOING if pos == len(merged_structural_items) - 1 else END_REASON_STRUCTURE_SWITCH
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
                movement_type=MOVEMENT_CONSOLIDATION,
                movement_direction=MOVEMENT_NONE,
                movement_zs_count=len(zs_indices),
                anchor_zs_idx=(zs_indices[-1] if zs_indices else None),
                is_sure=is_sure,
                end_reason=end_reason,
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
                "workflow_range_ids": [int(item_id) for item_id in item.get("merged_range_ids", []) if int(item_id) >= 0],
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


def _build_movement_items_from_centers(
    source_segments: list[SegmentRecord],
    source_zs: list[ZSRecord],
    *,
    strict_center_module: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    deps = LegacyRuleDeps(
        group_zs_for_structure_movements=_group_zs_for_structure_movements,
        find_extremum_boundary_segment_idx=_find_extremum_boundary_segment_idx,
        pick_segments_in_window=_pick_segments_in_window,
        pick_segments_by_indices=_pick_segments_by_indices,
        build_movement_segment=_build_movement_segment,
        movement_meta=_movement_meta,
        movement_consolidation=MOVEMENT_CONSOLIDATION,
        movement_trend_up=MOVEMENT_TREND_UP,
        movement_trend_down=MOVEMENT_TREND_DOWN,
        movement_none=MOVEMENT_NONE,
        end_reason_structure_switch=END_REASON_STRUCTURE_SWITCH,
        end_reason_structure_ongoing=END_REASON_STRUCTURE_ONGOING,
        strict_rule_id="inter_center_first_then_center_partition_v1",
    )
    return _legacy_build_movement_items_from_centers(
        source_segments,
        source_zs,
        strict_center_module=strict_center_module,
        deps=deps,
    )


# ============================================================
# SECTION: Movement Normalization Pipeline — Merging, re-windowing, overlap-subgroup splitting, boundary refinement
# ============================================================

def _is_trend_movement(segment: SegmentRecord) -> bool:
    return segment.movement_type in {MOVEMENT_TREND_UP, MOVEMENT_TREND_DOWN}


def _merge_two_movements(
    *,
    previous_item: dict[str, Any],
    current_item: dict[str, Any],
    source_segments: list[SegmentRecord],
    zs_by_idx: Mapping[int, ZSRecord],
) -> dict[str, Any]:
    previous_segment = previous_item["segment"]
    current_segment = current_item["segment"]
    previous_trace = previous_item["trace"]
    current_trace = current_item["trace"]

    source_begin_idx = int(previous_segment.source_begin_idx if previous_segment.source_begin_idx is not None else previous_segment.idx)
    source_end_idx = int(current_segment.source_end_idx if current_segment.source_end_idx is not None else current_segment.idx)
    source_window = _pick_segments_in_window(
        source_segments,
        start_segment_idx=source_begin_idx,
        end_segment_idx=source_end_idx,
    )
    if not source_window:
        raise ValueError("unable to merge movements without source segments")

    seen_zs: set[int] = set()
    zs_items: list[ZSRecord] = []
    for zs_idx in [*previous_trace.get("zs_indices", []), *current_trace.get("zs_indices", [])]:
        zs = zs_by_idx.get(int(zs_idx))
        if zs is None or int(zs.idx) in seen_zs:
            continue
        seen_zs.add(int(zs.idx))
        zs_items.append(zs)
    zs_items.sort(key=lambda item: int(item.idx))

    merged_segment = _build_movement_segment(
        segment_idx=0,
        source_segments=source_window,
        movement_zs=zs_items,
        classification_zs=zs_items,
        is_sure=bool(not previous_item["is_preview"] and not current_item["is_preview"] and all(seg.is_sure for seg in source_window)),
        end_reason=str(current_segment.end_reason or current_trace.get("end_reason") or END_REASON_ONGOING_WAIT_CENTER),
        end_bsp_type=current_segment.end_bsp_type,
    )
    merged_trace = _merge_trace(merged_segment, previous_trace, current_trace, zs_items)
    return {
        "segment": merged_segment,
        "trace": merged_trace,
        "is_preview": bool(previous_item["is_preview"] or current_item["is_preview"]),
    }


def _rebuild_movement_item_with_window(
    item: dict[str, Any],
    *,
    source_segments: list[SegmentRecord],
    start_segment_idx: int,
    end_segment_idx: int,
    zs_by_idx: Mapping[int, ZSRecord],
    all_zs: list[ZSRecord],
) -> dict[str, Any]:
    old_segment = item["segment"]
    old_trace = dict(item["trace"])
    source_window = _pick_segments_in_window(
        source_segments,
        start_segment_idx=int(start_segment_idx),
        end_segment_idx=int(end_segment_idx),
    )
    if not source_window:
        return item

    traced_movement_zs = [
        zs
        for zs in _trace_zs_items(old_trace, zs_by_idx, "movement_zs_indices")
        if _zs_overlaps_segment_window(zs, start_segment_idx=start_segment_idx, end_segment_idx=end_segment_idx)
    ]
    traced_classification_zs = [
        zs
        for zs in _trace_zs_items(old_trace, zs_by_idx, "movement_classification_zs_indices")
        if _zs_overlaps_segment_window(zs, start_segment_idx=start_segment_idx, end_segment_idx=end_segment_idx)
    ]
    window_zs = _zs_for_segment_window(
        all_zs,
        start_segment_idx=start_segment_idx,
        end_segment_idx=end_segment_idx,
    )
    movement_zs_lookup = {int(zs.idx): zs for zs in [*traced_movement_zs, *window_zs]}
    movement_zs = sorted(movement_zs_lookup.values(), key=lambda item: int(item.idx))
    classification_zs_lookup = {int(zs.idx): zs for zs in [*traced_classification_zs, *movement_zs]}
    classification_zs = sorted(classification_zs_lookup.values(), key=lambda item: int(item.idx))

    rebuilt = _build_movement_segment(
        segment_idx=int(old_segment.idx),
        source_segments=source_window,
        movement_zs=movement_zs,
        classification_zs=classification_zs,
        is_sure=bool((not item.get("is_preview")) and all(seg.is_sure for seg in source_window) and all(zs.is_sure for zs in movement_zs)),
        end_reason=str(old_segment.end_reason or old_trace.get("end_reason") or END_REASON_STRUCTURE_ONGOING),
        end_bsp_type=old_segment.end_bsp_type,
    )
    rebuilt = replace(
        rebuilt,
        movement_type=old_segment.movement_type,
        movement_direction=old_segment.movement_direction,
        anchor_zs_idx=old_segment.anchor_zs_idx,
    )
    new_trace = dict(old_trace)
    new_trace.update(
        {
            "source_begin_idx": int(rebuilt.source_begin_idx),
            "source_end_idx": int(rebuilt.source_end_idx),
            "movement_type": rebuilt.movement_type,
            "movement_direction": rebuilt.movement_direction,
            "movement_zs_count": rebuilt.movement_zs_count,
            "end_reason": rebuilt.end_reason,
            "end_bsp_type": rebuilt.end_bsp_type,
            "is_sure": bool(rebuilt.is_sure),
        }
    )
    return {
        "segment": rebuilt,
        "trace": new_trace,
        "is_preview": bool(item.get("is_preview")),
    }


def _movement_structure_counts(
    item: dict[str, Any],
    *,
    source_segments: list[SegmentRecord],
) -> dict[str, Any]:
    segment = item["segment"]
    start_idx = int(segment.source_begin_idx if segment.source_begin_idx is not None else segment.idx)
    end_idx = int(segment.source_end_idx if segment.source_end_idx is not None else segment.idx)
    structure_segments = [
        source_segment
        for source_segment in _pick_segments_in_window(
            source_segments,
            start_segment_idx=start_idx,
            end_segment_idx=end_idx,
        )
        if str(source_segment.strict_structure_type or source_segment.structure_type or "").upper() != "CONNECTOR"
    ]
    return {
        "structure_count": len(structure_segments),
        "owner_count": len(
            {
                int(owner_idx)
                for seg in structure_segments
                for owner_idx in [
                    seg.strict_structure_owner_zs_idx
                    if seg.strict_structure_owner_zs_idx is not None
                    else seg.structure_owner_zs_idx
                ]
                if owner_idx is not None
            }
        ),
    }


def _movement_overlap_subgroup_keys(
    item: dict[str, Any],
    subgroup_by_zs: Mapping[int, Mapping[str, int]],
) -> set[tuple[int, int]]:
    keys: set[tuple[int, int]] = set()
    for raw_idx in item.get("trace", {}).get("movement_zs_indices", []) or []:
        subgroup = subgroup_by_zs.get(int(raw_idx))
        if subgroup is None:
            continue
        keys.add((int(subgroup["cluster_id"]), int(subgroup["subgroup_index"])))
    return keys


def _should_keep_overlap_subgroup_boundary(
    previous_item: dict[str, Any],
    current_item: dict[str, Any],
    *,
    subgroup_by_zs: Mapping[int, Mapping[str, int]],
) -> bool:
    previous_keys = _movement_overlap_subgroup_keys(previous_item, subgroup_by_zs)
    current_keys = _movement_overlap_subgroup_keys(current_item, subgroup_by_zs)
    if not previous_keys or not current_keys:
        return False

    previous_clusters = {cluster_id for cluster_id, _ in previous_keys}
    current_clusters = {cluster_id for cluster_id, _ in current_keys}
    shared_clusters = previous_clusters & current_clusters
    if not shared_clusters:
        return False

    for cluster_id in shared_clusters:
        previous_subgroups = {subgroup_index for cid, subgroup_index in previous_keys if cid == cluster_id}
        current_subgroups = {subgroup_index for cid, subgroup_index in current_keys if cid == cluster_id}
        if previous_subgroups == current_subgroups:
            continue
        subgroup_info = None
        for raw_idx in [*(previous_item.get("trace", {}).get("movement_zs_indices", []) or []), *(current_item.get("trace", {}).get("movement_zs_indices", []) or [])]:
            info = subgroup_by_zs.get(int(raw_idx))
            if info is not None and int(info["cluster_id"]) == cluster_id:
                subgroup_info = info
                break
        if subgroup_info is not None and int(subgroup_info.get("subgroup_count", 1)) > 1:
            return True
    return False


def _item_is_explicit_overlap_subgroup(
    item: dict[str, Any],
    subgroup_by_zs: Mapping[int, Mapping[str, int]],
) -> bool:
    keys = _movement_overlap_subgroup_keys(item, subgroup_by_zs)
    if len(keys) != 1:
        return False
    for raw_idx in item.get("trace", {}).get("movement_zs_indices", []) or []:
        subgroup = subgroup_by_zs.get(int(raw_idx))
        if subgroup is None:
            continue
        return int(subgroup.get("subgroup_count", 1)) > 1
    return False


def _normalize_structureless_movements(
    items: list[dict[str, Any]],
    *,
    source_segments: list[SegmentRecord],
    all_zs: list[ZSRecord],
    subgroup_by_zs: Mapping[int, Mapping[str, int]] | None = None,
) -> list[dict[str, Any]]:
    if len(items) <= 1:
        return items

    zs_by_idx = _zs_lookup(all_zs)
    normalized: list[dict[str, Any]] = []
    pending = [dict(item) for item in items]
    idx = 0
    while idx < len(pending):
        item = pending[idx]
        counts = _movement_structure_counts(item, source_segments=source_segments)
        if counts["structure_count"] == 0 or int(item["segment"].movement_zs_count or 0) == 0:
            if subgroup_by_zs and _item_is_explicit_overlap_subgroup(item, subgroup_by_zs):
                normalized.append(item)
                idx += 1
                continue
            segment = item["segment"]
            start_idx = int(segment.source_begin_idx if segment.source_begin_idx is not None else segment.idx)
            end_idx = int(segment.source_end_idx if segment.source_end_idx is not None else segment.idx)

            if idx + 1 < len(pending):
                next_item = pending[idx + 1]
                if subgroup_by_zs and _should_keep_overlap_subgroup_boundary(
                    item,
                    next_item,
                    subgroup_by_zs=subgroup_by_zs,
                ):
                    normalized.append(item)
                    idx += 1
                    continue
                next_segment = next_item["segment"]
                next_end_idx = int(next_segment.source_end_idx if next_segment.source_end_idx is not None else next_segment.idx)
                pending[idx + 1] = _rebuild_movement_item_with_window(
                    next_item,
                    source_segments=source_segments,
                    start_segment_idx=start_idx,
                    end_segment_idx=next_end_idx,
                    zs_by_idx=zs_by_idx,
                    all_zs=all_zs,
                )
                idx += 1
                continue

            if normalized:
                previous_item = normalized[-1]
                if subgroup_by_zs and _should_keep_overlap_subgroup_boundary(
                    previous_item,
                    item,
                    subgroup_by_zs=subgroup_by_zs,
                ):
                    normalized.append(item)
                    idx += 1
                    continue
                previous_segment = previous_item["segment"]
                previous_start_idx = int(previous_segment.source_begin_idx if previous_segment.source_begin_idx is not None else previous_segment.idx)
                normalized[-1] = _rebuild_movement_item_with_window(
                    previous_item,
                    source_segments=source_segments,
                    start_segment_idx=previous_start_idx,
                    end_segment_idx=end_idx,
                    zs_by_idx=zs_by_idx,
                    all_zs=all_zs,
                )
                normalized[-1]["is_preview"] = bool(previous_item.get("is_preview") or item.get("is_preview"))
            else:
                normalized.append(item)
            idx += 1
            continue

        normalized.append(item)
        idx += 1

    return normalized


def _boundary_matches_combined_window_extremum(
    previous_item: dict[str, Any],
    current_item: dict[str, Any],
    *,
    source_segments: list[SegmentRecord],
) -> bool:
    source_by_idx = _segment_lookup(source_segments)
    previous_segment = previous_item["segment"]
    current_segment = current_item["segment"]
    boundary_idx = int(previous_segment.source_end_idx if previous_segment.source_end_idx is not None else previous_segment.idx)
    start_idx = int(previous_segment.source_begin_idx if previous_segment.source_begin_idx is not None else previous_segment.idx)
    end_idx = int(current_segment.source_end_idx if current_segment.source_end_idx is not None else current_segment.idx)
    prices = [
        float(source_by_idx[idx].p2)
        for idx in range(start_idx, end_idx)
        if idx in source_by_idx
    ]
    if not prices or boundary_idx not in source_by_idx:
        return True

    boundary_price = float(source_by_idx[boundary_idx].p2)
    if str(current_segment.dir).upper() == "UP":
        return boundary_price == min(prices)
    return boundary_price == max(prices)


def _normalize_nonextremum_adjacent_consolidations(
    items: list[dict[str, Any]],
    *,
    source_segments: list[SegmentRecord],
    all_zs: list[ZSRecord],
    subgroup_by_zs: Mapping[int, Mapping[str, int]] | None = None,
) -> list[dict[str, Any]]:
    if len(items) <= 1:
        return items

    zs_by_idx = _zs_lookup(all_zs)
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not normalized:
            normalized.append(item)
            continue

        previous_item = normalized[-1]
        previous_segment = previous_item["segment"]
        current_segment = item["segment"]
        should_merge = (
            previous_segment.movement_type == MOVEMENT_CONSOLIDATION
            and current_segment.movement_type == MOVEMENT_CONSOLIDATION
            and str(previous_segment.dir) == str(current_segment.dir)
            and not (
                subgroup_by_zs
                and _should_keep_overlap_subgroup_boundary(
                    previous_item,
                    item,
                    subgroup_by_zs=subgroup_by_zs,
                )
            )
            and not _boundary_matches_combined_window_extremum(
                previous_item,
                current_item=item,
                source_segments=source_segments,
            )
        )
        if should_merge:
            normalized[-1] = _merge_two_movements(
                previous_item=previous_item,
                current_item=item,
                source_segments=source_segments,
                zs_by_idx=zs_by_idx,
            )
            continue
        normalized.append(item)
    return normalized


def _normalize_same_overlap_subgroup_movements(
    items: list[dict[str, Any]],
    *,
    source_segments: list[SegmentRecord],
    all_zs: list[ZSRecord],
    subgroup_by_zs: Mapping[int, Mapping[str, int]] | None = None,
) -> list[dict[str, Any]]:
    if len(items) <= 1 or not subgroup_by_zs:
        return items

    zs_by_idx = _zs_lookup(all_zs)
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not normalized:
            normalized.append(item)
            continue

        previous_item = normalized[-1]
        previous_keys = _movement_overlap_subgroup_keys(previous_item, subgroup_by_zs)
        current_keys = _movement_overlap_subgroup_keys(item, subgroup_by_zs)
        cluster_zs_count = 0
        if previous_keys == current_keys and len(previous_keys) == 1:
            cluster_id, subgroup_index = next(iter(previous_keys))
            for raw_idx in [*(previous_item.get("trace", {}).get("movement_zs_indices", []) or []), *(item.get("trace", {}).get("movement_zs_indices", []) or [])]:
                subgroup = subgroup_by_zs.get(int(raw_idx))
                if subgroup is None:
                    continue
                if int(subgroup["cluster_id"]) == cluster_id and int(subgroup["subgroup_index"]) == subgroup_index:
                    cluster_zs_count = int(subgroup.get("cluster_zs_count", 0))
                    break
        should_merge = bool(previous_keys) and previous_keys == current_keys and len(previous_keys) == 1 and cluster_zs_count >= 4
        if should_merge:
            normalized[-1] = _merge_two_movements(
                previous_item=previous_item,
                current_item=item,
                source_segments=source_segments,
                zs_by_idx=zs_by_idx,
            )
            continue
        normalized.append(item)
    return normalized


def _normalize_boundaries_to_extrema(
    items: list[dict[str, Any]],
    *,
    source_segments: list[SegmentRecord],
    all_zs: list[ZSRecord],
) -> list[dict[str, Any]]:
    if len(items) <= 1:
        return items

    zs_by_idx = _zs_lookup(all_zs)
    normalized = list(items)
    for idx in range(len(normalized) - 1):
        previous_item = normalized[idx]
        current_item = normalized[idx + 1]
        previous_segment = previous_item["segment"]
        current_segment = current_item["segment"]

        proposed_boundary_idx = int(previous_segment.source_end_idx if previous_segment.source_end_idx is not None else previous_segment.idx)
        candidate_start_idx = int(previous_segment.source_begin_idx if previous_segment.source_begin_idx is not None else previous_segment.idx)
        candidate_end_idx = min(
            int(current_segment.source_end_idx if current_segment.source_end_idx is not None else current_segment.idx) - 1,
            int(current_segment.source_end_idx if current_segment.source_end_idx is not None else current_segment.idx) - 1,
        )

        next_dir = str(current_segment.dir or "UP").upper()
        extremum_kind = "LOW" if next_dir == "UP" else "HIGH"
        boundary_idx = _pick_boundary_extremum_segment_idx(
            source_segments,
            proposed_boundary_segment_idx=proposed_boundary_idx,
            candidate_start_segment_idx=candidate_start_idx,
            candidate_end_segment_idx=candidate_end_idx,
            extremum_kind=extremum_kind,
        )
        if boundary_idx == proposed_boundary_idx:
            continue

        prev_start_idx = int(previous_segment.source_begin_idx if previous_segment.source_begin_idx is not None else previous_segment.idx)
        curr_end_idx = int(current_segment.source_end_idx if current_segment.source_end_idx is not None else current_segment.idx)
        if boundary_idx < prev_start_idx or boundary_idx >= curr_end_idx:
            continue

        rebuilt_previous = _rebuild_movement_item_with_window(
            previous_item,
            source_segments=source_segments,
            start_segment_idx=prev_start_idx,
            end_segment_idx=boundary_idx,
            zs_by_idx=zs_by_idx,
            all_zs=all_zs,
        )
        rebuilt_current = _rebuild_movement_item_with_window(
            current_item,
            source_segments=source_segments,
            start_segment_idx=boundary_idx + 1,
            end_segment_idx=curr_end_idx,
            zs_by_idx=zs_by_idx,
            all_zs=all_zs,
        )
        rebuilt_previous["trace"]["takeover_start_segment_idx"] = int(boundary_idx) + 1
        normalized[idx] = rebuilt_previous
        normalized[idx + 1] = rebuilt_current

    return normalized


def _normalize_adjacent_same_direction_trends(
    items: list[dict[str, Any]],
    *,
    source_segments: list[SegmentRecord],
    all_zs: list[ZSRecord],
    subgroup_by_zs: Mapping[int, Mapping[str, int]] | None = None,
) -> list[dict[str, Any]]:
    if len(items) <= 1:
        return items

    zs_by_idx = _zs_lookup(all_zs)
    normalized: list[dict[str, Any]] = []
    for item in items:
        if not normalized:
            normalized.append(item)
            continue
        previous_item = normalized[-1]
        previous_segment = previous_item["segment"]
        current_segment = item["segment"]
        should_merge = (
            _is_trend_movement(previous_segment)
            and _is_trend_movement(current_segment)
            and previous_segment.movement_type == current_segment.movement_type
            and not (
                subgroup_by_zs
                and _should_keep_overlap_subgroup_boundary(
                    previous_item,
                    item,
                    subgroup_by_zs=subgroup_by_zs,
                )
            )
        )
        if should_merge:
            normalized[-1] = _merge_two_movements(
                previous_item=previous_item,
                current_item=item,
                source_segments=source_segments,
                zs_by_idx=zs_by_idx,
            )
            continue
        normalized.append(item)
    return normalized


def _split_movements_by_overlap_subgroups(
    items: list[dict[str, Any]],
    *,
    source_segments: list[SegmentRecord],
    all_zs: list[ZSRecord],
    subgroup_by_zs: Mapping[int, Mapping[str, int]] | None = None,
) -> list[dict[str, Any]]:
    if not items or not subgroup_by_zs:
        return items

    zs_by_idx = _zs_lookup(all_zs)
    split_items: list[dict[str, Any]] = []
    for item in items:
        trace = dict(item["trace"])
        movement_zs = _trace_zs_items(trace, zs_by_idx, "movement_zs_indices")
        if not movement_zs:
            segment = item["segment"]
            start_idx = int(segment.source_begin_idx if segment.source_begin_idx is not None else segment.idx)
            end_idx = int(segment.source_end_idx if segment.source_end_idx is not None else segment.idx)
            movement_zs = _zs_for_segment_window(all_zs, start_segment_idx=start_idx, end_segment_idx=end_idx)

        subgroup_groups: list[tuple[tuple[int, int], list[ZSRecord]]] = []
        for zs in movement_zs:
            subgroup = subgroup_by_zs.get(int(zs.idx))
            if subgroup is None:
                continue
            key = (int(subgroup["cluster_id"]), int(subgroup["subgroup_index"]))
            if not subgroup_groups or subgroup_groups[-1][0] != key:
                subgroup_groups.append((key, [zs]))
            else:
                subgroup_groups[-1][1].append(zs)

        if len(subgroup_groups) <= 1:
            split_items.append(item)
            continue

        segment = item["segment"]
        item_start_idx = int(segment.source_begin_idx if segment.source_begin_idx is not None else segment.idx)
        item_end_idx = int(segment.source_end_idx if segment.source_end_idx is not None else segment.idx)
        previous_end_idx: int | None = None
        for pos, (_, subgroup_zs) in enumerate(subgroup_groups):
            sub_item = {
                "segment": item["segment"],
                "trace": dict(item["trace"]),
                "is_preview": bool(item.get("is_preview")),
            }
            subgroup_zs_ids = [int(zs.idx) for zs in subgroup_zs]
            sub_item["trace"]["movement_zs_indices"] = subgroup_zs_ids
            sub_item["trace"]["movement_classification_zs_indices"] = subgroup_zs_ids

            start_idx = item_start_idx if previous_end_idx is None else previous_end_idx + 1
            if pos + 1 < len(subgroup_groups):
                next_group_start_idx = int(subgroup_groups[pos + 1][1][0].start_segment_idx) - 1
                proposed_end_idx = max(start_idx, next_group_start_idx)
                end_idx = _find_extremum_boundary_segment_idx(
                    source_segments,
                    proposed_boundary_segment_idx=proposed_end_idx,
                )
            else:
                end_idx = item_end_idx
            end_idx = max(start_idx, min(end_idx, item_end_idx))

            rebuilt = _rebuild_movement_item_with_window(
                sub_item,
                source_segments=source_segments,
                start_segment_idx=start_idx,
                end_segment_idx=end_idx,
                zs_by_idx=zs_by_idx,
                all_zs=all_zs,
            )
            split_items.append(rebuilt)
            previous_end_idx = end_idx

    return split_items


def _movement_items_signature(items: list[dict[str, Any]]) -> tuple[tuple[int, int, str, str, bool], ...]:
    signature: list[tuple[int, int, str, str, bool]] = []
    for item in items:
        segment = item["segment"]
        signature.append(
            (
                int(segment.source_begin_idx if segment.source_begin_idx is not None else segment.idx),
                int(segment.source_end_idx if segment.source_end_idx is not None else segment.idx),
                str(segment.movement_type),
                str(segment.dir),
                bool(item.get("is_preview")),
            )
        )
    return tuple(signature)


def _normalize_structure_movement_sequence(
    items: list[dict[str, Any]],
    *,
    source_segments: list[SegmentRecord],
    all_zs: list[ZSRecord],
) -> list[dict[str, Any]]:
    subgroup_by_zs = _build_overlap_cluster_subgroup_lookup(all_zs)
    normalized = _split_movements_by_overlap_subgroups(
        items,
        source_segments=source_segments,
        all_zs=all_zs,
        subgroup_by_zs=subgroup_by_zs,
    )
    normalized = _normalize_adjacent_same_direction_trends(
        normalized,
        source_segments=source_segments,
        all_zs=all_zs,
        subgroup_by_zs=subgroup_by_zs,
    )

    for _ in range(6):
        before = _movement_items_signature(normalized)
        normalized = _normalize_boundaries_to_extrema(
            normalized,
            source_segments=source_segments,
            all_zs=all_zs,
        )
        normalized = _normalize_structureless_movements(
            normalized,
            source_segments=source_segments,
            all_zs=all_zs,
            subgroup_by_zs=subgroup_by_zs,
        )
        normalized = _normalize_same_overlap_subgroup_movements(
            normalized,
            source_segments=source_segments,
            all_zs=all_zs,
            subgroup_by_zs=subgroup_by_zs,
        )
        normalized = _normalize_nonextremum_adjacent_consolidations(
            normalized,
            source_segments=source_segments,
            all_zs=all_zs,
            subgroup_by_zs=subgroup_by_zs,
        )
        normalized = _normalize_adjacent_same_direction_trends(
            normalized,
            source_segments=source_segments,
            all_zs=all_zs,
            subgroup_by_zs=subgroup_by_zs,
        )
        after = _movement_items_signature(normalized)
        if after == before:
            break

    normalized = _normalize_boundaries_to_extrema(
        normalized,
        source_segments=source_segments,
        all_zs=all_zs,
    )
    normalized = _normalize_movement_type_consistency(normalized)
    return normalized


def _normalize_movement_type_consistency(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for item in items:
        segment = item["segment"]
        trace = dict(item["trace"])
        movement_type = str(segment.movement_type or MOVEMENT_UNKNOWN)
        movement_direction = str(segment.movement_direction or MOVEMENT_NONE)
        actual_dir = str(segment.dir or MOVEMENT_NONE).upper()

        if movement_type == MOVEMENT_CONSOLIDATION:
            movement_direction = MOVEMENT_NONE
        elif movement_type == MOVEMENT_TREND_UP and actual_dir != "UP":
            if actual_dir == "DOWN":
                movement_type = MOVEMENT_TREND_DOWN
                movement_direction = "DOWN"
            else:
                movement_type = MOVEMENT_CONSOLIDATION
                movement_direction = MOVEMENT_NONE
        elif movement_type == MOVEMENT_TREND_DOWN and actual_dir != "DOWN":
            if actual_dir == "UP":
                movement_type = MOVEMENT_TREND_UP
                movement_direction = "UP"
            else:
                movement_type = MOVEMENT_CONSOLIDATION
                movement_direction = MOVEMENT_NONE

        if movement_type != segment.movement_type or movement_direction != segment.movement_direction:
            segment = replace(
                segment,
                movement_type=movement_type,
                movement_direction=movement_direction,
            )
            trace["movement_type"] = movement_type
            trace["movement_direction"] = movement_direction

        normalized.append(
            {
                "segment": segment,
                "trace": trace,
                "is_preview": bool(item.get("is_preview")),
            }
        )
    return normalized


# ============================================================
# SECTION: Output Preparation — Preview tail propagation, confirmed/preview splitting, overlap cluster metadata
# ============================================================

def _propagate_preview_tail(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    preview_seen = False
    for item in items:
        if preview_seen or bool(item.get("is_preview")):
            preview_seen = True
            item["is_preview"] = True
            item["segment"].is_sure = False
            item["trace"]["is_sure"] = False
    return items


def _split_confirmed_preview_items(items: list[dict[str, Any]]) -> tuple[list[SegmentRecord], list[dict[str, Any]], list[SegmentRecord], list[dict[str, Any]]]:
    confirmed_segments: list[SegmentRecord] = []
    confirmed_meta: list[dict[str, Any]] = []
    preview_segments: list[SegmentRecord] = []
    preview_meta: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        segment = item["segment"]
        trace = item["trace"]
        segment.idx = idx
        trace["segment_idx"] = idx
        if item["is_preview"]:
            preview_segments.append(segment)
            preview_meta.append(trace)
        else:
            confirmed_segments.append(segment)
            confirmed_meta.append(trace)
    return confirmed_segments, confirmed_meta, preview_segments, preview_meta


def _attach_overlap_cluster_meta(
    meta_items: list[dict[str, Any]],
    *,
    overlap_clusters: list[dict[str, Any]],
    cluster_by_zs: Mapping[int, int],
) -> list[dict[str, Any]]:
    cluster_lookup = {int(item["idx"]): item for item in overlap_clusters}
    for meta in meta_items:
        cluster_ids: list[int] = []
        for zs_idx in meta.get("movement_zs_indices", []) or []:
            cluster_id = cluster_by_zs.get(int(zs_idx))
            if cluster_id is None or cluster_id in cluster_ids:
                continue
            cluster_ids.append(int(cluster_id))
        meta["overlap_cluster_ids"] = cluster_ids
        meta["dominant_overlap_cluster_id"] = cluster_ids[0] if cluster_ids else None
        meta["overlap_clusters"] = [cluster_lookup[idx] for idx in cluster_ids if idx in cluster_lookup]
    return meta_items


def _build_overlap_cluster_movement_groups(
    confirmed_meta: list[dict[str, Any]],
    preview_meta: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    combined = [*confirmed_meta, *preview_meta]
    groups_by_cluster: dict[int, list[dict[str, Any]]] = {}
    for meta in combined:
        cluster_id = meta.get("dominant_overlap_cluster_id")
        if cluster_id is None:
            continue
        groups_by_cluster.setdefault(int(cluster_id), []).append(meta)

    overlap_cluster_movements: list[dict[str, Any]] = []
    for cluster_id, metas in sorted(groups_by_cluster.items(), key=lambda item: item[0]):
        ordered = sorted(metas, key=lambda item: (int(item["source_begin_idx"]), int(item["source_end_idx"])))
        for pos, meta in enumerate(ordered):
            meta["cluster_internal_index"] = pos
            meta["cluster_internal_count"] = len(ordered)
        overlap_cluster_movements.append(
            {
                "cluster_id": cluster_id,
                "movement_count": len(ordered),
                "movements": [
                    {
                        "segment_idx": int(meta["segment_idx"]),
                        "source_begin_idx": int(meta["source_begin_idx"]),
                        "source_end_idx": int(meta["source_end_idx"]),
                        "movement_type": str(meta["movement_type"]),
                        "movement_direction": str(meta["movement_direction"]),
                        "cluster_internal_index": int(meta["cluster_internal_index"]),
                    }
                    for meta in ordered
                ],
            }
        )

    return confirmed_meta, preview_meta, overlap_cluster_movements


# ============================================================
# SECTION: Level Promotion Engine — Source-level promotion, final-segment attachment, recursive source construction
# ============================================================

def _build_promoted_level_from_source(
    source_level: LevelResult,
    base_level: str,
    depth: int,
) -> tuple[LevelResult | None, str | None]:
    all_source_segments = sorted(source_level.data.all_segments(), key=lambda item: item.idx)
    if len(all_source_segments) < 3:
        return None, "insufficient_segments"

    strict_center_module = dict(source_level.data.meta.get("strict_center_module") or {})
    all_source_zs = sorted(source_level.data.all_zs(), key=lambda item: item.idx)
    movement_items, workflow_path_used = run_l0_to_l1_rules(
        profile="legacy",
        source_segments=all_source_segments,
        source_zs=all_source_zs,
        strict_center_module=strict_center_module,
        legacy_runner=_build_movement_items_from_centers,
    )
    if not movement_items:
        return None, ("no_valid_zs" if not all_source_zs else "no_promoted_movements")

    if workflow_path_used == "legacy_structure_sequence":
        overlap_clusters, cluster_by_zs = _build_zs_overlap_clusters(all_source_zs)
        movement_items = _normalize_structure_movement_sequence(
            movement_items,
            source_segments=all_source_segments,
            all_zs=all_source_zs,
        )
    else:
        overlap_clusters, cluster_by_zs = [], {}

    movement_items = _propagate_preview_tail(movement_items)
    confirmed_segments, confirmed_meta, preview_segments, preview_meta = _split_confirmed_preview_items(movement_items)
    if workflow_path_used == "legacy_structure_sequence":
        confirmed_meta = _attach_overlap_cluster_meta(
            confirmed_meta,
            overlap_clusters=overlap_clusters,
            cluster_by_zs=cluster_by_zs,
        )
        preview_meta = _attach_overlap_cluster_meta(
            preview_meta,
            overlap_clusters=overlap_clusters,
            cluster_by_zs=cluster_by_zs,
        )
        confirmed_meta, preview_meta, overlap_cluster_movements = _build_overlap_cluster_movement_groups(
            confirmed_meta,
            preview_meta,
        )
    else:
        overlap_cluster_movements = []
    strict_center_summary = {
        "workflow_rule": str(strict_center_module.get("rule") or ""),
        "workflow_path_used": workflow_path_used,
        "confirmed_zs_count": int(strict_center_module.get("confirmed_zs_count", 0) or 0),
        "initial_non_center_trend_range_count": int(strict_center_module.get("initial_non_center_trend_range_count", 0) or 0),
        "trend_scoped_confirmed_zs_count": int(strict_center_module.get("trend_scoped_confirmed_zs_count", 0) or 0),
        "trend_termination_count": int(strict_center_module.get("trend_termination_count", 0) or 0),
        "split_anchor_count": int(strict_center_module.get("split_anchor_count", 0) or 0),
        "center_candidate_window_count": int(strict_center_module.get("center_candidate_window_count", 0) or 0),
        "center_region_count": int(strict_center_module.get("center_region_count", 0) or 0),
        "non_center_trend_range_count": int(strict_center_module.get("non_center_trend_range_count", 0) or 0),
        "l1_candidate_center_count": int(strict_center_module.get("l1_candidate_center_count", 0) or 0),
        "structure_counts": dict(strict_center_module.get("structure_counts") or {}),
        "inter_center_trend": dict(strict_center_module.get("inter_center_trend") or {}),
    }

    promoted_all_segments = [*confirmed_segments, *preview_segments]
    confirmed_zs, preview_zs = _build_layer_zs(promoted_all_segments)
    level = make_level_result(
        base_level=base_level,
        depth=depth,
        source_level_id=source_level.level_id,
        confirmed_segments=confirmed_segments,
        preview_segments=preview_segments,
        confirmed_zs=confirmed_zs,
        preview_zs=preview_zs,
        confirmed_bsps=[],
        preview_bsps=[],
        meta={
            "kind": "promoted",
            "promotion_rule": (
                STRICT_WORKFLOW_PROMOTION_RULE
                if workflow_path_used == "strict_inter_center_workflow"
                else STRUCTURE_PROMOTION_RULE
            ),
            "center_zone_rule": CENTER_ZONE_RULE,
            "movement_boundary_rule": (
                STRICT_WORKFLOW_BOUNDARY_RULE
                if workflow_path_used == "strict_inter_center_workflow"
                else STRUCTURE_MOVEMENT_BOUNDARY_RULE
            ),
            "trend_relation_rule": TREND_RELATION_RULE,
            "source_level_id": source_level.level_id,
            "zs_overlap_clusters": overlap_clusters,
            "overlap_cluster_movements": overlap_cluster_movements,
            "confirmed_movements": confirmed_meta,
            "preview_movements": preview_meta,
            "source_strict_center_summary": strict_center_summary,
            "workflow_path_used": workflow_path_used,
        },
    )
    return level, None


def _build_next_level(source_level: LevelResult, base_level: str, depth: int) -> tuple[LevelResult | None, str | None]:
    return _build_promoted_level_from_source(source_level, base_level=base_level, depth=depth)


def _attach_final_segments_to_promoted_level(
    source_level: LevelResult,
    promoted_level: LevelResult,
) -> dict[str, Any]:
    bundle = build_final_promoted_bundle_from_layers(
        source_level.to_dict(),
        promoted_level.to_dict(),
    )
    promoted_level.data.meta["final_segments"] = list(bundle["final_segments"])
    promoted_level.data.meta["final_segment_annotations"] = list(bundle["final_segment_annotations"])
    promoted_level.data.meta["adjacent_final_segment_gap_count"] = int(bundle["adjacent_segment_gap_count"])
    promoted_level.data.meta["adjacent_final_segment_gaps"] = list(bundle["adjacent_segment_gaps"])
    promoted_level.data.meta["final_segment_continuity_passed"] = bool(
        int(bundle["adjacent_segment_gap_count"]) == 0
    )
    promoted_level.data.meta["final_segment_rule"] = str(bundle["extreme_joint_rule"])
    return bundle


def _build_next_recursive_source_level(
    promoted_level: LevelResult,
    *,
    base_level: str,
    symbol: str,
) -> LevelResult | None:
    final_segments = list(promoted_level.data.meta.get("final_segments") or [])
    if not final_segments:
        return None
    return build_level_from_segments(
        symbol=symbol,
        base_level=base_level,
        depth=int(promoted_level.depth),
        segments=final_segments,
        source_level_id=promoted_level.source_level_id,
        meta={
            "kind": "finalized_promoted_source",
            "source_promoted_level_id": promoted_level.level_id,
            "source_workflow_path_used": promoted_level.data.meta.get("workflow_path_used"),
            "source_final_segment_rule": promoted_level.data.meta.get("final_segment_rule"),
        },
    )


def promote_levels(level0: LevelResult, max_depth: int, config: Mapping[str, Any] | None = None) -> RecursiveResult:
    _ = config
    base_level = level0.level_id.split(":", 1)[0]
    symbol = str(level0.data.meta.get("symbol") or "UNKNOWN")
    info = build_recursive_info(symbol=symbol, base_level=base_level, max_depth=max_depth)
    layers = [level0]
    current_source_level = level0
    last_output_level = level0

    for depth in range(1, max_depth + 1):
        next_level, reason = _build_next_level(current_source_level, base_level=base_level, depth=depth)
        if next_level is None:
            last_output_level.stop_reason = reason
            break

        _attach_final_segments_to_promoted_level(current_source_level, next_level)
        layers.append(next_level)
        last_output_level = next_level

        next_source_level = _build_next_recursive_source_level(
            next_level,
            base_level=base_level,
            symbol=symbol,
        )
        if next_source_level is None:
            next_level.stop_reason = "no_final_segments_for_next_promotion"
            break
        current_source_level = next_source_level
    else:
        last_output_level.stop_reason = "max_depth_reached"

    return RecursiveResult(info=info, layers=layers)
