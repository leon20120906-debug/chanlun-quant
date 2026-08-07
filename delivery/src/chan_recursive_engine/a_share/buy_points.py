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

from .bsp_flow import build_stock_bsp_flow_payload, compact_stock_bsp_flow
from .bsp_rules import (
    bsp_type_from_buy_type,
    buy_type_from_bsp_type,
    entry_label_from_action,
    signal_bucket_from_entry_action,
)
from .models import (
    BUY_TYPE_CENTER_LOWER_EDGE_BUY,
    BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY,
    BUY_TYPE_CROSS_L2_THIRD_BUY,
    BUY_TYPE_FIRST_BUY,
    BUY_TYPE_FIRST_CENTER_THIRD_BUY,
    BUY_TYPE_PRIORITY,
    BUY_TYPE_SECOND_BUY,
    BuyPointCandidate,
)


@dataclass
class LayerBundle:
    symbol: str
    base_level: str
    layers: dict[str, list[dict[str, Any]]]
    klines: list[dict[str, Any]]
    groups_by_level: dict[str, list[dict[str, Any]]] | None = None
    zs_by_level: dict[str, list[dict[str, Any]]] | None = None
    meta: dict[str, Any] | None = None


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


def _buy_l1_segment_direction_ok(layers: Mapping[str, Sequence[Mapping[str, Any]]], segment_idx: Any) -> bool:
    return _segment_direction_by_idx(layers.get("L1") or [], segment_idx) == "down"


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


def _target_reference(layers: Mapping[str, Sequence[Mapping[str, Any]]], fallback: float) -> float:
    highs: list[float] = []
    for raw in list(layers.get("L1") or [])[-6:]:
        low, high = _segment_low_high(raw)
        _ = low
        highs.append(high)
    return max(highs, default=float(fallback))


def _entry_zone(anchor_price: float, *, buffer_pct: float) -> tuple[float, float]:
    price = float(anchor_price)
    width = abs(price) * max(0.0, float(buffer_pct))
    return price - width, price + width


def _invalid_price(reference: float, *, buffer_pct: float) -> float:
    return float(reference) * (1.0 - max(0.0, float(buffer_pct)))


def _build_setup(*, side: str, setup_type: str, status: str, watch_segment_idx: int, evidence: Mapping[str, Any]) -> TradeSetup:
    return TradeSetup(
        level="L1",
        side=str(side),
        setup_type=str(setup_type),
        status=str(status),
        parent_bias="long" if side == "buy" else "short",
        watch_segment_idx=int(watch_segment_idx),
        rule_id="a_share_buy_point",
        reason=str(evidence.get("reason") or "a_share_buy_point"),
        evidence=dict(evidence),
    )


def _l0_macd_for_segments(
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
) -> dict[int, dict[str, Any]]:
    if not l0_segments or not klines:
        return {}
    metrics = map_macd_to_l0_segments(segments=l0_segments, klines=klines)
    return {int(item.segment_idx): item.to_dict() for item in metrics}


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




def _effective_l2_segments(layers: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in layers.get("L2") or []
        if segment_net_direction(item) in {"up", "down"}
    ]


def _center_edge_zone_pct(config: Mapping[str, Any] | None) -> float:
    return max(0.05, min(0.8, _as_float(dict(config or {}).get("center_edge_zone_pct"), 0.35)))


