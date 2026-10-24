from __future__ import annotations

from typing import Any, Mapping, Sequence

from .hierarchy import last_effective_segment, segment_net_direction
from .indicators.macd import compute_macd_rows, parse_time_key
from .l1_centers import L1Center, _ranges_overlap, _segment_idx, _segment_low_high, detect_l1_centers
from .l1_bsp_events import (
    _SECOND_BUY_ANCHOR_TYPES,
    _SECOND_SELL_ANCHOR_TYPES,
    _bi_level_divergence_confirmed,
    _center_oscillation_event_for_profile,
    _comparison_object_payload,
    _event_segment_position,
    _find_prev_same_dir_segment,
    _first_class_candidate_payload,
    _first_class_event_for_profile,
    _l0_sub_level_divergence_confirmed,
    _leg_price_extreme,
    _macd_leg_metrics,
    _second_class_anchor_key,
    _second_class_event_from_anchor,
)
from .l1_profile_models import L1BSPEvent, L1BSPHistory, L1BSPScanStep, L1PathProfile


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default

def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _path_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    if not segments:
        return "flat"
    start = _as_float(segments[0].get("p1"))
    end = _as_float(segments[-1].get("p2"))
    if end > start:
        return "up"
    if end < start:
        return "down"
    return "flat"

def _last_effective_child_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    segment = last_effective_segment(segments)
    if segment is None:
        return "flat"
    return segment_net_direction(segment)

def _build_macd_area_by_segment_idx(
    *,
    segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
) -> dict[int, dict[str, float]]:
    if not klines:
        return {}
    rows = compute_macd_rows(klines)
    result: dict[int, dict[str, float]] = {}
    for pos, raw_segment in enumerate(segments):
        segment = dict(raw_segment)
        start = parse_time_key(segment.get("t1"))
        end = parse_time_key(segment.get("t2"))
        if start is None or end is None:
            continue
        segment_rows = [row for row in rows if start < row["time_key"] <= end]
        if not segment_rows:
            continue
        positive_area = sum(max(_as_float(row.get("macd")), 0.0) for row in segment_rows)
        negative_area = sum(abs(min(_as_float(row.get("macd")), 0.0)) for row in segment_rows)
        dif_values = [_as_float(row.get("dif")) for row in segment_rows]
        dea_values = [_as_float(row.get("dea")) for row in segment_rows]
        direction = segment_net_direction(segment)
        result[_segment_idx(segment, fallback=pos)] = {
            "positive_area": float(positive_area),
            "negative_area": float(negative_area),
            "direction_area": float(positive_area if direction == "up" else negative_area),
            "bar_count": float(len(segment_rows)),
            "dif_high": float(max(dif_values)),
            "dif_low": float(min(dif_values)),
            "dea_high": float(max(dea_values)),
            "dea_low": float(min(dea_values)),
        }
    return result

def _center_mode(center_count: int) -> str:
    if center_count <= 0:
        return "no_center"
    if center_count == 1:
        return "single_center"
    return "multi_center"

def _classify_latest_center_phase(
    *,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[L1Center],
    l2_dir: str,
    l1_current_dir: str,
) -> str:
    if not centers:
        return "pre_center"

    latest = centers[-1]

    latest_segment = segments[-1]
    latest_low, latest_high = _segment_low_high(latest_segment)
    latest_end = _as_float(latest_segment.get("p2"))

    if l2_dir == "up" and latest_end < latest.core_low:
        return "center_below_zd"
    if l2_dir == "down" and latest_end > latest.core_high:
        return "center_above_zg"
    if latest.end_pos >= len(segments) - 1:
        return "inside_center"
    if _ranges_overlap(latest.core_low, latest.core_high, latest_low, latest_high):
        return "inside_center"
    if latest_end > latest.core_high:
        if l1_current_dir == "down":
            return "pullback_after_up_leave"
        return "leave_up"
    if latest_end < latest.core_low:
        if l1_current_dir == "up":
            return "pullback_after_down_leave"
        return "leave_down"
    return "inside_center"

