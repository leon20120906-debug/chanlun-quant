from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping, Sequence

from chan_recursive_engine.signals import (
    TradeSetup,
    build_l0_timing_trigger,
    build_l1_path_profile,
    detect_l1_centers,
    map_macd_to_l0_segments,
    scan_l1_bsp_history_for_parent,
)
from chan_recursive_engine.signals.context import build_signal_context
from chan_recursive_engine.signals.hierarchy import find_child_segments_by_time, last_effective_segment, segment_net_direction


def _l0_macd_for_segments(
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
) -> dict[int, dict[str, Any]]:
    if not l0_segments or not klines:
        return {}
    metrics = map_macd_to_l0_segments(segments=l0_segments, klines=klines)
    return {int(item.segment_idx): item.to_dict() for item in metrics}

from .bsp_rules import (
    entry_label_from_action,
    sell_type_from_bsp_type,
    signal_bucket_from_entry_action,
)
from .sell_models import (
    SELL_TYPE_CENTER_UPPER_EDGE_SELL,
    SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL,
    SELL_TYPE_CROSS_L2_THIRD_SELL,
    SELL_TYPE_FIRST_CENTER_THIRD_SELL,
    SELL_TYPE_FIRST_SELL,
    SELL_TYPE_PRIORITY,
    SELL_TYPE_SECOND_SELL,
    SellPointCandidate,
)


@dataclass
class SellLayerBundle:
    symbol: str
    base_level: str
    layers: dict[str, list[dict[str, Any]]]
    klines: list[dict[str, Any]]
    groups_by_level: dict[str, list[dict[str, Any]]] | None = None
    zs_by_level: dict[str, list[dict[str, Any]]] | None = None
    meta: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        from .sell_serializers import sell_layer_bundle_to_dict

        return sell_layer_bundle_to_dict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SellLayerBundle":
        from .sell_serializers import sell_layer_bundle_from_dict

        return sell_layer_bundle_from_dict(data)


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


def _parse_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
        "%Y-%m-%d",
        "%Y.%m.%d",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    digits = "".join(ch for ch in text if ch.isdigit())
    for length, fmt in ((14, "%Y%m%d%H%M%S"), (12, "%Y%m%d%H%M"), (8, "%Y%m%d")):
        if len(digits) >= length:
            try:
                return datetime.strptime(digits[:length], fmt)
            except ValueError:
                continue
    return None


def _latest_kline_dt(klines: Sequence[Mapping[str, Any]]) -> datetime | None:
    if not klines:
        return None
    return _parse_dt(dict(klines[-1]).get("time"))


def _fresh_anchor_ok(
    *,
    anchor_time: Any,
    klines: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None,
) -> bool:
    conf = dict(config or {})
    if conf.get("max_anchor_age_hours") is not None:
        max_age = timedelta(hours=max(0.0, _as_float(conf.get("max_anchor_age_hours"))))
    elif conf.get("max_anchor_age_days") is not None:
        max_age = timedelta(days=max(0.0, _as_float(conf.get("max_anchor_age_days"))))
    else:
        return True
    latest_dt = _latest_kline_dt(klines)
    anchor_dt = _parse_dt(anchor_time)
    if latest_dt is None or anchor_dt is None:
        return True
    age = latest_dt - anchor_dt
    return timedelta(0) <= age < max_age


def _latest_anchor_distance_ok(*, latest: float, anchor: float, config: Mapping[str, Any] | None) -> bool:
    conf = dict(config or {})
    max_distance_pct = conf.get("max_latest_anchor_distance_pct", 0.02)
    if max_distance_pct is None:
        return True
    if anchor <= 0.0 or latest <= 0.0:
        return True
    distance_pct = abs(float(latest) - float(anchor)) / abs(float(anchor))
    return distance_pct <= max(0.0, _as_float(max_distance_pct))


def _segment_direction(segment: Mapping[str, Any]) -> str:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    if p2 > p1:
        return "up"
    if p2 < p1:
        return "down"
    return "flat"


