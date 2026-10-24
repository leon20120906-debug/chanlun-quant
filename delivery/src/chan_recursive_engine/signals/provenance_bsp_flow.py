from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
import time
from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction
from .indicators.macd import compute_macd_rows
from .l2_candidate import is_terminal_candidate_l2_mapping
from .l0_center_first_class_confirm import confirm_l0_center_first_class_bsp
from .l0_internal_end_probe import find_l0_internal_end_probe
from .l0_internal_probe import (
    find_l0_internal_probe,
    parse_signal_time,
    segment_direction,
    segment_idx_from_name,
)
from .l0_macd_confirmation import map_macd_to_l0_segments
from .l0_projected_macd_divergence import find_l0_projected_macd_divergence
from .bsp_price_targets import build_bsp_price_targets
from .l0_profile import build_l0_path_profile_from_parent, scan_l0_bsp_history_for_parent
from .l1_profile import scan_l1_bsp_history_for_parent


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _side_direction(side: str) -> str:
    normalized = str(side or "").strip().lower()
    if normalized == "buy":
        return "up"
    if normalized == "sell":
        return "down"
    return "flat"


def _path_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    rows = [dict(item) for item in segments]
    if not rows:
        return "flat"
    start = _as_float(rows[0].get("p1"))
    end = _as_float(rows[-1].get("p2"))
    if end > start:
        return "up"
    if end < start:
        return "down"
    return "flat"


def _geometry_segment(mapping: Mapping[str, Any], *, idx_offset: int = 1, level: str) -> dict[str, Any]:
    geom = dict(mapping.get("target_geometry") or {})
    idx = int(mapping.get("target_segment_idx") or 0) + int(idx_offset)
    p1 = float(geom.get("p1") or 0.0)
    p2 = float(geom.get("p2") or 0.0)
    endpoint_low = min(p1, p2)
    endpoint_high = max(p1, p2)
    low = _as_float(geom.get("low", mapping.get("low")), endpoint_low)
    high = _as_float(geom.get("high", mapping.get("high")), endpoint_high)
    return {
        "idx": idx,
        "name": str(mapping.get("mt5_segment_name") or mapping.get("target_display_name") or f"{level}-{idx}"),
        "t1": str(geom.get("t1") or ""),
        "p1": p1,
        "t2": str(geom.get("t2") or ""),
        "p2": p2,
        "low": min(endpoint_low, low),
        "high": max(endpoint_high, high),
        "dir": str(geom.get("dir") or "").strip().lower(),
        "is_sure": bool(geom.get("is_sure", True)),
        "source_group_segment_count": int(mapping.get("source_group_segment_count") or 0),
        "source_group_label": str(mapping.get("source_group_label") or ""),
        "source_segment_indices": [int(v) for v in mapping.get("source_segment_indices") or []],
    }


