from __future__ import annotations

from typing import Any, Mapping, Sequence

from .context import SignalContext
from .hierarchy import find_child_segments_by_time, last_confirmed_l2_segment, last_effective_segment, segment_net_direction
from .indicators.macd import compute_macd_rows, parse_time_key
from .l1_centers import L1Center, _ranges_overlap, _segment_idx, _segment_low_high, detect_l1_centers
from .l1_first_class_events import _first_class_candidate_payload
from .l1_profile_models import L1PathProfile
from .models import TradeSetup, TrendBias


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


def build_l1_path_profile(context: SignalContext) -> L1PathProfile:
    parent = last_confirmed_l2_segment(context.level("L2").segments)
    if parent is None:
        return L1PathProfile(
            parent_l2_segment_idx=None,
            parent_l2_name="",
            l2_dir="flat",
            l1_path_dir="flat",
            l1_current_dir="flat",
            center_count=0,
            center_mode="no_center",
            current_phase="pre_center",
            macro_phase="pre_center",
            expected_side="none",
            expected_bsp_type="wait_l2_bias",
            status="watching",
            watch_l1_segment_idx=None,
            child_l1_segment_count=0,
            reason="no_effective_l2_segment",
            expected_setups=[],
        )

    children = find_child_segments_by_time(
        parent_segment=parent,
        child_segments=context.level("L1").segments,
    )
    macd_area_by_l1_idx = _build_macd_area_by_segment_idx(
        segments=children,
        klines=context.klines,
    )
    return _build_l1_path_profile_from_parent(
        parent=parent,
        children=children,
        reason="l1_profile_inside_active_l2_segment",
        macd_area_by_l1_idx=macd_area_by_l1_idx if macd_area_by_l1_idx else None,
    )


def build_l1_expected_bsp_setup(
    *,
    context: SignalContext,
    parent_bias: TrendBias,
) -> TradeSetup:
    setups = build_l1_expected_bsp_setups(context=context, parent_bias=parent_bias)
    if setups:
        return setups[0]
    profile = build_l1_path_profile(context)
    return TradeSetup(
        level="L1",
        side=profile.expected_side,
        setup_type=profile.expected_bsp_type,
        status=profile.status,
        parent_bias=parent_bias.bias,
        watch_segment_idx=profile.watch_l1_segment_idx,
        rule_id="l1_path_profile_expected_bsp",
        reason=profile.reason,
        evidence=profile.to_dict(),
    )


def build_l1_expected_bsp_setups(
    *,
    context: SignalContext,
    parent_bias: TrendBias,
) -> list[TradeSetup]:
    profile = build_l1_path_profile(context)
    expected_setups = [dict(item) for item in profile.expected_setups or []]
    if not expected_setups:
        expected_setups = [
            {
                "side": profile.expected_side,
                "setup_type": profile.expected_bsp_type,
                "status": profile.status,
                "phase": profile.current_phase,
                "reason": profile.reason,
                "reference_center_idx": profile.reference_center_idx,
                "center_edge_position": profile.center_edge_position,
                "priority": 0,
            }
        ]
    expected_setups.sort(
        key=lambda item: (
            {"candidate": 2, "watching": 1}.get(str(item.get("status") or ""), 0),
            int(item.get("priority") or 0),
        ),
        reverse=True,
    )
    setups: list[TradeSetup] = []
    for item in expected_setups:
        evidence = profile.to_dict()
        evidence["selected_setup"] = dict(item)
        setups.append(
            TradeSetup(
                level="L1",
                side=str(item.get("side") or ""),
                setup_type=str(item.get("setup_type") or ""),
                status=str(item.get("status") or "watching"),
                parent_bias=parent_bias.bias,
                watch_segment_idx=profile.watch_l1_segment_idx,
                rule_id="l1_path_profile_expected_bsp",
                reason=str(item.get("reason") or profile.reason),
                evidence=evidence,
            )
        )
    return setups
