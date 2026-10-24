from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Mapping, Sequence

try:
    from chan_bsp.time_window import child_segments_inside_parent as _child_segments_inside_parent
except ImportError:  # pragma: no cover - supports package import contexts
    from ..chan_bsp.time_window import child_segments_inside_parent as _child_segments_inside_parent

from mt5_sync_support.display_format import _canonical_json, _format_mt5_time

def _display_segment_mapping(segment: dict, target_segment_idx: int, level: str) -> dict[str, Any]:
    """Build provenance mapping consumed by ver5 BSP analysis.

    The BSP analyzer reads geometry from mapping["target_geometry"], not from
    the top-level t1/t2/p1/p2 convenience fields. Keep both shapes so the
    mapping is usable by old debug tooling and by the current BSP engine.
    """
    idx = int(target_segment_idx)
    name = str(segment.get("name") or f"seg{idx + 1}")
    low, high = _segment_low_high_for_center_export(segment)
    geometry = {
        "t1": str(segment.get("t1") or ""),
        "t2": str(segment.get("t2") or ""),
        "p1": float(segment.get("p1", 0.0) or 0.0),
        "p2": float(segment.get("p2", 0.0) or 0.0),
        "low": float(low),
        "high": float(high),
        "dir": _segment_direction_for_center_export(segment),
        "is_sure": bool(segment.get("is_sure", True)),
    }
    return {
        "target_segment_idx": idx,
        "level": str(level),
        "name": name,
        "mt5_segment_name": name,
        "target_display_name": name,
        "target_geometry": geometry,
        **geometry,
    }

def _segment_direction_for_center_export(segment: Mapping[str, Any]) -> str:
    p1 = float(segment.get("p1", 0.0) or 0.0)
    p2 = float(segment.get("p2", 0.0) or 0.0)
    raw = str(segment.get("dir") or "").strip().lower()
    if raw in {"up", "down"}:
        return raw
    return "up" if p2 >= p1 else "down"

def _segment_low_high_for_center_export(segment: Mapping[str, Any]) -> tuple[float, float]:
    p1 = float(segment.get("p1", 0.0) or 0.0)
    p2 = float(segment.get("p2", 0.0) or 0.0)
    endpoint_low = min(p1, p2)
    endpoint_high = max(p1, p2)
    try:
        low = float(segment.get("low"))
    except (TypeError, ValueError):
        low = endpoint_low
    try:
        high = float(segment.get("high"))
    except (TypeError, ValueError):
        high = endpoint_high
    return min(endpoint_low, low), max(endpoint_high, high)

def _build_recent_l2_display_provenance(l1_segments: Sequence[dict], l2_segments: Sequence[dict], recent_l2_count: int) -> dict[str, Any]:
    selected_start = max(0, len(l2_segments) - max(1, int(recent_l2_count)))
    l1_rows = [dict(segment) for segment in l1_segments]
    l1_mappings = [
        _display_segment_mapping(segment, target_segment_idx=idx, level="L1")
        for idx, segment in enumerate(l1_rows)
    ]
    l2_mappings: list[dict[str, Any]] = []
    for parent_idx, parent_segment in list(enumerate(l2_segments))[selected_start:]:
        parent = dict(parent_segment)
        mapping = _display_segment_mapping(parent, target_segment_idx=parent_idx, level="L2")
        parent_children = _child_segments_inside_parent(l1_rows, parent)
        child_keys = {
            (
                str(child.get("name") or ""),
                str(child.get("t1") or ""),
                str(child.get("t2") or ""),
                round(float(child.get("p1", 0.0) or 0.0), 8),
                round(float(child.get("p2", 0.0) or 0.0), 8),
            )
            for child in parent_children
        }
        mapping["source_segment_indices"] = [
            idx for idx, child in enumerate(l1_rows)
            if (
                str(child.get("name") or ""),
                str(child.get("t1") or ""),
                str(child.get("t2") or ""),
                round(float(child.get("p1", 0.0) or 0.0), 8),
                round(float(child.get("p2", 0.0) or 0.0), 8),
            ) in child_keys
        ]
        l2_mappings.append(mapping)
    return {"l1": {"mappings": l1_mappings}, "l2": {"mappings": l2_mappings}}