def _children_for_l2(
    *,
    l2_mapping: Mapping[str, Any],
    l1_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    children: list[dict[str, Any]] = []
    for source_idx in [int(v) for v in l2_mapping.get("source_segment_indices") or []]:
        mapping = l1_by_idx.get(source_idx)
        if mapping is None:
            continue
        children.append(_geometry_segment(mapping, idx_offset=1, level="L1"))
    return children


def _candidate_l2_scan_parent(parent: Mapping[str, Any], *, direction: str) -> dict[str, Any]:
    scan_parent = dict(parent)
    p1 = _as_float(scan_parent.get("p1"))
    p2 = _as_float(scan_parent.get("p2"))
    span = abs(p2 - p1) or 1.0
    normalized = str(direction or "").strip().lower()
    scan_parent["p1"] = float(p1)
    scan_parent["p2"] = float(p1 + span if normalized == "up" else p1 - span)
    scan_parent["dir"] = "UP" if normalized == "up" else "DOWN"
    scan_parent["candidate_l2"] = True
    scan_parent["l2_filter_mode"] = "candidate_dual_bias_scan"
    return scan_parent


def _merge_candidate_l2_l1_histories(
    *,
    parent: Mapping[str, Any],
    histories: Sequence[Mapping[str, Any]],
    filter_mode: str = "candidate_dual_bias_scan",
    merged_l2_dir: str = "candidate_dual",
) -> dict[str, Any]:
    merged_steps: list[dict[str, Any]] = []
    merged_events: list[dict[str, Any]] = []
    seen_events: set[tuple[Any, ...]] = set()
    scan_summaries: list[dict[str, Any]] = []
    for history in histories:
        history_dict = dict(history)
        l2_dir = str(history_dict.get("l2_dir") or "")
        scan_summaries.append(
            {
                "l2_dir": l2_dir,
                "step_count": int(history_dict.get("step_count") or len(history_dict.get("steps") or [])),
                "event_count": int(history_dict.get("event_count") or len(history_dict.get("events") or [])),
            }
        )
        merged_steps.extend(dict(item) for item in history_dict.get("steps") or [])
        for raw_event in history_dict.get("events") or []:
            event = dict(raw_event)
            key = (
                str(event.get("side") or ""),
                str(event.get("bsp_type") or ""),
                int(event.get("segment_idx") or 0),
                str(event.get("endpoint") or ""),
                str(event.get("event_time") or ""),
                round(_as_float(event.get("event_price")), 8),
            )
            if key in seen_events:
                continue
            seen_events.add(key)
            event["event_idx"] = len(merged_events) + 1
            event["l2_filter_mode"] = filter_mode
            event["parent_l2_actual_dir"] = segment_net_direction(parent)
            merged_events.append(event)

    return {
        "parent_l2_segment_idx": int(parent.get("idx") or 0),
        "parent_l2_name": str(parent.get("name") or ""),
        "l2_dir": merged_l2_dir,
        "parent_l2_actual_dir": segment_net_direction(parent),
        "l2_filter_mode": filter_mode,
        "child_l1_segment_count": int(histories[0].get("child_l1_segment_count") or 0) if histories else 0,
        "step_count": int(len(merged_steps)),
        "event_count": int(len(merged_events)),
        "steps": merged_steps,
        "events": merged_events,
        "candidate_l2_scan_summaries": scan_summaries,
    }


def _check_deadline(deadline_monotonic: float | None) -> None:
    if deadline_monotonic is not None and time.monotonic() > float(deadline_monotonic):
        raise TimeoutError("bsp_flow_analysis_timeout")


def _l0_macd_by_idx(
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
    deadline_monotonic: float | None = None,
) -> dict[int, Mapping[str, Any]]:
    if not l0_segments or not klines:
        return {}
    resolved_macd_rows = (
        [dict(item) for item in macd_rows]
        if macd_rows is not None
        else compute_macd_rows(klines)
    )
    resolved_macd_rows = sorted(
        [row for row in resolved_macd_rows if isinstance(row.get("time_key"), datetime)],
        key=lambda item: item["time_key"],
    )
    if not resolved_macd_rows:
        return {}
    row_times = [row["time_key"] for row in resolved_macd_rows]
    result: dict[int, Mapping[str, Any]] = {}
    for pos, raw_segment in enumerate(l0_segments):
        if pos % 256 == 0:
            _check_deadline(deadline_monotonic)
        segment = dict(raw_segment)
        try:
            start = parse_signal_time(segment.get("t1"))
            end = parse_signal_time(segment.get("t2"))
        except ValueError:
            continue
        left = bisect_right(row_times, start)
        right = bisect_right(row_times, end)
        if right < left:
            left, right = right, left
        rows = resolved_macd_rows[left:right]
        direction = segment_direction(segment)
        positive_area = sum(max(_as_float(row.get("macd")), 0.0) for row in rows)
        negative_area = sum(abs(min(_as_float(row.get("macd")), 0.0)) for row in rows)
        dif_values = [_as_float(row.get("dif")) for row in rows]
        dea_values = [_as_float(row.get("dea")) for row in rows]
        price_low = min(_as_float(segment.get("p1")), _as_float(segment.get("p2")))
        price_high = max(_as_float(segment.get("p1")), _as_float(segment.get("p2")))
        result[segment_idx_from_name(segment, fallback=pos)] = {
            "segment_idx": int(segment_idx_from_name(segment, fallback=pos)),
            "segment_name": str(segment.get("name") or ""),
            "direction": str(direction),
            "t1": str(segment.get("t1") or ""),
            "t2": str(segment.get("t2") or ""),
            "p1": round(_as_float(segment.get("p1")), 8),
            "p2": round(_as_float(segment.get("p2")), 8),
            "price_low": round(float(price_low), 8),
            "price_high": round(float(price_high), 8),
            "bar_count": int(len(rows)),
            "positive_area": round(float(positive_area), 8),
            "negative_area": round(float(negative_area), 8),
            "direction_area": round(float(positive_area if direction == "up" else negative_area), 8),
            "macd_peak_abs": round(float(max((abs(_as_float(row.get("macd"))) for row in rows), default=0.0)), 8),
            "macd_positive_peak": round(float(max((max(_as_float(row.get("macd")), 0.0) for row in rows), default=0.0)), 8),
            "macd_negative_peak_abs": round(float(max((abs(min(_as_float(row.get("macd")), 0.0)) for row in rows), default=0.0)), 8),
            "dif_high": round(float(max(dif_values, default=0.0)), 8),
            "dif_low": round(float(min(dif_values, default=0.0)), 8),
            "dea_high": round(float(max(dea_values, default=0.0)), 8),
            "dea_low": round(float(min(dea_values, default=0.0)), 8),
        }
    return result


def _scan_l1_history_for_l2_parent(
    *,
    parent: Mapping[str, Any],
    child_segments: Sequence[Mapping[str, Any]],
    macd_area_by_l1_idx: Mapping[int, Any] | None,
    candidate_l2: bool,
    l0_segments: Sequence[Mapping[str, Any]] = (),
    l0_macd_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    if not candidate_l2:
        return scan_l1_bsp_history_for_parent(
            parent_segment=parent,
            child_segments=child_segments,
            macd_area_by_l1_idx=macd_area_by_l1_idx,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
        ).to_dict()

    histories = [
        scan_l1_bsp_history_for_parent(
            parent_segment=_candidate_l2_scan_parent(parent, direction=direction),
            child_segments=child_segments,
            macd_area_by_l1_idx=macd_area_by_l1_idx,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
        ).to_dict()
        for direction in ("up", "down")
    ]
    return _merge_candidate_l2_l1_histories(parent=parent, histories=histories)


def _scan_l1_full_history_for_l2_parent(
    *,
    parent: Mapping[str, Any],
    child_segments: Sequence[Mapping[str, Any]],
    macd_area_by_l1_idx: Mapping[int, Any] | None,
    l0_segments: Sequence[Mapping[str, Any]] = (),
    l0_macd_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    histories = [
        scan_l1_bsp_history_for_parent(
            parent_segment=_candidate_l2_scan_parent(parent, direction=direction),
            child_segments=child_segments,
            macd_area_by_l1_idx=macd_area_by_l1_idx,
            include_center_oscillation_events=True,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
        ).to_dict()
        for direction in ("up", "down")
    ]
    return _merge_candidate_l2_l1_histories(
        parent=parent,
        histories=histories,
        filter_mode="l1_full_bidirectional_scan",
        merged_l2_dir="full_bidirectional",
    )


def _macd_area_for_segments(
    *,
    segments: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    macd_prefix: Mapping[str, Any] | None = None,
) -> dict[int, dict[str, float]]:
    result: dict[int, dict[str, float]] = {}
    for pos, raw_segment in enumerate(segments):
        segment = dict(raw_segment)
        start = parse_signal_time(segment.get("t1"))
        end = parse_signal_time(segment.get("t2"))
        if macd_prefix is not None:
            positive_area, negative_area, bar_count = _macd_prefix_area(macd_prefix, start=start, end=end)
        else:
            rows = [row for row in macd_rows if start < row["time_key"] <= end]
            positive_area = sum(max(_as_float(row.get("macd")), 0.0) for row in rows)
            negative_area = sum(abs(min(_as_float(row.get("macd")), 0.0)) for row in rows)
            bar_count = len(rows)
        direction = segment_direction(segment)
        result[segment_idx_from_name(segment, fallback=pos + 1)] = {
            "positive_area": float(positive_area),
            "negative_area": float(negative_area),
            "direction_area": float(positive_area if direction == "up" else negative_area),
            "bar_count": float(bar_count),
        }
    return result


def _build_macd_prefix(macd_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rows = sorted([dict(item) for item in macd_rows], key=lambda item: item.get("time_key") or datetime.min)
    times: list[datetime] = []
    positive_prefix: list[float] = [0.0]
    negative_prefix: list[float] = [0.0]
    for row in rows:
        time_key = row.get("time_key")
        if not isinstance(time_key, datetime):
            continue
        times.append(time_key)
        macd_value = _as_float(row.get("macd"))
        positive_prefix.append(positive_prefix[-1] + max(macd_value, 0.0))
        negative_prefix.append(negative_prefix[-1] + abs(min(macd_value, 0.0)))
    return {
        "times": times,
        "positive_prefix": positive_prefix,
        "negative_prefix": negative_prefix,
    }


def _macd_prefix_area(
    macd_prefix: Mapping[str, Any],
    *,
    start: datetime,
    end: datetime,
) -> tuple[float, float, int]:
    times = list(macd_prefix.get("times") or [])
    positive_prefix = list(macd_prefix.get("positive_prefix") or [0.0])
    negative_prefix = list(macd_prefix.get("negative_prefix") or [0.0])
    left = bisect_right(times, start)
    right = bisect_right(times, end)
    if right < left:
        left, right = right, left
    positive_area = float(positive_prefix[right] - positive_prefix[left])
    negative_area = float(negative_prefix[right] - negative_prefix[left])
    return positive_area, negative_area, int(right - left)


def _l0_segments_inside_l1(
    *,
    l1_segment: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    start = parse_signal_time(l1_segment.get("t1"))
    end = parse_signal_time(l1_segment.get("t2"))
    children: list[dict[str, Any]] = []
    for pos, raw_segment in enumerate(l0_segments):
        segment = dict(raw_segment)
        try:
            seg_start = parse_signal_time(segment.get("t1"))
            seg_end = parse_signal_time(segment.get("t2"))
        except ValueError:
            continue
        if start <= seg_start and seg_end <= end:
            segment.setdefault("idx", segment_idx_from_name(segment, fallback=pos + 1))
            segment.setdefault("dir", segment_direction(segment))
            children.append(segment)
    children.sort(key=lambda item: (parse_signal_time(item.get("t1")), parse_signal_time(item.get("t2"))))
    return children


def _klines_in_segment_window(
    *,
    segment: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    start = parse_signal_time(segment.get("t1"))
    end = parse_signal_time(segment.get("t2"))
    rows: list[dict[str, Any]] = []
    for raw in klines:
        row = dict(raw)
        time_key = row.get("time_key")
        if not isinstance(time_key, datetime):
            try:
                time_key = parse_signal_time(row.get("time"))
            except ValueError:
                continue
        if start <= time_key <= end:
            row["time_key"] = time_key
            rows.append(row)
    rows.sort(key=lambda item: item["time_key"])
    return rows


def _macd_rows_in_segment_window(
    *,
    segment: Mapping[str, Any],
    macd_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    start = parse_signal_time(segment.get("t1"))
    end = parse_signal_time(segment.get("t2"))
    rows: list[dict[str, Any]] = []
    for raw in macd_rows:
        row = dict(raw)
        time_key = row.get("time_key")
        if isinstance(time_key, datetime) and start <= time_key <= end:
            rows.append(row)
    return rows


def _rank_action(action: str) -> int:
    return {"wait": 0, "prepare": 1, "enter": 2}.get(str(action or "wait"), 0)


def _action_at_most(action: str, maximum: str) -> str:
    if _rank_action(action) <= _rank_action(maximum):
        return str(action or "wait")
    return str(maximum)


def _type_confirmation_policy(
    *,
    event_type: str,
    anchor_event_type: str = "",
    entry_action: str,
    confirmation_source: str,
    internal_end_ready: bool,
    center_first_class_action: str,
    projected_macd_ready: bool,
    macd_strict_ready: bool,
    internal_probe_ready: bool,
    has_turning_probe: bool,
    matching_l0_event: Mapping[str, Any] | None,
) -> tuple[str, str, dict[str, Any]]:
    """Apply a typed L1 BSP -> L0 confirmation matrix.

    The raw L0 confirmation code intentionally stays generic.  This policy
    layer prevents newly-added broad L1 location signals, especially center
    oscillation and third-class setups, from becoming executable without
    matching L0 evidence.
    """

    bsp_type = str(event_type or "")
    anchor_type = str(anchor_event_type or "")
    action = str(entry_action or "wait")
    source = str(confirmation_source or "")
    center_enter = str(center_first_class_action or "") == "enter"
    center_prepare = str(center_first_class_action or "") == "prepare"
    has_l0_candidate = matching_l0_event is not None
    macd_warning = bool(projected_macd_ready or macd_strict_ready)
    structural_end = bool(internal_end_ready or center_enter)
    probe_ready = bool(internal_probe_ready or has_turning_probe or has_l0_candidate)
    policy = "generic"
    required: list[str] = []
    passed: list[str] = []

    if bsp_type in {"center_lower_edge_buy", "center_upper_edge_sell"}:
        policy = "center_oscillation_strength_grade"
        required = ["center edge touch", "L0 structure end", "MACD warning/strict"]
        if structural_end and macd_warning:
            action = "enter"
            source = source or "typed_center_oscillation_l0_structure_macd"
            passed = ["A: structure_end+macd"]
        elif structural_end or macd_warning or probe_ready or center_prepare:
            action = _action_at_most(action if _rank_action(action) else "prepare", "prepare")
            source = source or "typed_center_oscillation_prepare"
            passed = ["B: partial_l0_evidence"]
        else:
            action = "wait"
            source = source or "typed_center_oscillation_wait"
            passed = ["C: edge_touch_only"]

    elif bsp_type in {"center_below_zd_buy", "center_above_zg_sell"}:
        policy = "center_outer_edge_symmetric_confirm"
        required = ["outside center edge", "L0 structure end or strict/projected MACD"]
        if structural_end and (macd_warning or probe_ready):
            action = "enter"
            source = source or "typed_center_outer_l0_confirm"
            passed = ["structure_end", "macd_or_probe"]
        elif structural_end or macd_warning or probe_ready:
            action = _action_at_most(action if _rank_action(action) else "prepare", "prepare")
            source = source or "typed_center_outer_prepare"
            passed = ["partial_l0_evidence"]
        else:
            action = "wait"
            source = source or "typed_center_outer_wait"
            passed = ["outside_edge_only"]

    elif bsp_type in {"third_buy", "third_sell"}:
        policy = "third_class_l0_pullback_confirm"
        required = ["not back into center", "L0 pullback end"]
        if structural_end:
            action = "enter"
            source = source or "typed_third_class_l0_pullback_confirm"
            passed = ["pullback_end"]
        elif macd_warning or has_l0_candidate or internal_probe_ready or probe_ready:
            action = _action_at_most(action if _rank_action(action) else "prepare", "prepare")
            source = source or "typed_third_class_prepare"
            passed = ["partial_l0_pullback_evidence"]
        else:
            action = _action_at_most(action if _rank_action(action) else "prepare", "prepare")
            source = source or "typed_third_class_wait"
            passed = ["third_location_only"]

    elif bsp_type in {"second_buy", "second_sell"}:
        policy = "second_class_retest_confirm"
        required = ["equivalent first-class anchor", "higher-low/lower-high", "L0 retest turn"]
        if anchor_type in {"center_lower_edge_buy", "center_upper_edge_sell"}:
            required.append("strict MACD for center-edge anchor")
            if structural_end and macd_strict_ready:
                action = "enter"
                source = source or "typed_second_class_center_edge_strict_confirm"
                passed = ["center_edge_anchor", "structure_end", "strict_macd"]
            elif structural_end or macd_warning or probe_ready or center_prepare:
                action = _action_at_most(action if _rank_action(action) else "prepare", "prepare")
                source = source or "typed_second_class_center_edge_prepare"
                passed = ["center_edge_anchor_partial"]
            else:
                action = "wait"
                source = source or "typed_second_class_center_edge_wait"
                passed = ["center_edge_anchor_without_l0_evidence"]
        elif anchor_type in {"center_below_zd_buy", "center_above_zg_sell"}:
            required.append("structure end plus MACD/probe for outside-center anchor")
            if structural_end and (macd_warning or probe_ready):
                action = "enter"
                source = source or "typed_second_class_center_outer_confirm"
                passed = ["center_outer_anchor", "structure_end", "macd_or_probe"]
            elif structural_end or macd_warning or probe_ready or center_prepare:
                action = _action_at_most(action if _rank_action(action) else "prepare", "prepare")
                source = source or "typed_second_class_center_outer_prepare"
                passed = ["center_outer_anchor_partial"]
            else:
                action = "wait"
                source = source or "typed_second_class_center_outer_wait"
                passed = ["center_outer_anchor_without_l0_evidence"]
        elif structural_end or (macd_strict_ready and probe_ready):
            action = "enter"
            source = source or "typed_second_class_l0_retest_confirm"
            passed = ["retest_turn_confirmed"]
        elif macd_warning or probe_ready or center_prepare:
            action = _action_at_most(action if _rank_action(action) else "prepare", "prepare")
            source = source or "typed_second_class_prepare"
            passed = ["partial_retest_evidence"]

    return action, source, {
        "policy": policy,
        "anchor_event_type": anchor_type,
        "required": required,
        "passed": passed,
        "raw_entry_action": str(entry_action or "wait"),
        "final_entry_action": str(action),
        "structural_end": bool(structural_end),
        "macd_warning": bool(macd_warning),
        "macd_strict_ready": bool(macd_strict_ready),
        "projected_macd_ready": bool(projected_macd_ready),
        "internal_probe_ready": bool(internal_probe_ready),
        "has_turning_probe": bool(has_turning_probe),
        "has_l0_candidate": bool(has_l0_candidate),
    }


def build_l0_event_analysis(
    *,
    event: Mapping[str, Any],
    l1_segment: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    macd_prefix: Mapping[str, Any] | None = None,
    klines: Sequence[Mapping[str, Any]] = (),
    max_delay_minutes: int = 7200,
    internal_probe_enabled: bool = True,
    deadline_monotonic: float | None = None,
) -> dict[str, Any]:
    _ = macd_prefix
    _check_deadline(deadline_monotonic)
    l0_children = _l0_segments_inside_l1(l1_segment=l1_segment, l0_segments=l0_segments)
    scoped_klines = _klines_in_segment_window(segment=l1_segment, klines=klines) if klines else []
    scoped_macd_rows = (
        _macd_rows_in_segment_window(segment=l1_segment, macd_rows=macd_rows)
        if macd_rows
        else []
    )
    side = str(event.get("side") or "")
    side_dir = _side_direction(side)
    divergence_dir = segment_direction(l1_segment)
    effective = [dict(item) for item in l0_children if segment_direction(item) in {"up", "down"}]
    latest = effective[-1] if effective else dict(l1_segment)
    macd_metrics = (
        map_macd_to_l0_segments(
            segments=l0_children,
            klines=scoped_klines,
            macd_rows=scoped_macd_rows,
            config=None,
        )
        if scoped_klines or scoped_macd_rows
        else []
    )
    metrics_by_idx = {int(item.segment_idx): item.to_dict() for item in macd_metrics}
    area_by_idx = {int(item.segment_idx): item.to_dict() for item in macd_metrics}
    _check_deadline(deadline_monotonic)
    profile = build_l0_path_profile_from_parent(
        parent_segment=l1_segment,
        child_segments=l0_children,
        reason="",
        macd_metrics_by_segment_idx=metrics_by_idx if metrics_by_idx else None,
        config=None,
    )
    history = scan_l0_bsp_history_for_parent(
        parent_segment=l1_segment,
        child_segments=l0_children,
        macd_metrics_by_segment_idx=metrics_by_idx if metrics_by_idx else None,
        config=None,
    ).to_dict()
    matching_l0_event = next(
        (
            dict(item)
            for item in history.get("events") or []
            if str(item.get("side") or "") == side
        ),
        None,
    )
    has_counter_move = any(segment_direction(item) == divergence_dir for item in effective)
    has_turning_probe = bool(profile.has_first_class_watch)
    macd_evidence = dict(profile.macd_evidence or {})
    macd_area_ready = bool(macd_evidence.get("histogram_area_shrink"))
    price_extreme_ready = bool(macd_evidence.get("price_extreme_break"))
    macd_ready = bool(profile.confirmed)
    previous_area = macd_evidence.get("previous_leg_macd_area")
    current_area = macd_evidence.get("current_leg_macd_area")
    _check_deadline(deadline_monotonic)
    internal_probe = (
        find_l0_internal_probe(
            side=str(event.get("side") or ""),
            event_time=event.get("event_time"),
            l0_segments=l0_children,
            klines=scoped_klines,
            macd_rows=scoped_macd_rows,
            max_delay_minutes=max_delay_minutes,
        )
        if internal_probe_enabled
        else None
    )
    internal_end_probe = (
        find_l0_internal_end_probe(
            side=str(event.get("side") or ""),
            l0_segments=l0_children,
            klines=scoped_klines,
            macd_rows=scoped_macd_rows,
        )
        if internal_probe_enabled
        else None
    )
    internal_probe_ready = bool(internal_probe)
    internal_end_ready = bool(internal_end_probe)
    projected_macd = (
        find_l0_projected_macd_divergence(
            side=str(event.get("side") or ""),
            l0_segments=l0_children,
            macd_rows=scoped_macd_rows,
            macd_metrics_by_segment_idx=metrics_by_idx if metrics_by_idx else None,
        )
        if scoped_macd_rows
        else None
    )
    projected_macd_ready = bool(projected_macd)
    center_first_class = confirm_l0_center_first_class_bsp(
        side=str(event.get("side") or ""),
        parent_l1_segment=l1_segment,
        l0_segments=l0_children,
        klines=scoped_klines,
        macd_rows=scoped_macd_rows,
        macd_metrics_by_segment_idx=metrics_by_idx if metrics_by_idx else None,
    )
    center_first_class_action = str(center_first_class.get("action") or "wait")
    macd_strict_ready = bool(
        price_extreme_ready
        and macd_area_ready
        and (bool(macd_evidence.get("dif_divergence")) or bool(macd_evidence.get("dea_divergence")))
    )
    structure_end_confirmed = bool(internal_end_ready or center_first_class_action == "enter")
    warning_sources: list[str] = []
    if projected_macd_ready:
        warning_sources.append("projected_macd_divergence")
    if macd_strict_ready:
        warning_sources.append("strict_macd_divergence")
    if internal_probe_ready:
        warning_sources.append("internal_probe")
    if has_turning_probe:
        warning_sources.append("l0_first_class_watch")

    anchor_segment = dict(latest)
    anchor_l0_segment_name = str(anchor_segment.get("name") or "")
    anchor_l0_segment_idx = segment_idx_from_name(anchor_segment) if anchor_segment else 0
    anchor_time = str(anchor_segment.get("t2") or anchor_segment.get("t1") or "")
    anchor_price = _as_float(anchor_segment.get("p2"), _as_float(anchor_segment.get("p1")))
    entry_action = "wait"
    confirmation_action = "wait"
    confirmation_source = ""
    if profile.event_segment_idx is not None and profile.event_time:
        anchor_l0_segment_name = str(profile.event_segment_name or anchor_l0_segment_name)
        anchor_l0_segment_idx = int(profile.event_segment_idx or anchor_l0_segment_idx)
        anchor_time = str(profile.event_time or anchor_time)
        anchor_price = float(profile.event_price or anchor_price)
    if matching_l0_event is not None:
        anchor_l0_segment_name = str(matching_l0_event.get("segment_name") or anchor_l0_segment_name)
        anchor_l0_segment_idx = int(matching_l0_event.get("segment_idx") or anchor_l0_segment_idx)
        anchor_time = str(matching_l0_event.get("event_time") or anchor_time)
        anchor_price = _as_float(matching_l0_event.get("event_price"), anchor_price)
        entry_action = "prepare"
        confirmation_action = entry_action
    if center_first_class_action in {"enter", "prepare"}:
        anchor_l0_segment_name = str(center_first_class.get("anchor_l0_segment_name") or anchor_l0_segment_name)
        anchor_l0_segment_idx = int(center_first_class.get("anchor_l0_segment_idx") or anchor_l0_segment_idx)
        anchor_time = str(center_first_class.get("anchor_time") or anchor_time)
        anchor_price = _as_float(center_first_class.get("anchor_price"), anchor_price)
        entry_action = center_first_class_action
        confirmation_action = entry_action
        if entry_action == "enter":
            confirmation_source = "l0_center_first_class_structure"
    if projected_macd_ready and entry_action == "wait":
        anchor_l0_segment_name = str(projected_macd.get("segment_name") or anchor_l0_segment_name)
        anchor_l0_segment_idx = int(projected_macd.get("segment_idx") or anchor_l0_segment_idx)
        anchor_time = str(projected_macd.get("time") or anchor_time)
        anchor_price = _as_float(projected_macd.get("price"), anchor_price)
        entry_action = "prepare"
        confirmation_action = "prepare"
    if internal_end_ready and entry_action != "enter":
        anchor_l0_segment_name = str(internal_end_probe.get("segment_name") or anchor_l0_segment_name)
        anchor_l0_segment_idx = int(internal_end_probe.get("segment_idx") or anchor_l0_segment_idx)
        anchor_time = str(internal_end_probe.get("time") or anchor_time)
        anchor_price = _as_float(internal_end_probe.get("price"), anchor_price)
        entry_action = "enter"
        confirmation_action = entry_action
        confirmation_source = "l0_internal_structure_end"
    if has_turning_probe and entry_action == "wait":
        entry_action = "prepare"
        confirmation_action = "prepare"
    type_confirmation_policy: dict[str, Any]
    entry_action, confirmation_source, type_confirmation_policy = _type_confirmation_policy(
        event_type=str(event.get("bsp_type") or ""),
        anchor_event_type=str(
            dict(event.get("structure_evidence") or {}).get("anchor_event_type")
            or dict(event.get("structure_evidence") or {}).get("first_event_type")
            or ""
        ),
        entry_action=entry_action,
        confirmation_source=confirmation_source,
        internal_end_ready=internal_end_ready,
        center_first_class_action=center_first_class_action,
        projected_macd_ready=projected_macd_ready,
        macd_strict_ready=macd_strict_ready,
        internal_probe_ready=internal_probe_ready,
        has_turning_probe=has_turning_probe,
        matching_l0_event=matching_l0_event,
    )
    confirmation_action = entry_action

    price_targets = build_bsp_price_targets(
        event=event,
        l1_segment=l1_segment,
        l0_segments=l0_children,
        anchor_l0_segment_idx=anchor_l0_segment_idx,
        anchor_price=anchor_price,
    )

    return {
        "event_idx": int(event.get("event_idx") or 0),
        "event_type": str(event.get("bsp_type") or ""),
        "event_time": str(event.get("event_time") or ""),
        "event_price": _as_float(event.get("event_price"), 0.0),
        "event_side": side,
        "l1_segment_name": str(l1_segment.get("name") or ""),
        "l1_segment_idx": int(l1_segment.get("idx") or 0),
        "l0_segment_count": int(len(l0_children)),
        "physical_l0_segment_count": int(len(l0_children)),
        "l0_path_dir": _path_direction(l0_children),
        "l0_current_dir": str(profile.l0_current_dir),
        "expected_l0_turn_dir": side_dir,
        "has_counter_move": bool(has_counter_move),
        "has_turning_probe": bool(has_turning_probe),
        "macd_area_ready": bool(macd_area_ready),
        "price_extreme_ready": bool(price_extreme_ready),
        "macd_ready": bool(macd_ready),
        "macd_strict_ready": bool(macd_strict_ready),
        "macd_warning_ready": bool(projected_macd_ready or macd_strict_ready),
        "warning_sources": list(warning_sources),
        "structure_end_confirmed": bool(structure_end_confirmed),
        "structure_confirmation_source": str(confirmation_source),
        "type_confirmation_policy": type_confirmation_policy,
        "projected_macd_ready": bool(projected_macd_ready),
        "projected_macd_reason": str((projected_macd or {}).get("reason") or ""),
        "projected_macd_time": str((projected_macd or {}).get("time") or ""),
        "projected_macd_price": _as_float((projected_macd or {}).get("price"), 0.0),
        "projected_macd_previous_area": _as_float((projected_macd or {}).get("previous_area"), 0.0),
        "projected_macd_current_area_so_far": _as_float((projected_macd or {}).get("current_area_so_far"), 0.0),
        "projected_macd_projected_area": _as_float((projected_macd or {}).get("projected_area"), 0.0),
        "projected_macd_area_ratio": _as_float((projected_macd or {}).get("area_ratio"), 0.0),
        "projected_macd_bar_slowdown": bool((projected_macd or {}).get("bar_slowdown")),
        "internal_probe_ready": bool(internal_probe_ready),
        "internal_end_ready": bool(internal_end_ready),
        "center_first_class_ready": bool(center_first_class_action == "enter"),
        "center_first_class_action": center_first_class_action,
        "center_first_class_reason": str(center_first_class.get("reason") or ""),
        "internal_probe_reason": str((internal_probe or {}).get("reason") or ""),
        "internal_probe_time": str((internal_probe or {}).get("time") or ""),
        "internal_probe_price": _as_float((internal_probe or {}).get("price"), 0.0),
        "internal_probe_l0_segment_name": str((internal_probe or {}).get("segment_name") or ""),
        "internal_probe_l0_segment_idx": int((internal_probe or {}).get("segment_idx") or 0),
        "internal_probe_break_level": _as_float((internal_probe or {}).get("break_level"), 0.0),
        "internal_probe_first_area": _as_float((internal_probe or {}).get("first_area"), 0.0),
        "internal_probe_second_area": _as_float((internal_probe or {}).get("second_area"), 0.0),
        "internal_end_reason": str((internal_end_probe or {}).get("reason") or ""),
        "internal_end_time": str((internal_end_probe or {}).get("time") or ""),
        "internal_end_price": _as_float((internal_end_probe or {}).get("price"), 0.0),
        "internal_end_confirm_time": str((internal_end_probe or {}).get("confirm_time") or ""),
        "internal_end_confirm_price": _as_float((internal_end_probe or {}).get("confirm_price"), 0.0),
        "internal_end_l0_segment_name": str((internal_end_probe or {}).get("segment_name") or ""),
        "internal_end_l0_segment_idx": int((internal_end_probe or {}).get("segment_idx") or 0),
        "internal_end_break_level": _as_float((internal_end_probe or {}).get("break_level"), 0.0),
        "internal_end_first_area": _as_float((internal_end_probe or {}).get("first_area"), 0.0),
        "internal_end_second_area": _as_float((internal_end_probe or {}).get("second_area"), 0.0),
        "internal_end_macd_support_count": int((internal_end_probe or {}).get("macd_support_count") or 0),
        "entry_action": entry_action,
        "confirmation_action": confirmation_action,
        "confirmation_time": anchor_time,
        "confirmation_price": anchor_price,
        "post_event_trigger_segment_name": "",
        "post_event_previous_segment_name": "",
        "post_event_trigger_delay_minutes": None,
        "anchor_l0_segment_name": anchor_l0_segment_name,
        "anchor_l0_segment_idx": anchor_l0_segment_idx,
        "anchor_time": anchor_time,
        "anchor_price": anchor_price,
        "price_targets": price_targets,
        "target_1": _as_float(price_targets.get("target_1"), 0.0),
        "target_1_reason": str(price_targets.get("target_1_reason") or ""),
        "target_2": _as_float(price_targets.get("target_2"), 0.0),
        "target_2_reason": str(price_targets.get("target_2_reason") or ""),
        "target_3": _as_float(price_targets.get("target_3"), 0.0),
        "target_3_reason": str(price_targets.get("target_3_reason") or ""),
        "stop_loss": _as_float(price_targets.get("stop_loss"), 0.0),
        "stop_loss_reason": str(price_targets.get("stop_loss_reason") or ""),
        "previous_opposite_area": previous_area,
        "current_opposite_area": current_area,
        "l0_segment_indices": [segment_idx_from_name(item, fallback=pos + 1) for pos, item in enumerate(l0_children)],
        "l0_segments": l0_children,
        "l0_macd_area_by_idx": {str(key): value for key, value in area_by_idx.items()},
        "l0_profile": profile.to_dict(),
        "l0_history": history,
        "l0_matching_event": matching_l0_event or {},
        "l0_center_first_class_confirm": center_first_class,
        "l0_projected_macd_divergence": projected_macd or {},
    }


def analyze_l2_l1_l0_bsp_flow(
    *,
    symbol: str,
    base_level: str,
    provenance: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    requested_l2_idx: int = 0,
    max_delay_minutes: int = 7200,
    internal_probe_recent_l2_count: int = 5,
    recent_l2_case_count: int | None = None,
    deadline_monotonic: float | None = None,
) -> dict[str, Any]:
    _check_deadline(deadline_monotonic)
    l1_mappings = [dict(item) for item in dict(provenance.get("l1") or {}).get("mappings") or []]
    l2_mappings = [dict(item) for item in dict(provenance.get("l2") or {}).get("mappings") or []]
    l1_by_idx = {int(item["target_segment_idx"]): item for item in l1_mappings if "target_segment_idx" in item}
    parsed_klines: list[dict[str, Any]] = []
    for raw_kline in klines:
        row = dict(raw_kline)
        try:
            row["time_key"] = parse_signal_time(row.get("time"))
        except ValueError:
            continue
        parsed_klines.append(row)
    macd_rows = compute_macd_rows(parsed_klines) if parsed_klines else []
    _check_deadline(deadline_monotonic)
    macd_prefix = _build_macd_prefix(macd_rows) if macd_rows else None
    l0_macd_by_idx = _l0_macd_by_idx(
        l0_segments,
        parsed_klines,
        macd_rows=macd_rows,
        deadline_monotonic=deadline_monotonic,
    )
    _check_deadline(deadline_monotonic)
    cases: list[tuple[int, int, int, dict[str, Any]]] = []
    l2_indices = [int(item.get("target_segment_idx") or 0) + 1 for item in l2_mappings]
    latest_l2_idx = max(l2_indices) if l2_indices else 0
    probe_floor_idx = max(1, latest_l2_idx - max(1, int(internal_probe_recent_l2_count)) + 1)
    selected_l2_mappings = list(l2_mappings)
    if requested_l2_idx <= 0 and recent_l2_case_count is not None:
        recent_count = max(1, int(recent_l2_case_count))
        selected_l2_mappings = sorted(
            selected_l2_mappings,
            key=lambda item: int(item.get("target_segment_idx") or 0),
        )[-recent_count:]

    last_l2_mapping_idx = max((int(item.get("target_segment_idx") or 0) for item in l2_mappings), default=-1)
    neutralized_candidate_l2_indices: list[int] = []
    for raw_l2 in selected_l2_mappings:
        _check_deadline(deadline_monotonic)
        is_last_mapping = int(raw_l2.get("target_segment_idx") or 0) == int(last_l2_mapping_idx)
        candidate_l2 = requested_l2_idx <= 0 and is_terminal_candidate_l2_mapping(
            raw_l2,
            is_last_mapping=is_last_mapping,
        )
        parent = _geometry_segment(raw_l2, idx_offset=1, level="L2")
        if requested_l2_idx > 0 and int(parent["idx"]) != int(requested_l2_idx):
            continue
        if candidate_l2:
            neutralized_candidate_l2_indices.append(int(parent["idx"]))
        children = _children_for_l2(l2_mapping=raw_l2, l1_by_idx=l1_by_idx)
        if len(children) < 3:
            continue
        macd_area_by_l1_idx = _macd_area_for_segments(
            segments=children,
            macd_rows=macd_rows,
            macd_prefix=macd_prefix,
        )
        history = _scan_l1_history_for_l2_parent(
            parent=parent,
            child_segments=children,
            macd_area_by_l1_idx=macd_area_by_l1_idx,
            candidate_l2=bool(candidate_l2),
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
        )
        l1_full_history = _scan_l1_full_history_for_l2_parent(
            parent=parent,
            child_segments=children,
            macd_area_by_l1_idx=macd_area_by_l1_idx,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
        )
        child_by_name = {str(item.get("name") or ""): dict(item) for item in children}
        l0_event_analysis: list[dict[str, Any]] = []
        for event in history.get("events") or []:
            l1_segment = child_by_name.get(str(event.get("segment_name") or ""))
            if l1_segment is None:
                continue
            l0_event_analysis.append(
                build_l0_event_analysis(
                    event=event,
                    l1_segment=l1_segment,
                    l0_segments=l0_segments,
                    macd_rows=macd_rows,
                    macd_prefix=macd_prefix,
                    klines=parsed_klines,
                    max_delay_minutes=max_delay_minutes,
                    internal_probe_enabled=bool(requested_l2_idx > 0 or int(parent["idx"]) >= probe_floor_idx),
                    deadline_monotonic=deadline_monotonic,
                )
            )
        l1_full_event_analysis: list[dict[str, Any]] = []
        for event in l1_full_history.get("events") or []:
            l1_segment = child_by_name.get(str(event.get("segment_name") or ""))
            if l1_segment is None:
                continue
            l1_full_event_analysis.append(
                build_l0_event_analysis(
                    event=event,
                    l1_segment=l1_segment,
                    l0_segments=l0_segments,
                    macd_rows=macd_rows,
                    macd_prefix=macd_prefix,
                    klines=parsed_klines,
                    max_delay_minutes=max_delay_minutes,
                    internal_probe_enabled=bool(requested_l2_idx > 0 or int(parent["idx"]) >= probe_floor_idx),
                    deadline_monotonic=deadline_monotonic,
                )
            )
        enter_count = sum(1 for item in l0_event_analysis if item.get("entry_action") == "enter")
        prepare_count = sum(1 for item in l0_event_analysis if item.get("entry_action") == "prepare")
        wait_count = int(len(l0_event_analysis) - enter_count - prepare_count)
        full_enter_count = sum(1 for item in l1_full_event_analysis if item.get("entry_action") == "enter")
        full_prepare_count = sum(1 for item in l1_full_event_analysis if item.get("entry_action") == "prepare")
        full_wait_count = int(len(l1_full_event_analysis) - full_enter_count - full_prepare_count)
        case = {
            "parent_l2": parent,
            "candidate_l2": bool(candidate_l2),
            "l2_filter_mode": "candidate_dual_bias_scan" if candidate_l2 else "confirmed_l2_direction",
            "child_l1_segments": children,
            "child_l1_count": int(len(children)),
            "history": history,
            "history_event_count": int(len(history.get("events") or [])),
            "l0_event_analysis": l0_event_analysis,
            "l1_bsp_full_history": l1_full_history,
            "l1_bsp_full_event_count": int(len(l1_full_history.get("events") or [])),
            "l1_bsp_full_event_analysis": l1_full_event_analysis,
            "l1_macd_area_by_idx": {str(key): value for key, value in macd_area_by_l1_idx.items()},
            "counts": {
                "enter": int(enter_count),
                "prepare": int(prepare_count),
                "wait": int(wait_count),
                "l1_full_enter": int(full_enter_count),
                "l1_full_prepare": int(full_prepare_count),
                "l1_full_wait": int(full_wait_count),
            },
        }
        cases.append((enter_count, prepare_count, int(len(history.get("events") or [])), case))
    cases.sort(key=lambda item: (item[0], item[1], item[2], int(item[3]["parent_l2"].get("idx") or 0)), reverse=True)
    selected_case = cases[0][3] if cases else {}
    return {
        "schema_version": "l2_l1_l0_bsp_flow_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "requested_l2_idx": int(requested_l2_idx),
        "case_count": int(len(cases)),
        "selected_case": selected_case,
        "cases": [item[3] for item in cases],
        "counts": {
            "l0_segments": int(len(l0_segments)),
            "klines": int(len(klines)),
            "selected_events": int(selected_case.get("history_event_count") or 0) if selected_case else 0,
            "selected_l0_entries": int((selected_case.get("counts") or {}).get("enter") or 0) if selected_case else 0,
            "skipped_terminal_candidate_l2": 0,
            "neutralized_terminal_candidate_l2": int(len(neutralized_candidate_l2_indices)),
        },
        "skipped_terminal_candidate_l2_indices": [],
        "neutralized_terminal_candidate_l2_indices": neutralized_candidate_l2_indices,
    }

