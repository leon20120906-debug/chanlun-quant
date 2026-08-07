from __future__ import annotations

from typing import Any, Mapping, Sequence

from chan_recursive_engine.signals import analyze_l2_l1_l0_bsp_flow
from chan_recursive_engine.signals.hierarchy import find_child_segments_by_time, segment_net_direction


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _segment_idx(segment: Mapping[str, Any], *, fallback: int) -> int:
    idx = _as_int(segment.get("idx"), 0)
    return idx if idx else int(fallback)


def _target_segment_idx(segment: Mapping[str, Any], *, fallback: int) -> int:
    return max(0, _segment_idx(segment, fallback=fallback) - 1)


def _target_geometry(segment: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "t1": str(segment.get("t1") or ""),
        "p1": _as_float(segment.get("p1")),
        "t2": str(segment.get("t2") or ""),
        "p2": _as_float(segment.get("p2")),
        "dir": segment_net_direction(segment),
    }


def _mapping_for_segment(
    *,
    level: str,
    segment: Mapping[str, Any],
    fallback: int,
    source_segment_indices: Sequence[int],
) -> dict[str, Any]:
    target_idx = _target_segment_idx(segment, fallback=fallback)
    display_idx = target_idx + 1
    return {
        "target_segment_idx": int(target_idx),
        "target_display_name": str(segment.get("name") or f"{level}-{display_idx}"),
        "mt5_segment_name": str(segment.get("name") or f"{level}-{display_idx}"),
        "source_group_label": str(segment.get("source_group_label") or ""),
        "source_segment_indices": [int(item) for item in source_segment_indices],
        "target_geometry": _target_geometry(segment),
    }


def build_stock_segment_provenance(
    *,
    layers: Mapping[str, Sequence[Mapping[str, Any]]],
) -> dict[str, Any]:
    l0_segments = [dict(item) for item in layers.get("L0") or []]
    l1_segments = [dict(item) for item in layers.get("L1") or []]
    l2_segments = [dict(item) for item in layers.get("L2") or []]

    l1_mappings: list[dict[str, Any]] = []
    for pos, raw_l1 in enumerate(l1_segments, start=1):
        l1 = dict(raw_l1)
        l0_children = find_child_segments_by_time(parent_segment=l1, child_segments=l0_segments)
        source_indices = [
            _target_segment_idx(child, fallback=child_pos)
            for child_pos, child in enumerate(l0_children, start=1)
        ]
        l1_mappings.append(
            _mapping_for_segment(
                level="L1",
                segment=l1,
                fallback=pos,
                source_segment_indices=source_indices,
            )
        )

    l2_mappings: list[dict[str, Any]] = []
    for pos, raw_l2 in enumerate(l2_segments, start=1):
        l2 = dict(raw_l2)
        l1_children = find_child_segments_by_time(parent_segment=l2, child_segments=l1_segments)
        source_indices = [
            _target_segment_idx(child, fallback=child_pos)
            for child_pos, child in enumerate(l1_children, start=1)
        ]
        l2_mappings.append(
            _mapping_for_segment(
                level="L2",
                segment=l2,
                fallback=pos,
                source_segment_indices=source_indices,
            )
        )

    return {
        "schema_version": "stock_segment_provenance_v1",
        "l1": {"mappings": l1_mappings, "mismatch_count": 0, "mismatches": []},
        "l2": {"mappings": l2_mappings, "mismatch_count": 0, "mismatches": []},
    }


def build_stock_bsp_flow_payload(
    *,
    symbol: str,
    base_level: str,
    layers: Mapping[str, Sequence[Mapping[str, Any]]],
    klines: Sequence[Mapping[str, Any]],
    recent_l2_case_count: int = 2,
    internal_probe_recent_l2_count: int = 5,
) -> dict[str, Any]:
    provenance = build_stock_segment_provenance(layers=layers)
    return analyze_l2_l1_l0_bsp_flow(
        symbol=str(symbol),
        base_level=str(base_level),
        provenance=provenance,
        l0_segments=[dict(item) for item in layers.get("L0") or []],
        klines=[dict(item) for item in klines],
        requested_l2_idx=0,
        internal_probe_recent_l2_count=int(internal_probe_recent_l2_count),
        recent_l2_case_count=int(recent_l2_case_count),
    )


def compact_stock_bsp_flow(flow: Mapping[str, Any]) -> dict[str, Any]:
    selected_case = dict(flow.get("selected_case") or {})
    compact_case = {
        "parent_l2": dict(selected_case.get("parent_l2") or {}),
        "counts": dict(selected_case.get("counts") or {}),
        "history_event_count": int(selected_case.get("history_event_count") or 0),
        "l0_event_analysis": [],
    }
    for raw in selected_case.get("l0_event_analysis") or []:
        item = dict(raw)
        compact_case["l0_event_analysis"].append(
            {
                "event_type": str(item.get("event_type") or ""),
                "event_side": str(item.get("event_side") or ""),
                "l1_segment_idx": _as_int(item.get("l1_segment_idx")),
                "l1_segment_name": str(item.get("l1_segment_name") or ""),
                "entry_action": str(item.get("entry_action") or ""),
                "confirmation_action": str(item.get("confirmation_action") or ""),
                "confirmation_time": str(item.get("confirmation_time") or ""),
                "confirmation_price": _as_float(item.get("confirmation_price")),
                "anchor_l0_segment_idx": _as_int(item.get("anchor_l0_segment_idx")),
                "anchor_l0_segment_name": str(item.get("anchor_l0_segment_name") or ""),
                "internal_end_ready": bool(item.get("internal_end_ready")),
                "internal_end_time": str(item.get("internal_end_time") or ""),
                "internal_end_price": _as_float(item.get("internal_end_price")),
                "internal_end_l0_segment_idx": _as_int(item.get("internal_end_l0_segment_idx")),
                "internal_probe_ready": bool(item.get("internal_probe_ready")),
                "internal_probe_time": str(item.get("internal_probe_time") or ""),
                "internal_probe_price": _as_float(item.get("internal_probe_price")),
                "has_turning_probe": bool(item.get("has_turning_probe")),
                "macd_ready": bool(item.get("macd_ready")),
                "macd_area_ready": bool(item.get("macd_area_ready")),
                "price_extreme_ready": bool(item.get("price_extreme_ready")),
                "l0_segment_indices": [int(v) for v in item.get("l0_segment_indices") or []],
            }
        )
    return {
        "schema_version": "stock_bsp_flow_compact_v1",
        "symbol": str(flow.get("symbol") or ""),
        "base_level": str(flow.get("base_level") or ""),
        "case_count": int(flow.get("case_count") or 0),
        "counts": dict(flow.get("counts") or {}),
        "selected_case": compact_case,
    }