def _latest_effective_l1_segment(segments: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    return last_effective_segment([dict(item) for item in segments])


def _candidate_watch_l1_segment_idx(candidate: BuyPointCandidate) -> int:
    evidence = dict(candidate.evidence or {})
    event = dict(evidence.get("event") or {})
    if event.get("segment_idx") is not None:
        return _as_int(event.get("segment_idx"))
    profile = dict(evidence.get("profile") or {})
    if profile.get("watch_l1_segment_idx") is not None:
        return _as_int(profile.get("watch_l1_segment_idx"))
    trigger = dict(evidence.get("trigger") or {})
    if trigger.get("parent_l1_segment_idx") is not None:
        return _as_int(trigger.get("parent_l1_segment_idx"))
    return 0


def _compact_l0_event_analysis(event: Mapping[str, Any]) -> dict[str, Any]:
    item = dict(event)
    keys = [
        "event_type",
        "event_side",
        "l1_segment_idx",
        "l1_segment_name",
        "entry_action",
        "confirmation_action",
        "confirmation_time",
        "confirmation_price",
        "anchor_l0_segment_idx",
        "anchor_l0_segment_name",
        "anchor_time",
        "anchor_price",
        "internal_end_ready",
        "internal_end_time",
        "internal_end_price",
        "internal_end_l0_segment_idx",
        "internal_probe_ready",
        "internal_probe_time",
        "internal_probe_price",
        "has_turning_probe",
        "macd_ready",
        "macd_area_ready",
        "price_extreme_ready",
        "l0_segment_indices",
    ]
    return {key: item.get(key) for key in keys if key in item}


def _l0_confirmation_from_flow(event: Mapping[str, Any], fallback: str) -> str:
    if bool(event.get("internal_end_ready")):
        return "l0_internal_end_confirmed"
    if bool(event.get("macd_ready")):
        return "l0_first_class_confirmed"
    return str(fallback)


def _find_flow_event_for_candidate(
    *,
    candidate: BuyPointCandidate,
    flow: Mapping[str, Any],
) -> dict[str, Any]:
    target_type = bsp_type_from_buy_type(candidate.buy_type)
    target_l2_idx = int(candidate.parent_l2_idx or 0)
    target_l1_idx = _candidate_watch_l1_segment_idx(candidate)
    evidence = dict(candidate.evidence or {})
    raw_event = dict(evidence.get("event") or {})
    raw_trigger = dict(evidence.get("trigger") or {})
    target_event_dt = (
        _parse_dt(raw_event.get("event_time"))
        or _parse_dt(raw_trigger.get("anchor_time"))
        or _parse_dt(candidate.anchor_time)
    )
    matches: list[dict[str, Any]] = []
    for raw_case in flow.get("cases") or []:
        case = dict(raw_case)
        parent_l2 = dict(case.get("parent_l2") or {})
        parent_l2_idx = _as_int(parent_l2.get("idx"))
        if target_l2_idx and parent_l2_idx and parent_l2_idx != target_l2_idx:
            continue
        for raw_event in case.get("l0_event_analysis") or []:
            event = dict(raw_event)
            if str(event.get("event_side") or "") != "buy":
                continue
            if target_type and str(event.get("event_type") or "") != target_type:
                continue
            if target_l1_idx and _as_int(event.get("l1_segment_idx")) != target_l1_idx:
                continue
            if target_event_dt is not None:
                event_dt = _parse_dt(event.get("event_time") or event.get("confirmation_time"))
                if event_dt != target_event_dt:
                    continue
            event["_parent_l2_idx"] = parent_l2_idx
            matches.append(event)
    rank = {"enter": 0, "prepare": 1, "wait": 2}
    matches.sort(key=lambda item: rank.get(str(item.get("entry_action") or ""), 9))
    return matches[0] if matches else {}


def _apply_stock_bsp_flow_to_candidates(
    *,
    candidates: Sequence[BuyPointCandidate],
    symbol: str,
    base_level: str,
    layers: Mapping[str, Sequence[Mapping[str, Any]]],
    klines: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any] | None,
) -> list[BuyPointCandidate]:
    rows = [BuyPointCandidate.from_mapping(item.to_dict()) for item in candidates]
    if not rows:
        return rows
    conf = dict(config or {})
    try:
        flow = build_stock_bsp_flow_payload(
            symbol=symbol,
            base_level=base_level,
            layers=layers,
            klines=klines,
            recent_l2_case_count=max(1, int(conf.get("recent_l2_watch_count", 2))),
            internal_probe_recent_l2_count=max(1, int(conf.get("internal_probe_recent_l2_count", 5))),
        )
        compact_flow = compact_stock_bsp_flow(flow)
    except Exception as exc:
        for candidate in rows:
            evidence = dict(candidate.evidence or {})
            evidence["stock_bsp_flow_error"] = str(exc)
            candidate.evidence = evidence
        return rows
    for candidate in rows:
        matched = _find_flow_event_for_candidate(candidate=candidate, flow=flow)
        evidence = dict(candidate.evidence or {})
        evidence["stock_bsp_flow"] = compact_flow
        if matched:
            evidence["stock_l0_event_analysis"] = _compact_l0_event_analysis(matched)
            if bool(matched.get("internal_end_ready")):
                action = str(matched.get("entry_action") or candidate.entry_action or "")
                if action in {"enter", "prepare", "wait"}:
                    candidate.entry_action = action
                    candidate.entry_label = entry_label_from_action(action)
                    candidate.signal_bucket = signal_bucket_from_entry_action(action)
                    if action == "enter":
                        candidate.scope = "current_l2_enter"
                        candidate.status = "triggered"
                    elif not candidate.scope:
                        candidate.scope = "recent_l2_watch"
                anchor_time = str(matched.get("confirmation_time") or matched.get("anchor_time") or "")
                anchor_price = _as_float(matched.get("confirmation_price") or matched.get("anchor_price"), 0.0)
                if anchor_time:
                    candidate.anchor_time = anchor_time
                if anchor_price > 0.0:
                    candidate.anchor_price = anchor_price
                candidate.l0_confirmation = _l0_confirmation_from_flow(matched, candidate.l0_confirmation)
            parent_l2_idx = _as_int(matched.get("_parent_l2_idx"))
            if parent_l2_idx:
                candidate.parent_l2_idx = parent_l2_idx
        candidate.evidence = evidence
    return rows