def _segment_direction_by_idx(segments: Sequence[Mapping[str, Any]], segment_idx: Any) -> str:
    expected = _as_int(segment_idx)
    for pos, raw in enumerate(segments):
        segment = dict(raw)
        idx = _as_int(segment.get("idx"), pos)
        if idx == expected:
            return _segment_direction(segment)
    return "flat"


def _sell_l1_segment_direction_ok(layers: Mapping[str, Sequence[Mapping[str, Any]]], segment_idx: Any) -> bool:
    return _segment_direction_by_idx(layers.get("L1") or [], segment_idx) == "up"


def _segment_low_high(segment: Mapping[str, Any]) -> tuple[float, float]:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    return min(p1, p2), max(p1, p2)


def _latest_price(klines: Sequence[Mapping[str, Any]], layers: Mapping[str, Sequence[Mapping[str, Any]]]) -> float:
    if klines:
        return _as_float(dict(klines[-1]).get("close"))
    for level in ("L0", "L1", "L2"):
        rows = list(layers.get(level) or [])
        if rows:
            return _as_float(dict(rows[-1]).get("p2"))
    return 0.0


def _support_reference(layers: Mapping[str, Sequence[Mapping[str, Any]]], fallback: float) -> float:
    lows: list[float] = []
    for raw in list(layers.get("L1") or [])[-6:]:
        low, high = _segment_low_high(raw)
        _ = high
        lows.append(low)
    return min(lows, default=float(fallback))


def _exit_zone(anchor_price: float, *, buffer_pct: float) -> tuple[float, float]:
    price = float(anchor_price)
    width = abs(price) * max(0.0, float(buffer_pct))
    return price - width, price + width


def _risk_price(reference: float, *, buffer_pct: float) -> float:
    return float(reference) * (1.0 + max(0.0, float(buffer_pct)))


def _build_setup(*, side: str, setup_type: str, status: str, watch_segment_idx: int, evidence: Mapping[str, Any]) -> TradeSetup:
    return TradeSetup(
        level="L1",
        side=str(side),
        setup_type=str(setup_type),
        status=str(status),
        parent_bias="short" if side == "sell" else "long",
        watch_segment_idx=int(watch_segment_idx),
        rule_id="a_share_sell_point",
        reason=str(evidence.get("reason") or "a_share_sell_point"),
        evidence=dict(evidence),
    )


def _l1_macd_area_by_idx(
    *,
    l1_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None,
) -> dict[int, dict[str, Any]]:
    if not klines:
        return {}
    metrics = map_macd_to_l0_segments(segments=l1_segments, klines=klines, config=config)
    return {int(item.segment_idx): item.to_dict() for item in metrics}


def _l0_trigger_ok(status: str, config: Mapping[str, Any] | None) -> bool:
    allowed = set(dict(config or {}).get("allowed_l0_statuses") or ["watching", "candidate", "triggered"])
    return str(status) in allowed


def _l0_brewing_ok(trigger_evidence: Mapping[str, Any], config: Mapping[str, Any] | None) -> bool:
    conf = dict(config or {})
    min_child_count = int(conf.get("min_l0_child_segments_for_brewing", 1))
    child_count = _as_int(trigger_evidence.get("child_l0_segment_count"))
    if child_count >= min_child_count:
        return True
    macd = dict(trigger_evidence.get("macd_confirmation") or {})
    macd_flags = [
        bool(macd.get("price_extreme_break")),
        bool(macd.get("dif_divergence")),
        bool(macd.get("dea_divergence")),
        bool(macd.get("histogram_area_shrink")),
        bool(macd.get("macd_peak_shrink")),
        bool(macd.get("cross_confirmed")),
    ]
    return sum(1 for item in macd_flags if item) >= int(conf.get("min_l0_macd_flags_for_brewing", 2))


def _entry_decision(trigger: Any) -> dict[str, Any]:
    return dict(dict(getattr(trigger, "evidence", {}) or {}).get("entry_decision") or {})