def _classify_macro_phase(*, center_count: int, l1_path_dir: str, l1_current_dir: str) -> str:
    if center_count <= 0:
        return "pre_center"
    if center_count == 1:
        return "single_center"
    if l1_current_dir and l1_current_dir != "flat" and l1_current_dir != l1_path_dir:
        return "divergence_watch"
    return "multi_center_trend"

def _expected_for_phase(*, l2_dir: str, phase: str) -> tuple[str, str, str]:
    if l2_dir == "up":
        mapping = {
            "pre_center": ("buy", "bias_pullback_watch", "watching"),
            "inside_center": ("buy", "center_lower_edge_buy", "watching"),
            "center_below_zd": ("buy", "center_below_zd_buy", "candidate"),
            "leave_up": ("buy", "wait_third_buy_pullback", "watching"),
            "pullback_after_up_leave": ("buy", "third_buy", "candidate"),
            "leave_down": ("buy", "bias_pullback_watch", "watching"),
            "pullback_after_down_leave": ("buy", "bias_pullback_watch", "watching"),
        }
        return mapping.get(phase, ("buy", "l1_buy_watch", "watching"))

    if l2_dir == "down":
        mapping = {
            "pre_center": ("sell", "bias_pullback_watch", "watching"),
            "inside_center": ("sell", "center_upper_edge_sell", "watching"),
            "center_above_zg": ("sell", "center_above_zg_sell", "candidate"),
            "leave_down": ("sell", "wait_third_sell_rebound", "watching"),
            "pullback_after_down_leave": ("sell", "third_sell", "candidate"),
            "leave_up": ("sell", "bias_pullback_watch", "watching"),
            "pullback_after_up_leave": ("sell", "bias_pullback_watch", "watching"),
        }
        return mapping.get(phase, ("sell", "l1_sell_watch", "watching"))

    return "none", "wait_l2_bias", "watching"

def _append_expected_setup(
    target: list[dict[str, Any]],
    *,
    side: str,
    setup_type: str,
    status: str,
    phase: str,
    reference_center: L1Center | None,
    center_edge_position: str,
    reason: str,
    priority: int,
) -> None:
    if side not in {"buy", "sell"}:
        return
    if not str(setup_type or ""):
        return
    target.append(
        {
            "side": str(side),
            "setup_type": str(setup_type),
            "status": str(status),
            "phase": str(phase),
            "reference_center_idx": (
                int(reference_center.center_idx)
                if reference_center is not None
                else None
            ),
            "center_edge_position": str(center_edge_position),
            "reason": str(reason),
            "priority": int(priority),
        }
    )