def _candidate_from_l1_profile(
    *,
    symbol: str,
    name: str,
    bundle: LayerBundle,
    config: Mapping[str, Any] | None,
) -> BuyPointCandidate | None:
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
    if profile.expected_side != "buy":
        return None
    if profile.expected_bsp_type != "third_buy":
        return None
    if profile.center_count != 1:
        return None
    if profile.l2_dir != "up":
        return None
    if profile.current_phase != "pullback_after_up_leave":
        return None
    if profile.l1_current_dir != "down":
        return None
    if profile.watch_l1_segment_idx is None:
        return None
    if not _buy_l1_segment_direction_ok(bundle.layers, profile.watch_l1_segment_idx):
        return None

    setup = _build_setup(
        side="buy",
        setup_type="third_buy",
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
    entry_low, entry_high = _entry_zone(trigger.anchor_price, buffer_pct=_as_float(dict(config or {}).get("entry_buffer_pct"), 0.005))
    invalid_ref_candidates = [float(trigger.anchor_price), float(center.core_high)]
    if latest > 0.0:
        invalid_ref_candidates.append(float(latest) * 0.995)
    invalid_ref = min(invalid_ref_candidates)
    is_setup_stage = trigger.status == "watching"
    entry_decision = _entry_decision(trigger)
    signal_bucket = signal_bucket_from_entry_action(entry_decision.get("action"))
    return BuyPointCandidate(
        symbol=symbol,
        name=name,
        buy_type=BUY_TYPE_FIRST_CENTER_THIRD_BUY,
        priority=BUY_TYPE_PRIORITY[BUY_TYPE_FIRST_CENTER_THIRD_BUY],
        status=trigger.status,
        anchor_time=trigger.anchor_time,
        anchor_price=trigger.anchor_price,
        latest_price=latest,
        entry_zone_low=entry_low,
        entry_zone_high=entry_high,
        invalid_price=_invalid_price(invalid_ref, buffer_pct=_as_float(dict(config or {}).get("invalid_buffer_pct"), 0.003)),
        target_reference=_target_reference(bundle.layers, latest),
        l2_direction=profile.l2_dir,
        l1_structure="first_center_third_buy_setup" if is_setup_stage else "first_center_third_buy",
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=signal_bucket,
        scope="current_l2_enter" if signal_bucket == "enter" else "current_l2_watch",
        parent_l2_idx=_as_int(profile.parent_l2_segment_idx),
        reason=(
            "L2向上，L1第一个中枢向上离开，三买回抽酝酿，L0进入观察"
            if is_setup_stage
            else "L2向上，L1第一个中枢三买，L0进入观察或确认"
        ),
        evidence={
            "profile": profile.to_dict(),
            "trigger": trigger.to_dict(),
        },
    )


def _center_lower_edge_candidate_from_l1_profile(
    *,
    symbol: str,
    name: str,
    bundle: LayerBundle,
    config: Mapping[str, Any] | None,
) -> BuyPointCandidate | None:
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
    if profile.expected_side != "buy" or profile.expected_bsp_type != "center_lower_edge_buy":
        return None
    if profile.l2_dir != "up":
        return None
    if profile.current_phase != "inside_center" or not profile.centers:
        return None
    if profile.l1_current_dir != "down":
        return None
    if profile.watch_l1_segment_idx is None:
        return None
    latest_center = profile.centers[-1]
    if _as_int(profile.watch_l1_segment_idx) <= _as_int(latest_center.start_segment_idx) + 2:
        return None

    setup = _build_setup(
        side="buy",
        setup_type="center_lower_edge_buy",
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
    entry_low, entry_high = _entry_zone(trigger.anchor_price, buffer_pct=_as_float(dict(config or {}).get("entry_buffer_pct"), 0.005))
    invalid_ref = min(float(trigger.anchor_price), float(center.core_low))
    entry_decision = _entry_decision(trigger)
    signal_bucket = signal_bucket_from_entry_action(entry_decision.get("action"))
    return BuyPointCandidate(
        symbol=symbol,
        name=name,
        buy_type=BUY_TYPE_CENTER_LOWER_EDGE_BUY,
        priority=BUY_TYPE_PRIORITY[BUY_TYPE_CENTER_LOWER_EDGE_BUY],
        status=trigger.status,
        anchor_time=trigger.anchor_time,
        anchor_price=trigger.anchor_price,
        latest_price=latest,
        entry_zone_low=entry_low,
        entry_zone_high=entry_high,
        invalid_price=_invalid_price(invalid_ref, buffer_pct=_as_float(dict(config or {}).get("invalid_buffer_pct"), 0.003)),
        target_reference=float(center.core_high),
        l2_direction=profile.l2_dir,
        l1_structure="center_lower_edge_buy",
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=signal_bucket,
        scope="current_l2_enter" if signal_bucket == "enter" else "current_l2_watch",
        parent_l2_idx=_as_int(profile.parent_l2_segment_idx),
        reason="L1在中枢内部靠近下沿，L0出现区间套低吸信号",
        evidence={"profile": profile.to_dict(), "trigger": trigger.to_dict()},
    )


def _cross_l2_buy_candidate(
    *,
    symbol: str,
    name: str,
    bundle: LayerBundle,
    config: Mapping[str, Any] | None,
) -> BuyPointCandidate | None:
    l2_segments = _effective_l2_segments(bundle.layers)
    if len(l2_segments) < 2:
        return None
    prev_l2 = l2_segments[-2]
    current_l2 = l2_segments[-1]
    if segment_net_direction(prev_l2) != "up" or segment_net_direction(current_l2) != "down":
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
    if watch is None or segment_net_direction(watch) != "down":
        return None

    center = prev_centers[-1]
    watch_low, watch_high = _segment_low_high(watch)
    setup_type = ""
    buy_type = ""
    l1_structure = ""
    reason = ""
    if watch_low > float(center.core_high):
        setup_type = "cross_l2_third_buy"
        buy_type = BUY_TYPE_CROSS_L2_THIRD_BUY
        l1_structure = "cross_l2_third_buy"
        reason = "当前L2无L1中枢，回抽不进前一L2内L1中枢上沿，形成跨L2三买"
    else:
        width = max(float(center.core_high) - float(center.core_low), 1e-9)
        lower_edge = float(center.core_low) + width * _center_edge_zone_pct(config)
        if watch_low >= float(center.core_low) and watch_high <= float(center.core_high) and _as_float(watch.get("p2")) <= lower_edge:
            setup_type = "cross_l2_center_lower_edge_buy"
            buy_type = BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY
            l1_structure = "cross_l2_center_lower_edge_buy"
            reason = "当前L2无L1中枢，回落仍在前一L2内L1中枢下沿区域，形成跨L2中枢震荡买点"
    if not buy_type:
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
        side="buy",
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

    entry_low, entry_high = _entry_zone(trigger.anchor_price, buffer_pct=_as_float(dict(config or {}).get("entry_buffer_pct"), 0.005))
    invalid_ref = min(float(trigger.anchor_price), float(center.core_low))
    entry_decision = _entry_decision(trigger)
    signal_bucket = signal_bucket_from_entry_action(entry_decision.get("action"))
    return BuyPointCandidate(
        symbol=symbol,
        name=name,
        buy_type=buy_type,
        priority=BUY_TYPE_PRIORITY[buy_type],
        status=trigger.status,
        anchor_time=trigger.anchor_time,
        anchor_price=trigger.anchor_price,
        latest_price=latest,
        entry_zone_low=entry_low,
        entry_zone_high=entry_high,
        invalid_price=_invalid_price(invalid_ref, buffer_pct=_as_float(dict(config or {}).get("invalid_buffer_pct"), 0.003)),
        target_reference=float(center.core_high),
        l2_direction=segment_net_direction(prev_l2),
        l1_structure=l1_structure,
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=signal_bucket,
        scope="current_l2_enter" if signal_bucket == "enter" else "current_l2_watch",
        parent_l2_idx=_as_int(current_l2.get("idx")),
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
    bundle: LayerBundle,
    event: Mapping[str, Any],
    buy_type: str,
    config: Mapping[str, Any] | None,
    signal_bucket: str | None = None,
    scope: str = "",
) -> BuyPointCandidate | None:
    context = build_signal_context(
        symbol=symbol,
        base_level=bundle.base_level,
        layers=bundle.layers,
        groups_by_level=bundle.groups_by_level,
        zs_by_level=bundle.zs_by_level,
        klines=bundle.klines,
        meta=bundle.meta,
    )
    segment_idx = _as_int(event.get("segment_idx"))
    if str(event.get("side")) == "buy" and not _buy_l1_segment_direction_ok(bundle.layers, segment_idx):
        return None
    setup = _build_setup(
        side="buy",
        setup_type=str(event.get("bsp_type") or buy_type.lower()),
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
    entry_low, entry_high = _entry_zone(active_anchor, buffer_pct=_as_float(dict(config or {}).get("entry_buffer_pct"), 0.005))
    entry_decision = _entry_decision(trigger)
    resolved_bucket = str(signal_bucket or signal_bucket_from_entry_action(entry_decision.get("action")))
    return BuyPointCandidate(
        symbol=symbol,
        name=name,
        buy_type=buy_type,
        priority=BUY_TYPE_PRIORITY[buy_type],
        status=trigger.status,
        anchor_time=trigger.anchor_time or str(event.get("event_time") or ""),
        anchor_price=active_anchor,
        latest_price=latest,
        entry_zone_low=entry_low,
        entry_zone_high=entry_high,
        invalid_price=_invalid_price(anchor, buffer_pct=_as_float(dict(config or {}).get("invalid_buffer_pct"), 0.003)),
        target_reference=_target_reference(bundle.layers, latest),
        l2_direction=str(event.get("l2_dir") or ""),
        l1_structure=str(event.get("bsp_type") or buy_type.lower()),
        l0_confirmation=trigger.trigger_type,
        entry_action=str(entry_decision.get("action") or ""),
        entry_label=str(entry_decision.get("label") or entry_label_from_action(entry_decision.get("action"))),
        signal_bucket=resolved_bucket,
        scope=str(scope or ("current_l2_enter" if resolved_bucket == "enter" else "recent_l2_watch")),
        parent_l2_idx=_as_int(event.get("parent_l2_segment_idx")),
        reason="L1出现买点结构，L0完成买点确认",
        evidence={
            "event": dict(event),
            "trigger": trigger.to_dict(),
        },
    )


def evaluate_buy_points(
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
) -> list[BuyPointCandidate]:
    bundle = LayerBundle(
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
    candidates: list[BuyPointCandidate] = []
    third_buy = _candidate_from_l1_profile(
        symbol=symbol,
        name=name,
        bundle=bundle,
        config=config,
    )
    if third_buy is not None:
        candidates.append(third_buy)
    center_buy = _center_lower_edge_candidate_from_l1_profile(
        symbol=symbol,
        name=name,
        bundle=bundle,
        config=config,
    )
    if center_buy is not None:
        candidates.append(center_buy)
    cross_l2_buy = _cross_l2_buy_candidate(
        symbol=symbol,
        name=name,
        bundle=bundle,
        config=config,
    )
    if cross_l2_buy is not None:
        candidates.append(cross_l2_buy)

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
        history = scan_l1_bsp_history_for_parent(
            parent_segment=l2_parent,
            child_segments=l1_children,
            macd_area_by_l1_idx=macd_area_by_idx,
            l0_segments=list(bundle.layers.get("L0") or []),
            l0_macd_by_idx=_l0_macd_for_segments(list(bundle.layers.get("L0") or []), bundle.klines),
        )
        for event in history.to_dict().get("events", []):
            if str(event.get("side")) != "buy":
                continue
            mapped_type = buy_type_from_bsp_type(event.get("bsp_type"))
            if not mapped_type:
                continue
            raw_candidate = _candidate_from_bsp_event(
                symbol=symbol,
                name=name,
                bundle=bundle,
                event=event,
                buy_type=mapped_type,
                config=config,
            )
            if raw_candidate is None:
                continue
            raw_bucket = signal_bucket_from_entry_action(raw_candidate.entry_action)
            if raw_bucket == "enter":
                raw_candidate.signal_bucket = "enter"
                raw_candidate.scope = "current_l2_enter" if is_current_l2 else "recent_l2_enter"
                candidates.append(raw_candidate)
            else:
                raw_candidate.signal_bucket = "watch"
                raw_candidate.scope = "recent_l2_watch"
                candidates.append(raw_candidate)

    dedup: dict[tuple[str, str, int, str], BuyPointCandidate] = {}
    for item in candidates:
        key = (item.buy_type, item.anchor_time, int(item.priority), str(item.signal_bucket))
        existing = dedup.get(key)
        if existing is None or (existing.signal_bucket != "enter" and item.signal_bucket == "enter"):
            dedup[key] = item
    enriched = _apply_stock_bsp_flow_to_candidates(
        candidates=list(dedup.values()),
        symbol=symbol,
        base_level=base_level,
        layers=bundle.layers,
        klines=bundle.klines,
        config=config,
    )
    return sorted(enriched, key=lambda item: (item.signal_bucket != "enter", item.priority, item.anchor_time))


def l2_direction_from_layers(layers: Mapping[str, Sequence[Mapping[str, Any]]]) -> str:
    from chan_recursive_engine.signals.hierarchy import _l2_center_direction
    return _l2_center_direction(layers.get("L2") or [])