def _center_edge_zone_pct(config: Mapping[str, Any] | None) -> float:
    return max(0.05, min(0.8, _as_float(dict(config or {}).get("center_edge_zone_pct"), 0.35)))


def _latest_effective_l1_segment(segments: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    return last_effective_segment([dict(item) for item in segments])


def _candidate_from_l1_profile(
    *,
    symbol: str,
    name: str,
    bundle: SellLayerBundle,
    config: Mapping[str, Any] | None,
) -> SellPointCandidate | None:
    context = build_signal_context(
        symbol=symbol,
        base_level=bundle.base_level,
        layers=bundle.layers,
        groups_by_level=bundle.groups_by_level,
        zs_by_level=bundle.zs_by_level,
        klines=bundle.klines,
        meta=bundle.meta,
    )
    profile = build_l1_path_profile(context)
    if profile.expected_side != "sell":
        return None
    if profile.expected_bsp_type != "third_sell":
        return None
    if profile.center_count != 1:
        return None
    if profile.l2_dir != "down":
        return None
    if profile.current_phase != "pullback_after_down_leave":
        return None
    if profile.l1_current_dir != "up":
        return None
    if profile.watch_l1_segment_idx is None:
        return None
    if not _sell_l1_segment_direction_ok(bundle.layers, profile.watch_l1_segment_idx):
        return None

    setup = _build_setup(
        side="sell",
        setup_type="third_sell",
        status=profile.status,
        watch_segment_idx=profile.watch_l1_segment_idx,
        evidence=profile.to_dict(),
    )
    trigger = build_l0_timing_trigger(context=context, setup=setup, config=config)
    if not _l0_trigger_ok(trigger.status, config):
        return None
    if trigger.status == "watching" and not _l0_brewing_ok(trigger.evidence, config):
        return None
    if not _fresh_anchor_ok(anchor_time=trigger.anchor_time, klines=bundle.klines, config=config):
        return None

    center = profile.centers[0]
    latest = _latest_price(bundle.klines, bundle.layers)
    if not _latest_anchor_distance_ok(latest=latest, anchor=trigger.anchor_price, config=config):
        return None
    exit_low, exit_high = _exit_zone(trigger.anchor_price, buffer_pct=_as_float(dict(config or {}).get("exit_buffer_pct"), 0.005))
    risk_ref_candidates = [float(trigger.anchor_price), float(center.core_low)]
    if latest > 0.0:
        risk_ref_candidates.append(float(latest) * 1.005)
    risk_ref = max(risk_ref_candidates)
    is_setup_stage = trigger.status == "watching"
    entry_decision = _entry_decision(trigger)
    signal_bucket = signal_bucket_from_entry_action(entry_decision.get("action"))
    return SellPointCandidate(
        symbol=symbol,
        name=name,
        sell_type=SELL_TYPE_FIRST_CENTER_THIRD_SELL,
        priority=SELL_TYPE_PRIORITY[SELL_TYPE_FIRST_CENTER_THIRD_SELL],
        status=trigger.status,
        anchor_time=trigger.anchor_time,
        anchor_price=trigger.anchor_price,
        latest_price=latest,
        exit_zone_low=exit_low,
        exit_zone_high=exit_high,
        risk_price=_risk_price(risk_ref, buffer_pct=_as_float(dict(config or {}).get("risk_buffer_pct"), 0.003)),
        support_reference=_support_reference(bundle.layers, latest),
        l2_direction=profile.l2_dir,
        l1_structure="first_center_third_sell_setup" if is_setup_stage else "first_center_third_sell",
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=signal_bucket,
        scope="current_l2_enter" if signal_bucket == "enter" else "current_l2_watch",
        reason=(
            "L2向下，L1第一个中枢向下离开后反抽形成三卖，L0进入观察"
            if is_setup_stage
            else "L2向下，L1第一个中枢三卖，L0进入观察或确认"
        ),
        evidence={
            "profile": profile.to_dict(),
            "trigger": trigger.to_dict(),
        },
    )


def _center_upper_edge_candidate_from_l1_profile(
    *,
    symbol: str,
    name: str,
    bundle: SellLayerBundle,
    config: Mapping[str, Any] | None,
) -> SellPointCandidate | None:
    context = build_signal_context(
        symbol=symbol,
        base_level=bundle.base_level,
        layers=bundle.layers,
        groups_by_level=bundle.groups_by_level,
        zs_by_level=bundle.zs_by_level,
        klines=bundle.klines,
        meta=bundle.meta,
    )
    profile = build_l1_path_profile(context)
    if profile.expected_side != "sell" or profile.expected_bsp_type != "center_upper_edge_sell":
        return None
    if profile.l2_dir != "down":
        return None
    if profile.current_phase != "inside_center" or not profile.centers:
        return None
    if profile.l1_current_dir != "up":
        return None
    if profile.watch_l1_segment_idx is None:
        return None
    latest_center = profile.centers[-1]
    if _as_int(profile.watch_l1_segment_idx) <= _as_int(latest_center.start_segment_idx) + 2:
        return None

    setup = _build_setup(
        side="sell",
        setup_type="center_upper_edge_sell",
        status=profile.status,
        watch_segment_idx=profile.watch_l1_segment_idx,
        evidence=profile.to_dict(),
    )
    trigger = build_l0_timing_trigger(context=context, setup=setup, config=config)
    if not _l0_trigger_ok(trigger.status, config):
        return None
    if trigger.status == "watching" and not _l0_brewing_ok(trigger.evidence, config):
        return None
    if not _fresh_anchor_ok(anchor_time=trigger.anchor_time, klines=bundle.klines, config=config):
        return None

    center = latest_center
    latest = _latest_price(bundle.klines, bundle.layers)
    if not _latest_anchor_distance_ok(latest=latest, anchor=trigger.anchor_price, config=config):
        return None
    exit_low, exit_high = _exit_zone(trigger.anchor_price, buffer_pct=_as_float(dict(config or {}).get("exit_buffer_pct"), 0.005))
    risk_ref = max(float(trigger.anchor_price), float(center.core_high))
    entry_decision = _entry_decision(trigger)
    signal_bucket = signal_bucket_from_entry_action(entry_decision.get("action"))
    return SellPointCandidate(
        symbol=symbol,
        name=name,
        sell_type=SELL_TYPE_CENTER_UPPER_EDGE_SELL,
        priority=SELL_TYPE_PRIORITY[SELL_TYPE_CENTER_UPPER_EDGE_SELL],
        status=trigger.status,
        anchor_time=trigger.anchor_time,
        anchor_price=trigger.anchor_price,
        latest_price=latest,
        exit_zone_low=exit_low,
        exit_zone_high=exit_high,
        risk_price=_risk_price(risk_ref, buffer_pct=_as_float(dict(config or {}).get("risk_buffer_pct"), 0.003)),
        support_reference=float(center.core_low),
        l2_direction=profile.l2_dir,
        l1_structure="center_upper_edge_sell",
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=signal_bucket,
        scope="current_l2_enter" if signal_bucket == "enter" else "current_l2_watch",
        reason="L1在中枢内部靠近上沿，L0出现区间套高抛信号",
        evidence={"profile": profile.to_dict(), "trigger": trigger.to_dict()},
    )


def _effective_l2_segments(layers: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in layers.get("L2") or []
        if segment_net_direction(item) in {"up", "down"}
    ]


def _cross_l2_sell_candidate(
    *,
    symbol: str,
    name: str,
    bundle: SellLayerBundle,
    config: Mapping[str, Any] | None,
) -> SellPointCandidate | None:
    l2_segments = _effective_l2_segments(bundle.layers)
    if len(l2_segments) < 2:
        return None
    prev_l2 = l2_segments[-2]
    current_l2 = l2_segments[-1]
    if segment_net_direction(prev_l2) != "down" or segment_net_direction(current_l2) != "up":
        return None

    all_l1 = bundle.layers.get("L1") or []
    prev_l1 = find_child_segments_by_time(parent_segment=prev_l2, child_segments=all_l1)
    current_l1 = find_child_segments_by_time(parent_segment=current_l2, child_segments=all_l1)
    if not prev_l1 or not current_l1:
        return None
    if detect_l1_centers(current_l1, parent_l2_dir=segment_net_direction(current_l2)):
        return None
    prev_centers = detect_l1_centers(prev_l1, parent_l2_dir=segment_net_direction(prev_l2))
    if not prev_centers:
        return None
    watch = _latest_effective_l1_segment(current_l1)
    if watch is None or segment_net_direction(watch) != "up":
        return None

    center = prev_centers[-1]
    watch_low, watch_high = _segment_low_high(watch)
    setup_type = ""
    sell_type = ""
    l1_structure = ""
    reason = ""
    if watch_high < float(center.core_low):
        setup_type = "cross_l2_third_sell"
        sell_type = SELL_TYPE_CROSS_L2_THIRD_SELL
        l1_structure = "cross_l2_third_sell"
        reason = "当前L2无L1中枢，反抽不进前一L2内L1中枢下沿，形成跨L2三卖"
    else:
        width = max(float(center.core_high) - float(center.core_low), 1e-9)
        upper_edge = float(center.core_high) - width * _center_edge_zone_pct(config)
        if watch_low >= float(center.core_low) and watch_high <= float(center.core_high) and _as_float(watch.get("p2")) >= upper_edge:
            setup_type = "cross_l2_center_upper_edge_sell"
            sell_type = SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL
            l1_structure = "cross_l2_center_upper_edge_sell"
            reason = "当前L2无L1中枢，反弹仍在前一L2内L1中枢上沿区域，形成跨L2中枢震荡卖点"
    if not sell_type:
        return None

    context = build_signal_context(
        symbol=symbol,
        base_level=bundle.base_level,
        layers=bundle.layers,
        groups_by_level=bundle.groups_by_level,
        zs_by_level=bundle.zs_by_level,
        klines=bundle.klines,
        meta=bundle.meta,
    )
    setup = _build_setup(
        side="sell",
        setup_type=setup_type,
        status="candidate",
        watch_segment_idx=_as_int(watch.get("idx")),
        evidence={
            "cross_l2": True,
            "prev_l2": dict(prev_l2),
            "current_l2": dict(current_l2),
            "reference_center": center.to_dict(),
            "watch_l1_segment": dict(watch),
        },
    )
    trigger = build_l0_timing_trigger(context=context, setup=setup, config=config)
    if not _l0_trigger_ok(trigger.status, config):
        return None
    if trigger.status == "watching" and not _l0_brewing_ok(trigger.evidence, config):
        return None
    if not _fresh_anchor_ok(anchor_time=trigger.anchor_time, klines=bundle.klines, config=config):
        return None
    latest = _latest_price(bundle.klines, bundle.layers)
    if not _latest_anchor_distance_ok(latest=latest, anchor=trigger.anchor_price, config=config):
        return None

    exit_low, exit_high = _exit_zone(trigger.anchor_price, buffer_pct=_as_float(dict(config or {}).get("exit_buffer_pct"), 0.005))
    risk_ref = max(float(trigger.anchor_price), float(center.core_high))
    entry_decision = _entry_decision(trigger)
    signal_bucket = signal_bucket_from_entry_action(entry_decision.get("action"))
    return SellPointCandidate(
        symbol=symbol,
        name=name,
        sell_type=sell_type,
        priority=SELL_TYPE_PRIORITY[sell_type],
        status=trigger.status,
        anchor_time=trigger.anchor_time,
        anchor_price=trigger.anchor_price,
        latest_price=latest,
        exit_zone_low=exit_low,
        exit_zone_high=exit_high,
        risk_price=_risk_price(risk_ref, buffer_pct=_as_float(dict(config or {}).get("risk_buffer_pct"), 0.003)),
        support_reference=float(center.core_low),
        l2_direction=segment_net_direction(prev_l2),
        l1_structure=l1_structure,
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=signal_bucket,
        scope="current_l2_enter" if signal_bucket == "enter" else "current_l2_watch",
        reason=reason,
        evidence={
            "cross_l2": True,
            "prev_l2": dict(prev_l2),
            "current_l2": dict(current_l2),
            "reference_center": center.to_dict(),
            "watch_l1_segment": dict(watch),
            "trigger": trigger.to_dict(),
        },
    )


def _candidate_from_bsp_event(
    *,
    symbol: str,
    name: str,
    bundle: SellLayerBundle,
    event: Mapping[str, Any],
    sell_type: str,
    config: Mapping[str, Any] | None,
) -> SellPointCandidate | None:
    segment_idx = _as_int(event.get("segment_idx"))
    if str(event.get("side")) == "sell" and not _sell_l1_segment_direction_ok(bundle.layers, segment_idx):
        return None
    context = build_signal_context(
        symbol=symbol,
        base_level=bundle.base_level,
        layers=bundle.layers,
        groups_by_level=bundle.groups_by_level,
        zs_by_level=bundle.zs_by_level,
        klines=bundle.klines,
        meta=bundle.meta,
    )
    setup = _build_setup(
        side="sell",
        setup_type=str(event.get("bsp_type") or sell_type.lower()),
        status="candidate",
        watch_segment_idx=segment_idx,
        evidence=dict(event),
    )
    trigger = build_l0_timing_trigger(context=context, setup=setup, config=config)
    if not _l0_trigger_ok(trigger.status, config):
        return None
    if trigger.status == "watching" and not _l0_brewing_ok(trigger.evidence, config):
        return None
    if not _fresh_anchor_ok(
        anchor_time=trigger.anchor_time or event.get("event_time"),
        klines=bundle.klines,
        config=config,
    ):
        return None
    latest = _latest_price(bundle.klines, bundle.layers)
    anchor = _as_float(event.get("event_price"), trigger.anchor_price)
    active_anchor = trigger.anchor_price or anchor
    if not _latest_anchor_distance_ok(latest=latest, anchor=active_anchor, config=config):
        return None
    exit_low, exit_high = _exit_zone(active_anchor, buffer_pct=_as_float(dict(config or {}).get("exit_buffer_pct"), 0.005))
    entry_decision = _entry_decision(trigger)
    signal_bucket = signal_bucket_from_entry_action(entry_decision.get("action"))
    return SellPointCandidate(
        symbol=symbol,
        name=name,
        sell_type=sell_type,
        priority=SELL_TYPE_PRIORITY[sell_type],
        status=trigger.status,
        anchor_time=trigger.anchor_time or str(event.get("event_time") or ""),
        anchor_price=active_anchor,
        latest_price=latest,
        exit_zone_low=exit_low,
        exit_zone_high=exit_high,
        risk_price=_risk_price(active_anchor, buffer_pct=_as_float(dict(config or {}).get("risk_buffer_pct"), 0.003)),
        support_reference=_support_reference(bundle.layers, latest),
        l2_direction=str(event.get("l2_dir") or ""),
        l1_structure=str(event.get("bsp_type") or sell_type.lower()),
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=signal_bucket,
        scope="current_l2_enter" if signal_bucket == "enter" else "recent_l2_watch",
        reason="L1出现卖点结构，L0进入观察或确认",
        evidence={
            "event": dict(event),
            "trigger": trigger.to_dict(),
        },
    )


def evaluate_sell_points(
    *,
    symbol: str,
    name: str = "",
    layers: Mapping[str, Sequence[Mapping[str, Any]]],
    klines: Sequence[Mapping[str, Any]] | None = None,
    base_level: str = "5M",
    groups_by_level: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    zs_by_level: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    meta: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
) -> list[SellPointCandidate]:
    bundle = SellLayerBundle(
        symbol=str(symbol),
        base_level=str(base_level).upper(),
        layers={str(level).upper(): [dict(item) for item in rows] for level, rows in dict(layers).items()},
        klines=[dict(item) for item in list(klines or [])],
        groups_by_level={
            str(level).upper(): [dict(item) for item in rows]
            for level, rows in dict(groups_by_level or {}).items()
        },
        zs_by_level={
            str(level).upper(): [dict(item) for item in rows]
            for level, rows in dict(zs_by_level or {}).items()
        },
        meta=dict(meta or {}),
    )
    candidates: list[SellPointCandidate] = []
    third_sell = _candidate_from_l1_profile(
        symbol=symbol,
        name=name,
        bundle=bundle,
        config=config,
    )
    if third_sell is not None:
        candidates.append(third_sell)
    center_sell = _center_upper_edge_candidate_from_l1_profile(
        symbol=symbol,
        name=name,
        bundle=bundle,
        config=config,
    )
    if center_sell is not None:
        candidates.append(center_sell)
    cross_l2_sell = _cross_l2_sell_candidate(
        symbol=symbol,
        name=name,
        bundle=bundle,
        config=config,
    )
    if cross_l2_sell is not None:
        candidates.append(cross_l2_sell)

    l2_segments = _effective_l2_segments(bundle.layers)
    current_l2 = last_effective_segment(l2_segments)
    if current_l2 is None:
        return candidates
    conf = dict(config or {})
    recent_l2_watch_count = max(1, int(conf.get("recent_l2_watch_count", 2)))
    current_l2_idx = _as_int(current_l2.get("idx"))
    recent_l2_segments = l2_segments[-recent_l2_watch_count:]

    for l2_parent in recent_l2_segments:
        parent_l2_idx = _as_int(l2_parent.get("idx"))
        is_current_l2 = parent_l2_idx == current_l2_idx
        l1_children = find_child_segments_by_time(
            parent_segment=l2_parent,
            child_segments=bundle.layers.get("L1") or [],
        )
        if len(l1_children) < 3:
            continue
        macd_area_by_idx = _l1_macd_area_by_idx(
            l1_segments=l1_children,
            klines=bundle.klines,
            config=config,
        )
        l0_segments = list(bundle.layers.get("L0") or [])
        l0_macd_by_idx = _l0_macd_for_segments(l0_segments, bundle.klines)
        history = scan_l1_bsp_history_for_parent(
            parent_segment=l2_parent,
            child_segments=l1_children,
            macd_area_by_l1_idx=macd_area_by_idx,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
        )
        for event in history.to_dict().get("events", []):
            if str(event.get("side")) != "sell":
                continue
            mapped_type = sell_type_from_bsp_type(event.get("bsp_type"))
            if not mapped_type or mapped_type == SELL_TYPE_FIRST_CENTER_THIRD_SELL:
                continue
            candidate = _candidate_from_bsp_event(
                symbol=symbol,
                name=name,
                bundle=bundle,
                event=event,
                sell_type=mapped_type,
                config=config,
            )
            if candidate is None:
                continue
            raw_bucket = signal_bucket_from_entry_action(candidate.entry_action)
            if is_current_l2 and raw_bucket == "enter":
                candidate.signal_bucket = "enter"
                candidate.scope = "current_l2_enter"
                candidates.append(candidate)
            elif raw_bucket != "enter":
                candidate.signal_bucket = "watch"
                candidate.scope = "recent_l2_watch"
                candidates.append(candidate)

    dedup: dict[tuple[str, str, int, str], SellPointCandidate] = {}
    for item in candidates:
        key = (item.sell_type, item.anchor_time, int(item.priority), str(item.signal_bucket))
        existing = dedup.get(key)
        if existing is None or (existing.signal_bucket != "enter" and item.signal_bucket == "enter"):
            dedup[key] = item
    return sorted(dedup.values(), key=lambda item: (item.signal_bucket != "enter", item.priority, item.anchor_time))


def l2_direction_from_layers(layers: Mapping[str, Sequence[Mapping[str, Any]]]) -> str:
    segment = last_effective_segment(layers.get("L2") or [])
    return segment_net_direction(segment) if segment is not None else "flat"
