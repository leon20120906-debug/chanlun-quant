from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .bsp_interval_confirm import confirm_bsp_by_interval_nesting
from .context import SignalContext
from .hierarchy import find_child_segments_by_time, last_effective_segment, segment_net_direction
from .indicators.macd import compute_macd_rows
from .l0_internal_end_probe import find_l0_internal_end_probe
from .l0_internal_probe import find_l0_internal_probe
from .l0_macd_confirmation import build_l0_macd_confirmation_profile, map_macd_to_l0_segments
from .l0_profile import build_l0_path_profile_from_parent
from .models import TradeSetup, TradeTrigger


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


def _segment_idx(segment: Mapping[str, Any], *, fallback: int = 0) -> int:
    idx = _as_int(segment.get("idx"), 0)
    if idx:
        return idx
    match = re.search(r"(\d+)$", str(segment.get("name") or ""))
    if match:
        return int(match.group(1))
    return int(fallback)


def _side_direction(side: str) -> str:
    normalized = str(side or "").strip().lower()
    if normalized == "buy":
        return "up"
    if normalized == "sell":
        return "down"
    return "flat"


def _opposite_direction(direction: str) -> str:
    normalized = str(direction or "").strip().lower()
    if normalized == "up":
        return "down"
    if normalized == "down":
        return "up"
    return "flat"


def _macd_config(config: Mapping[str, Any] | None) -> tuple[int, int, int]:
    macd_conf = dict((config or {}).get("macd") or {})
    return (
        int(macd_conf.get("fast", 24)),
        int(macd_conf.get("slow", 52)),
        int(macd_conf.get("signal", 18)),
    )


def _first_class_min_center_count(config: Mapping[str, Any] | None) -> int:
    conf = dict(config or {})
    return int(conf.get("first_class_min_center_count", conf.get("l0_first_class_min_center_count", 0)) or 0)


def _effective_segments(segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in segments:
        segment = dict(raw)
        if segment_net_direction(segment) in {"up", "down"}:
            rows.append(segment)
    return rows


def _find_l1_segment_by_idx(
    *,
    context: SignalContext,
    segment_idx: int | None,
) -> dict[str, Any] | None:
    if segment_idx is None:
        return None
    for fallback, raw in enumerate(context.level("L1").segments):
        segment = dict(raw)
        if _segment_idx(segment, fallback=fallback) == int(segment_idx):
            return segment
    return None


def _resolve_internal_probe_event_time(*, setup: TradeSetup, l1_segment: Mapping[str, Any] | None) -> str:
    evidence = dict(setup.evidence or {})
    for key in ("event_time", "anchor_time"):
        value = str(evidence.get(key) or "")
        if value:
            return value
    nested_event = dict(evidence.get("event") or {})
    for key in ("event_time", "anchor_time"):
        value = str(nested_event.get(key) or "")
        if value:
            return value
    nested_profile = dict(evidence.get("profile") or {})
    for key in ("event_time", "anchor_time"):
        value = str(nested_profile.get(key) or "")
        if value:
            return value
    if l1_segment is not None:
        return str(l1_segment.get("t2") or l1_segment.get("t1") or "")
    return ""


@dataclass
class L0TimingProfile:
    parent_l1_segment_idx: int | None
    parent_l1_name: str
    setup_side: str
    setup_type: str
    expected_l0_turn_dir: str
    l0_path_dir: str
    l0_current_dir: str
    child_l0_segment_count: int
    has_counter_move: bool
    has_turning_probe: bool
    has_first_class_watch: bool
    center_count: int
    first_class_min_center_count: int
    same_direction_leg_count: int
    comparison_mode: str
    status: str
    anchor_segment_idx: int
    anchor_time: str
    anchor_price: float
    reason: str
    child_l0_segment_indices: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "parent_l1_segment_idx": self.parent_l1_segment_idx,
            "parent_l1_name": str(self.parent_l1_name),
            "setup_side": str(self.setup_side),
            "setup_type": str(self.setup_type),
            "expected_l0_turn_dir": str(self.expected_l0_turn_dir),
            "l0_path_dir": str(self.l0_path_dir),
            "l0_current_dir": str(self.l0_current_dir),
            "child_l0_segment_count": int(self.child_l0_segment_count),
            "has_counter_move": bool(self.has_counter_move),
            "has_turning_probe": bool(self.has_turning_probe),
            "has_first_class_watch": bool(self.has_first_class_watch),
            "center_count": int(self.center_count),
            "first_class_min_center_count": int(self.first_class_min_center_count),
            "same_direction_leg_count": int(self.same_direction_leg_count),
            "comparison_mode": str(self.comparison_mode),
            "status": str(self.status),
            "anchor_segment_idx": int(self.anchor_segment_idx),
            "anchor_time": str(self.anchor_time),
            "anchor_price": round(float(self.anchor_price), 8),
            "reason": str(self.reason),
            "child_l0_segment_indices": [int(item) for item in self.child_l0_segment_indices],
        }