def _build_l1_centers_export_payload(symbol: str, base_level: str, l1_segments: Sequence[dict], l2_segments: Sequence[dict], recent_l2_count: int = 10) -> dict[str, Any]:
    from chan_recursive_engine.signals.l1_profile import detect_l1_centers

    selected_l2 = [dict(item) for item in l2_segments][-max(1, int(recent_l2_count)):]
    centers_payload: list[dict[str, Any]] = []
    for parent_pos, parent_l2 in enumerate(selected_l2):
        parent_idx = len(l2_segments) - len(selected_l2) + parent_pos
        child_l1 = _child_segments_inside_parent([dict(item) for item in l1_segments], parent_l2)
        centers = detect_l1_centers(child_l1, parent_l2_dir=_segment_direction_for_center_export(parent_l2))
        for center in centers:
            if center.start_pos < 0 or center.end_pos >= len(child_l1):
                continue
            start_segment = child_l1[center.start_pos]
            end_segment = child_l1[center.end_pos]
            involved_segments = child_l1[center.start_pos:center.end_pos + 1]
            lows_highs = [_segment_low_high_for_center_export(item) for item in involved_segments]
            full_low = min((item[0] for item in lows_highs), default=float(center.full_low))
            full_high = max((item[1] for item in lows_highs), default=float(center.full_high))
            centers_payload.append({
                "name": f"l1_center_L2_{parent_idx}_{center.center_idx}",
                "level": "L1",
                "parent_l2_idx": int(parent_idx),
                "parent_l2_name": str(parent_l2.get("name") or f"seg{parent_idx + 1}"),
                "parent_level": "L2",
                "parent_name": str(parent_l2.get("name") or f"seg{parent_idx + 1}"),
                "parent_l2_direction": _segment_direction_for_center_export(parent_l2),
                "center_idx": int(center.center_idx),
                "start_l1_idx": int(str(start_segment.get("name") or "seg0").replace("seg", "") or 0) - 1,
                "end_l1_idx": int(str(end_segment.get("name") or "seg0").replace("seg", "") or 0) - 1,
                "start_segment_idx": int(str(start_segment.get("name") or "seg0").replace("seg", "") or 0) - 1,
                "end_segment_idx": int(str(end_segment.get("name") or "seg0").replace("seg", "") or 0) - 1,
                "start_segment_name": str(start_segment.get("name") or ""),
                "end_segment_name": str(end_segment.get("name") or ""),
                "start_l1_name": str(start_segment.get("name") or ""),
                "end_l1_name": str(end_segment.get("name") or ""),
                "start_time": _format_mt5_time(start_segment.get("t1", "")),
                "end_time": _format_mt5_time(end_segment.get("t2", "")),
                "zd": round(float(center.core_low), 8),
                "zg": round(float(center.core_high), 8),
                "active_zd": round(float(center.active_core_low), 8),
                "active_zg": round(float(center.active_core_high), 8),
                "dd": round(float(full_low), 8),
                "gg": round(float(full_high), 8),
                "segment_count": int(center.segment_count),
                "segment_names": list(center.segment_names),
                "source_segment_names": list(center.segment_names),
                "is_sure": all(bool(dict(item).get("is_sure", True)) for item in involved_segments),
                "is_active": bool(parent_pos == len(selected_l2) - 1 and center.center_idx == len(centers)),
            })
    centers_payload.reverse()
    revision = "sha256:" + hashlib.sha256(_canonical_json(centers_payload).encode("utf-8")).hexdigest()
    return {
        "schema_version": "mt5_centers_v1",
        "revision": revision,
        "generated_at": datetime.now().strftime("%Y.%m.%d %H:%M:%S"),
        "symbol": str(symbol),
        "base_level": str(base_level),
        "level": "L1",
        "source_level": "L1",
        "parent_level": "L2",
        "recent_l2_count": max(1, int(recent_l2_count)),
        "l1_segment_count": int(len(l1_segments)),
        "l2_segment_count": int(len(l2_segments)),
        "center_count": int(len(centers_payload)),
        "centers": centers_payload,
    }

def _build_center_layer_export_payload(symbol: str, base_level: str, level: str, segments: Sequence[dict]) -> dict[str, Any]:
    from chan_recursive_engine.signals.l1_profile import detect_l1_centers

    normalized_level = str(level).upper()
    rows = [dict(item) for item in segments]
    centers_payload: list[dict[str, Any]] = []
    for center in detect_l1_centers(rows):
        if center.start_pos < 0 or center.end_pos >= len(rows):
            continue
        start_segment = rows[center.start_pos]
        end_segment = rows[center.end_pos]
        involved_segments = rows[center.start_pos:center.end_pos + 1]
        lows_highs = [_segment_low_high_for_center_export(item) for item in involved_segments]
        full_low = min((item[0] for item in lows_highs), default=float(center.full_low))
        full_high = max((item[1] for item in lows_highs), default=float(center.full_high))
        centers_payload.append({
            "name": f"{normalized_level}C_{center.center_idx}",
            "level": normalized_level,
            "center_idx": int(center.center_idx),
            "start_time": _format_mt5_time(start_segment.get("t1", "")),
            "end_time": _format_mt5_time(end_segment.get("t2", "")),
            "zd": round(float(center.core_low), 8),
            "zg": round(float(center.core_high), 8),
            "active_zd": round(float(center.active_core_low), 8),
            "active_zg": round(float(center.active_core_high), 8),
            "dd": round(float(full_low), 8),
            "gg": round(float(full_high), 8),
            "start_segment_idx": int(center.start_segment_idx),
            "end_segment_idx": int(center.end_segment_idx),
            "start_segment_name": str(start_segment.get("name") or ""),
            "end_segment_name": str(end_segment.get("name") or ""),
            "segment_count": int(center.segment_count),
            "source_segment_names": list(center.segment_names),
            "is_sure": all(bool(dict(item).get("is_sure", True)) for item in involved_segments),
            "parent_level": "",
            "parent_name": "",
        })
    revision = "sha256:" + hashlib.sha256(_canonical_json(centers_payload).encode("utf-8")).hexdigest()
    return {
        "schema_version": "mt5_centers_v1",
        "revision": revision,
        "generated_at": datetime.now().strftime("%Y.%m.%d %H:%M:%S"),
        "symbol": str(symbol),
        "base_level": str(base_level),
        "level": normalized_level,
        "source_level": normalized_level,
        "center_count": int(len(centers_payload)),
        "centers": centers_payload,
    }
