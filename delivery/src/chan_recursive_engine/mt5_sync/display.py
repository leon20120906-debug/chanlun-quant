from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..analysis.json_builders import (
    build_bsp_flow_export_payload as analysis_build_bsp_flow_export_payload,
    build_ea_signal_export_payload as analysis_build_ea_signal_export_payload,
    build_mt5_display_payload as analysis_build_mt5_display_payload,
)
from ..analysis.json_writer import (
    build_display_payloads_for_export as analysis_build_display_payloads_for_export,
    write_mt5_symbol_level_exports as analysis_write_mt5_symbol_level_exports,
)
from .time_utils import parse_segment_time_text


def build_mt5_display_payload(segments: Sequence[dict[str, Any]], *, color: str = "red", generated_at: str | None = None, prefer_display_endpoint: bool = False) -> dict[str, Any]:
    return analysis_build_mt5_display_payload(segments, color=color, generated_at=generated_at, prefer_display_endpoint=prefer_display_endpoint)


def resolve_recent_l2_window(l2_segments: Sequence[dict[str, Any]], *, recent_segment_count: int) -> tuple[datetime, datetime] | None:
    if not l2_segments:
        return None
    count = max(0, int(recent_segment_count))
    if count <= 0:
        return None
    recent = list(l2_segments[-count:])
    start_dt = parse_segment_time_text(recent[0].get("t1"))
    end_dt = parse_segment_time_text(recent[-1].get("t2"))
    return (end_dt, start_dt) if end_dt < start_dt else (start_dt, end_dt)


def filter_segments_by_window(segments: Sequence[dict[str, Any]], *, window: tuple[datetime, datetime] | None) -> list[dict[str, Any]]:
    if window is None:
        return [dict(item) for item in segments]
    window_start, window_end = window
    kept: list[dict[str, Any]] = []
    for segment in segments:
        seg_start = parse_segment_time_text(segment.get("t1"))
        seg_end = parse_segment_time_text(segment.get("t2"))
        if seg_end < window_start or seg_start > window_end:
            continue
        kept.append(dict(segment))
    return kept


def build_mt5_display_segments(segments: Sequence[dict[str, Any]], *, color: str = "red", prefer_display_endpoint: bool = False) -> list[dict[str, Any]]:
    return list(build_mt5_display_payload(segments, color=color, prefer_display_endpoint=prefer_display_endpoint).get("segments") or [])


def augment_latest_l2_display_endpoint(segments: Sequence[dict[str, Any]], klines: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    augmented = [dict(item) for item in segments]
    if not augmented or not klines:
        return augmented
    latest = dict(augmented[-1])
    if bool(latest.get("is_sure", True)):
        augmented[-1] = latest
        return augmented
    try:
        begin_idx = int(latest.get("begin_idx")); end_idx = int(latest.get("end_idx"))
    except (TypeError, ValueError):
        augmented[-1] = latest
        return augmented
    if begin_idx < 0 or end_idx < begin_idx or begin_idx >= len(klines):
        augmented[-1] = latest
        return augmented
    clamped_end_idx = min(end_idx, len(klines) - 1)
    window = [dict(row) for row in klines[begin_idx : clamped_end_idx + 1]]
    if not window:
        augmented[-1] = latest
        return augmented
    dir_text = str(latest.get("dir") or "").strip().upper()
    if dir_text not in {"UP", "DOWN"}:
        dir_text = "UP" if float(latest.get("p2", 0.0) or 0.0) >= float(latest.get("p1", 0.0) or 0.0) else "DOWN"
    if dir_text == "DOWN":
        target_price = min(float(row.get("low", 0.0) or 0.0) for row in window)
        candidate_offsets = [offset for offset, row in enumerate(window) if float(row.get("low", 0.0) or 0.0) == target_price]
    else:
        target_price = max(float(row.get("high", 0.0) or 0.0) for row in window)
        candidate_offsets = [offset for offset, row in enumerate(window) if float(row.get("high", 0.0) or 0.0) == target_price]
    if not candidate_offsets:
        augmented[-1] = latest
        return augmented
    chosen_idx = begin_idx + candidate_offsets[-1]
    chosen_time = str(dict(klines[chosen_idx]).get("time") or latest.get("t2") or "")
    latest["display_end_idx"] = int(chosen_idx)
    latest["display_t2"] = chosen_time
    latest["display_p2"] = round(float(target_price), 8)
    augmented[-1] = latest
    return augmented


def build_layer_source_info(*, symbol: str, base_level: str, combined_klines_path: Path, chunk_count: int, layer: str, segment_count: int) -> dict[str, Any]:
    return {"kind": "mt5_periodic_sync", "symbol": symbol, "base_level": base_level, "combined_klines_path": str(combined_klines_path), "chunk_count": int(chunk_count), "segment_layer": str(layer).upper(), "source_segment_count": int(segment_count)}


def build_display_payloads_for_export(*, stitched_full_segments: Mapping[str, Sequence[dict[str, Any]]]) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    return analysis_build_display_payloads_for_export(stitched_full_segments=stitched_full_segments, build_display_payload=build_mt5_display_payload)


def write_mt5_symbol_level_exports(**kwargs: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    return analysis_write_mt5_symbol_level_exports(**kwargs)


def build_bsp_flow_export_payload(**kwargs: Any) -> dict[str, Any]:
    return analysis_build_bsp_flow_export_payload(**kwargs)


def build_ea_signal_export_payload(**kwargs: Any) -> dict[str, Any]:
    return analysis_build_ea_signal_export_payload(**kwargs)