@dataclass(frozen=True)
class _L0TriggerDecision:
    trigger_type: str
    status: str
    reason: str
    anchor_segment_idx: int
    anchor_time: str
    anchor_price: float
    confirmation_action: str
    confirmation_source: str
    internal_probe_overrides: bool
    internal_end_overrides: bool


def _confirmation_action(*, confirmed: bool, has_turning_probe: bool) -> str:
    if confirmed:
        return "enter"
    if has_turning_probe:
        return "prepare"
    return "wait"


def _entry_action(*, status: str, has_turning_probe: bool) -> str:
    if status == "triggered":
        return "enter"
    if has_turning_probe:
        return "prepare"
    return "wait"


def _entry_label(action: str) -> str:
    return {"enter": "进入", "prepare": "准备", "wait": "等待"}.get(str(action), str(action))

def _resolve_l0_trigger_decision(
    *,
    setup: TradeSetup,
    profile: L0TimingProfile,
    confirmation: Any,
    internal_probe: Mapping[str, Any] | None,
    internal_end_probe: Mapping[str, Any] | None,
    config: Mapping[str, Any] | None = None,
) -> _L0TriggerDecision:
    interval = confirm_bsp_by_interval_nesting(
        setup=setup,
        profile=profile,
        confirmation=confirmation,
        internal_probe=internal_probe,
        internal_end_probe=internal_end_probe,
        config=config,
    )
    return _L0TriggerDecision(
        trigger_type=f"{interval.trigger_type_prefix}_{setup.setup_type}",
        status=str(interval.status),
        reason=str(interval.reason),
        anchor_segment_idx=int(interval.anchor_segment_idx),
        anchor_time=str(interval.anchor_time),
        anchor_price=float(interval.anchor_price),
        confirmation_action=str(interval.action),
        confirmation_source=str(interval.source),
        internal_probe_overrides=False,
        internal_end_overrides=bool(interval.internal_end_ready and interval.action == "enter"),
    )