def _primary_expected_setup(expected_setups: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    if not expected_setups:
        return None

    def _sort_key(item: Mapping[str, Any]) -> tuple[int, int]:
        status_rank = {"candidate": 2, "watching": 1}.get(str(item.get("status") or ""), 0)
        return (status_rank, int(item.get("priority") or 0))

    return max(expected_setups, key=_sort_key)

def _build_l1_path_profile_from_parent(
    *,
    parent: Mapping[str, Any],
    children: Sequence[Mapping[str, Any]],
    reason: str,
    macd_area_by_l1_idx: Mapping[int, Any] | None = None,
    first_class_min_center_count: int = 2,
) -> L1PathProfile:
    l2_dir = segment_net_direction(parent)
    l1_path_dir = _path_direction(children)
    l1_current_dir = _last_effective_child_direction(children)
    centers = detect_l1_centers(children, parent_l2_dir=l2_dir)
    phase = _classify_latest_center_phase(
        segments=children,
        centers=centers,
        l2_dir=l2_dir,
        l1_current_dir=l1_current_dir,
    )
    macro_phase = _classify_macro_phase(
        center_count=len(centers),
        l1_path_dir=l1_path_dir,
        l1_current_dir=l1_current_dir,
    )
    side, expected_bsp_type, status = _expected_for_phase(l2_dir=l2_dir, phase=phase)
    watch_idx = None
    latest_l1_price = 0.0
    if children:
        watch_idx = _segment_idx(children[-1], fallback=len(children) - 1)
        latest_l1_price = _as_float(children[-1].get("p2"))
    reference_center = centers[-1] if centers else None
    center_edge_position = ""
    if reference_center is not None:
        if latest_l1_price < reference_center.core_low:
            center_edge_position = "below_zd"
        elif latest_l1_price > reference_center.core_high:
            center_edge_position = "above_zg"
        else:
            center_edge_position = "inside_core"
    l1_macd_status = ""
    l1_macd_evidence: dict[str, Any] = {}
    expected_setups: list[dict[str, Any]] = []
    _append_expected_setup(
        expected_setups,
        side=side,
        setup_type=expected_bsp_type,
        status=status,
        phase=phase,
        reference_center=reference_center,
        center_edge_position=center_edge_position,
        reason="l1_latest_center_phase_setup",
        priority=(80 if status == "candidate" else 40),
    )
    first_class_payload = _first_class_candidate_payload(
        l2_dir=l2_dir,
        rows=children,
        centers=centers,
        macd_area_by_l1_idx=macd_area_by_l1_idx,
        min_center_count=first_class_min_center_count,
    )
    if first_class_payload:
        l1_macd_status = "candidate"
        l1_macd_evidence = dict(first_class_payload["evidence"])
        _append_expected_setup(
            expected_setups,
            side=str(first_class_payload["side"]),
            setup_type=str(first_class_payload["bsp_type"]),
            status="candidate",
            phase="two_center_divergence_candidate",
            reference_center=(
                first_class_payload.get("reference_center")
                if isinstance(first_class_payload.get("reference_center"), L1Center)
                else reference_center
            ),
            center_edge_position=("above_zg" if str(first_class_payload["side"]) == "sell" else "below_zd"),
            reason="l1_multi_center_first_class_divergence",
            priority=100,
        )
    elif len(centers) >= 2:
        if macd_area_by_l1_idx is not None:
            l1_macd_status = "watching"
            l1_macd_evidence = {
                "center_count": int(len(centers)),
                "reason": "waiting_l1_macd_divergence",
            }
        _append_expected_setup(
            expected_setups,
            side=("sell" if l2_dir == "up" else ("buy" if l2_dir == "down" else "none")),
            setup_type=("first_sell_watch" if l2_dir == "up" else ("first_buy_watch" if l2_dir == "down" else "")),
            status="watching",
            phase=str(macro_phase),
            reference_center=centers[-1] if centers else None,
            center_edge_position=str(center_edge_position),
            reason="l1_multi_center_first_class_watch",
            priority=60,
        )
    primary_setup = _primary_expected_setup(expected_setups) or {
        "side": side,
        "setup_type": expected_bsp_type,
        "status": status,
        "phase": phase,
    }
    return L1PathProfile(
        parent_l2_segment_idx=_segment_idx(parent),
        parent_l2_name=str(parent.get("name") or ""),
        l2_dir=l2_dir,
        l1_path_dir=l1_path_dir,
        l1_current_dir=l1_current_dir,
        center_count=int(len(centers)),
        center_mode=_center_mode(len(centers)),
        current_phase=str(primary_setup.get("phase") or phase),
        macro_phase=str(macro_phase),
        expected_side=str(primary_setup.get("side") or side),
        expected_bsp_type=str(primary_setup.get("setup_type") or expected_bsp_type),
        status=str(primary_setup.get("status") or status),
        watch_l1_segment_idx=watch_idx,
        child_l1_segment_count=int(len(children)),
        centers=list(centers),
        reason=str(reason),
        latest_l1_price=latest_l1_price,
        reference_center_idx=reference_center.center_idx if reference_center is not None else None,
        center_edge_position=center_edge_position,
        l1_macd_status=l1_macd_status,
        l1_macd_evidence=l1_macd_evidence,
        expected_setups=[dict(item) for item in expected_setups],
    )


def scan_l1_bsp_history_for_parent(
    *,
    parent_segment: Mapping[str, Any],
    child_segments: Sequence[Mapping[str, Any]],
    macd_area_by_l1_idx: Mapping[int, Any] | None = None,
    first_class_min_center_count: int = 2,
    include_center_oscillation_events: bool = True,
    l0_segments: Sequence[Mapping[str, Any]] = (),
    l0_macd_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    klines: Sequence[Mapping[str, Any]] = (),
) -> L1BSPHistory:
    rows = [dict(item) for item in child_segments]
    parent_idx = _segment_idx(parent_segment)
    parent_name = str(parent_segment.get("name") or "")
    l2_dir = segment_net_direction(parent_segment)
    steps: list[L1BSPScanStep] = []
    events: list[L1BSPEvent] = []
    last_candidate_signature: tuple[Any, ...] | None = None
    last_was_candidate = False
    first_third_bsp_seen: set[tuple[str, str]] = set()
    first_class_bsp_seen: set[str] = set()
    second_class_bsp_seen: set[tuple[str, int, str]] = set()
    center_oscillation_seen: set[tuple[int | None, str, int]] = set()

    for end_pos in range(len(rows)):
        partial = rows[: end_pos + 1]
        profile = _build_l1_path_profile_from_parent(
            parent=parent_segment,
            children=partial,
            reason="l1_profile_historical_scan_inside_parent_segment",
            macd_area_by_l1_idx=macd_area_by_l1_idx,
            first_class_min_center_count=first_class_min_center_count,
        )
        latest_segment = partial[-1]
        latest_idx = _segment_idx(latest_segment, fallback=end_pos)
        steps.append(
            L1BSPScanStep(
                step_idx=int(end_pos + 1),
                upto_segment_idx=int(latest_idx),
                upto_segment_name=str(latest_segment.get("name") or ""),
                profile=profile,
            )
        )

        is_candidate = (
            profile.status == "candidate"
            and profile.expected_side in {"buy", "sell"}
            and bool(profile.expected_bsp_type)
        )
        signature = (
            profile.expected_side,
            profile.expected_bsp_type,
            profile.reference_center_idx,
            profile.current_phase,
        )
        should_record_candidate = bool(is_candidate and (not last_was_candidate or signature != last_candidate_signature))
        if should_record_candidate and profile.expected_bsp_type in {"third_buy", "third_sell"}:
            third_key = (profile.reference_center_idx, profile.expected_side, profile.expected_bsp_type)
            should_record_candidate = third_key not in first_third_bsp_seen
            if should_record_candidate:
                first_third_bsp_seen.add(third_key)
        if should_record_candidate and profile.expected_bsp_type in {"first_buy_divergence", "first_sell_divergence"}:
            should_record_candidate = False

        if should_record_candidate:
            reference_center = next(
                (item for item in profile.centers if item.center_idx == profile.reference_center_idx),
                profile.centers[0] if profile.centers else None,
            )

            # ---- third‑buy / third‑sell extra checks ----
            if profile.expected_bsp_type in {"third_buy", "third_sell"}:
                latest_low, latest_high = _segment_low_high(latest_segment)
                if profile.expected_side == "buy":
                    if reference_center is None or latest_low <= float(reference_center.core_high):
                        should_record_candidate = False
                else:
                    if reference_center is None or latest_high >= float(reference_center.core_low):
                        should_record_candidate = False

                if should_record_candidate and l0_segments and l0_macd_by_idx:
                    if not _l0_sub_level_divergence_confirmed(
                        l1_segment=latest_segment,
                        l0_segments=l0_segments,
                        l0_macd_by_idx=l0_macd_by_idx,
                        klines=klines,
                        side=profile.expected_side,
                    ):
                        should_record_candidate = False

                # leave‑segment check: the breakout itself must be clean,
                # i.e. must NOT already show divergence at its end.
                if should_record_candidate and l0_segments and l0_macd_by_idx and reference_center is not None:
                    leave_dir = "up" if profile.expected_side == "buy" else "down"
                    opposite_side = "sell" if profile.expected_side == "buy" else "buy"
                    for i in range(int(reference_center.end_pos) + 1, int(end_pos)):
                        seg = dict(rows[i])
                        if segment_net_direction(seg) == leave_dir:
                            if _l0_sub_level_divergence_confirmed(
                                l1_segment=seg,
                                l0_segments=l0_segments,
                                l0_macd_by_idx=l0_macd_by_idx,
                                klines=klines,
                                side=opposite_side,
                            ):
                                should_record_candidate = False
                            break

            if should_record_candidate:
                events.append(
                    L1BSPEvent(
                        event_idx=len(events) + 1,
                        parent_l2_segment_idx=parent_idx,
                        parent_l2_name=parent_name,
                        l2_dir=l2_dir,
                        side=profile.expected_side,
                        bsp_type=profile.expected_bsp_type,
                        phase=profile.current_phase,
                        segment_idx=latest_idx,
                        segment_name=str(latest_segment.get("name") or ""),
                        endpoint="p2",
                        event_time=str(latest_segment.get("t2") or ""),
                        event_price=_as_float(latest_segment.get("p2")),
                        reference_center_idx=profile.reference_center_idx,
                        center_core_low=reference_center.core_low if reference_center is not None else None,
                        center_core_high=reference_center.core_high if reference_center is not None else None,
                        center_edge_position=profile.center_edge_position,
                    )
                )
        if include_center_oscillation_events:
            center_event = _center_oscillation_event_for_profile(
                parent_segment=parent_segment,
                latest_segment=latest_segment,
                latest_pos=end_pos,
                profile=profile,
                rows=rows,
                macd_area_by_l1_idx=macd_area_by_l1_idx,
                l0_segments=l0_segments,
                l0_macd_by_idx=l0_macd_by_idx,
            )
            if center_event is not None:
                center_key = (
                    center_event.reference_center_idx,
                    str(center_event.bsp_type),
                    int(center_event.segment_idx),
                )
                if center_key not in center_oscillation_seen:
                    center_event.event_idx = len(events) + 1
                    events.append(center_event)
                    center_oscillation_seen.add(center_key)
        first_class_event = _first_class_event_for_profile(
            parent_segment=parent_segment,
            rows=partial,
            profile=profile,
            macd_area_by_l1_idx=macd_area_by_l1_idx,
            first_class_min_center_count=first_class_min_center_count,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
            klines=klines,
        )
        if first_class_event is not None and first_class_event.bsp_type not in first_class_bsp_seen:
            first_class_event.event_idx = len(events) + 1
            events.append(first_class_event)
            first_class_bsp_seen.add(first_class_event.bsp_type)
        second_class_anchors = [
            item
            for item in events
            if str(item.bsp_type or "") in (_SECOND_BUY_ANCHOR_TYPES | _SECOND_SELL_ANCHOR_TYPES)
        ]
        for anchor_event in second_class_anchors:
            anchor_key = _second_class_anchor_key(anchor_event)
            if anchor_key in second_class_bsp_seen:
                continue
            second_class_event = _second_class_event_from_anchor(
                parent_segment=parent_segment,
                rows=partial,
                anchor_event=anchor_event,
                l0_segments=l0_segments,
                l0_macd_by_idx=l0_macd_by_idx,
            )
            if second_class_event is None:
                continue
            second_class_event.event_idx = len(events) + 1
            events.append(second_class_event)
            second_class_bsp_seen.add(anchor_key)
        last_candidate_signature = signature if is_candidate else None
        last_was_candidate = bool(is_candidate)

    return L1BSPHistory(
        parent_l2_segment_idx=parent_idx,
        parent_l2_name=parent_name,
        l2_dir=l2_dir,
        child_l1_segment_count=int(len(rows)),
        steps=steps,
        events=events,
    )