def _entry_decision_payload(
    *,
    setup: TradeSetup,
    profile: L0TimingProfile,
    decision: _L0TriggerDecision,
    internal_probe_ready: bool,
    internal_end_ready: bool,
    macd_ready: bool,
    interval_confirmation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    action = str((interval_confirmation or {}).get("action") or _entry_action(status=decision.status, has_turning_probe=profile.has_turning_probe))
    return {
        "side": str(setup.side),
        "setup_type": str(setup.setup_type),
        "action": action,
        "label": _entry_label(action),
        "structure_ready": bool(profile.has_turning_probe),
        "internal_probe_ready": bool(internal_probe_ready),
        "internal_end_ready": bool(internal_end_ready),
        "macd_ready": bool(macd_ready),
        "confirmation_action": str(decision.confirmation_action),
        "confirmation_source": str(decision.confirmation_source),
        "confirmation_time": str(decision.anchor_time),
        "confirmation_price": round(float(decision.anchor_price), 8),
        "anchor_segment_idx": int(decision.anchor_segment_idx),
        "anchor_time": str(decision.anchor_time),
        "anchor_price": round(float(decision.anchor_price), 8),
        "reason": str(decision.reason),
        "interval_confirmation": dict(interval_confirmation or {}),
    }


def _build_internal_probe_payloads(
    *,
    context: SignalContext,
    setup: TradeSetup,
    config: Mapping[str, Any] | None,
    l1_segment: Mapping[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not context.klines or l1_segment is None:
        return None, None
    conf = dict(config or {})
    internal_probe_enabled = bool(conf.get("internal_probe_enabled", True))
    internal_end_probe_enabled = bool(conf.get("internal_end_probe_enabled", True))
    if not internal_probe_enabled and not internal_end_probe_enabled:
        return None, None

    fast, slow, signal = _macd_config(config)
    child_l0_segments = find_child_segments_by_time(
        parent_segment=l1_segment,
        child_segments=context.level("L0").segments,
    )
    macd_rows = compute_macd_rows(context.klines, fast=fast, slow=slow, signal=signal)

    internal_probe = (
        find_l0_internal_probe(
            side=setup.side,
            event_time=_resolve_internal_probe_event_time(setup=setup, l1_segment=l1_segment),
            l0_segments=child_l0_segments,
            klines=context.klines,
            macd_rows=macd_rows,
            max_delay_minutes=int(conf.get("internal_probe_max_delay_minutes", 7200)),
        )
        if internal_probe_enabled
        else None
    )
    internal_end_probe = (
        find_l0_internal_end_probe(
            side=setup.side,
            l0_segments=child_l0_segments,
            klines=context.klines,
            macd_rows=macd_rows,
        )
        if internal_end_probe_enabled
        else None
    )
    return internal_probe, internal_end_probe


def build_l0_timing_profile(
    *,
    context: SignalContext,
    setup: TradeSetup,
    config: Mapping[str, Any] | None = None,
) -> L0TimingProfile:
    l1_segment = _find_l1_segment_by_idx(
        context=context,
        segment_idx=setup.watch_segment_idx,
    )
    side_dir = _side_direction(setup.side)
    opposite_dir = _opposite_direction(side_dir)

    if l1_segment is None:
        return L0TimingProfile(
            parent_l1_segment_idx=setup.watch_segment_idx,
            parent_l1_name="",
            setup_side=setup.side,
            setup_type=setup.setup_type,
            expected_l0_turn_dir=side_dir,
            l0_path_dir="flat",
            l0_current_dir="flat",
            child_l0_segment_count=0,
            has_counter_move=False,
            has_turning_probe=False,
            has_first_class_watch=False,
            center_count=0,
            first_class_min_center_count=_first_class_min_center_count(config),
            same_direction_leg_count=0,
            comparison_mode="",
            status="watching",
            anchor_segment_idx=0,
            anchor_time="",
            anchor_price=0.0,
            reason="missing_l1_watch_segment",
        )

    child_l0_segments = find_child_segments_by_time(
        parent_segment=l1_segment,
        child_segments=context.level("L0").segments,
    )
    effective = _effective_segments(child_l0_segments)
    has_counter_move = any(segment_net_direction(item) == opposite_dir for item in effective)
    metrics = (
        map_macd_to_l0_segments(
            segments=child_l0_segments,
            klines=context.klines,
            config=config,
        )
        if context.klines
        else []
    )
    metrics_by_idx = {int(item.segment_idx): item.to_dict() for item in metrics}
    path_profile = build_l0_path_profile_from_parent(
        parent_segment=l1_segment,
        child_segments=child_l0_segments,
        reason="",
        macd_metrics_by_segment_idx=metrics_by_idx if metrics_by_idx else None,
        config=config,
    )
    latest = last_effective_segment(child_l0_segments)
    anchor = latest if latest is not None else l1_segment
    anchor_segment_idx = _segment_idx(anchor)
    anchor_time = str(anchor.get("t2") or anchor.get("t1") or "")
    anchor_price = _as_float(anchor.get("p2"), _as_float(anchor.get("p1")))
    if path_profile.event_segment_idx is not None and path_profile.event_time:
        anchor_segment_idx = int(path_profile.event_segment_idx)
        anchor_time = str(path_profile.event_time)
        anchor_price = float(path_profile.event_price)
    return L0TimingProfile(
        parent_l1_segment_idx=_segment_idx(l1_segment),
        parent_l1_name=str(l1_segment.get("name") or ""),
        setup_side=setup.side,
        setup_type=setup.setup_type,
        expected_l0_turn_dir=side_dir,
        l0_path_dir=str(path_profile.l0_path_dir),
        l0_current_dir=str(path_profile.l0_current_dir),
        child_l0_segment_count=int(len(child_l0_segments)),
        has_counter_move=has_counter_move,
        has_turning_probe=bool(path_profile.has_first_class_watch),
        has_first_class_watch=bool(path_profile.has_first_class_watch),
        center_count=int(path_profile.center_count),
        first_class_min_center_count=int(path_profile.first_class_min_center_count),
        same_direction_leg_count=int(path_profile.same_direction_leg_count),
        comparison_mode=str(path_profile.comparison_mode),
        status=str(path_profile.status),
        anchor_segment_idx=anchor_segment_idx,
        anchor_time=anchor_time,
        anchor_price=anchor_price,
        reason=str(path_profile.reason),
        child_l0_segment_indices=[
            _segment_idx(item, fallback=pos)
            for pos, item in enumerate(child_l0_segments)
        ],
    )


def build_l0_timing_trigger(
    *,
    context: SignalContext,
    setup: TradeSetup,
    config: Mapping[str, Any] | None = None,
) -> TradeTrigger:
    profile = build_l0_timing_profile(context=context, setup=setup, config=config)
    confirmation = build_l0_macd_confirmation_profile(
        context=context,
        setup=setup,
        has_turning_probe=profile.has_turning_probe,
        config=config,
    )
    l1_segment = _find_l1_segment_by_idx(context=context, segment_idx=setup.watch_segment_idx)
    internal_probe, internal_end_probe = _build_internal_probe_payloads(
        context=context,
        setup=setup,
        config=config,
        l1_segment=l1_segment,
    )

    internal_probe_ready = bool(internal_probe)
    internal_end_ready = bool(internal_end_probe)
    interval_confirmation = confirm_bsp_by_interval_nesting(
        setup=setup,
        profile=profile,
        confirmation=confirmation,
        internal_probe=internal_probe,
        internal_end_probe=internal_end_probe,
        config=config,
    )
    decision = _resolve_l0_trigger_decision(
        setup=setup,
        profile=profile,
        confirmation=confirmation,
        internal_probe=internal_probe,
        internal_end_probe=internal_end_probe,
        config=config,
    )
    evidence = profile.to_dict()
    confirmation_payload = confirmation.to_dict()
    evidence["macd_confirmation"] = confirmation_payload
    evidence["internal_probe_ready"] = bool(internal_probe_ready)
    evidence["internal_probe"] = dict(internal_probe or {})
    evidence["internal_probe_overrides"] = bool(decision.internal_probe_overrides)
    evidence["internal_end_ready"] = bool(internal_end_ready)
    evidence["internal_end_probe"] = dict(internal_end_probe or {})
    evidence["internal_end_overrides"] = bool(decision.internal_end_overrides)
    evidence["confirmation_action"] = decision.confirmation_action
    evidence["confirmation_source"] = str(decision.confirmation_source)
    evidence["confirmation_time"] = str(decision.anchor_time)
    evidence["confirmation_price"] = round(float(decision.anchor_price), 8)
    evidence["interval_confirmation"] = interval_confirmation.to_dict()
    evidence["entry_decision"] = _entry_decision_payload(
        setup=setup,
        profile=profile,
        decision=decision,
        internal_probe_ready=internal_probe_ready,
        internal_end_ready=internal_end_ready,
        macd_ready=bool(confirmation.confirmed),
        interval_confirmation=interval_confirmation.to_dict(),
    )
    return TradeTrigger(
        level="L0",
        side=setup.side,
        trigger_type=decision.trigger_type,
        status=decision.status,
        parent_setup_type=setup.setup_type,
        anchor_segment_idx=decision.anchor_segment_idx,
        anchor_time=decision.anchor_time,
        anchor_price=decision.anchor_price,
        rule_id="l0_timing_inside_l1_setup",
        reason=decision.reason,
        evidence=evidence,
    )
