from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class IntervalConfirmResult:
    action: str
    status: str
    trigger_type_prefix: str
    source: str
    reason: str
    anchor_segment_idx: int
    anchor_time: str
    anchor_price: float
    macd_ready: bool
    structure_ready: bool
    internal_probe_ready: bool
    internal_end_ready: bool
    strict_interval_confirmed: bool
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": str(self.action),
            "status": str(self.status),
            "trigger_type_prefix": str(self.trigger_type_prefix),
            "source": str(self.source),
            "reason": str(self.reason),
            "anchor_segment_idx": int(self.anchor_segment_idx),
            "anchor_time": str(self.anchor_time),
            "anchor_price": round(float(self.anchor_price), 8),
            "macd_ready": bool(self.macd_ready),
            "structure_ready": bool(self.structure_ready),
            "internal_probe_ready": bool(self.internal_probe_ready),
            "internal_end_ready": bool(self.internal_end_ready),
            "strict_interval_confirmed": bool(self.strict_interval_confirmed),
            "evidence": dict(self.evidence),
        }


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


def _primary_mode(config: Mapping[str, Any] | None) -> str:
    conf = dict(config or {})
    nested = dict(conf.get("interval_confirm") or {})
    return str(nested.get("primary_mode") or conf.get("interval_primary_mode") or "divergence_point")


def _macd_evidence(confirmation: Any) -> dict[str, Any]:
    payload = confirmation.to_dict() if hasattr(confirmation, "to_dict") else dict(confirmation or {})
    nested = dict(payload.get("divergence_evidence") or {})
    return nested or payload


def _macd_strict_ready(confirmation: Any) -> bool:
    evidence = _macd_evidence(confirmation)
    area = bool(evidence.get("histogram_area_shrink"))
    dif_dea = bool(evidence.get("dif_divergence")) or bool(evidence.get("dea_divergence"))
    price = bool(evidence.get("price_extreme_break"))
    return bool(price and area and dif_dea)


def confirm_bsp_by_interval_nesting(
    *,
    setup: Any,
    profile: Any,
    confirmation: Any,
    internal_probe: Mapping[str, Any] | None,
    internal_end_probe: Mapping[str, Any] | None,
    config: Mapping[str, Any] | None = None,
) -> IntervalConfirmResult:
    primary_mode = _primary_mode(config)
    macd_ready = bool(getattr(confirmation, "confirmed", False))
    macd_strict_ready = _macd_strict_ready(confirmation)
    structure_ready = bool(getattr(profile, "has_turning_probe", False))
    internal_probe_ready = bool(internal_probe)
    internal_end_ready = bool(internal_end_probe)
    base_idx = _as_int(getattr(profile, "anchor_segment_idx", 0))
    base_time = str(getattr(profile, "anchor_time", ""))
    base_price = _as_float(getattr(profile, "anchor_price", 0.0))

    if macd_strict_ready and primary_mode == "divergence_point":
        return IntervalConfirmResult(
            action="enter",
            status="triggered",
            trigger_type_prefix="l0_interval_divergence_enter",
            source="l0_strict_macd_divergence",
            reason=str(getattr(confirmation, "reason", "") or "interval_nested_divergence_point"),
            anchor_segment_idx=_as_int(getattr(confirmation, "event_segment_idx", 0), base_idx),
            anchor_time=str(getattr(confirmation, "event_time", "") or base_time),
            anchor_price=_as_float(getattr(confirmation, "event_price", 0.0), base_price),
            macd_ready=macd_ready,
            structure_ready=structure_ready,
            internal_probe_ready=internal_probe_ready,
            internal_end_ready=internal_end_ready,
            strict_interval_confirmed=bool(internal_end_ready),
            evidence={"primary_mode": primary_mode, "macd_strict_ready": macd_strict_ready, "confirm_layer": "divergence_point"},
        )

    if internal_end_ready and primary_mode == "reverse_confirm":
        return IntervalConfirmResult(
            action="enter",
            status="triggered",
            trigger_type_prefix="l0_interval_confirmed",
            source=str(internal_end_probe.get("source") or "last_segment_internal_divergence"),
            reason=str(internal_end_probe.get("reason") or "interval_nested_internal_end_confirmed"),
            anchor_segment_idx=_as_int(internal_end_probe.get("segment_idx"), base_idx),
            anchor_time=str(internal_end_probe.get("time") or base_time),
            anchor_price=_as_float(internal_end_probe.get("price"), base_price),
            macd_ready=macd_ready,
            structure_ready=structure_ready,
            internal_probe_ready=internal_probe_ready,
            internal_end_ready=True,
            strict_interval_confirmed=macd_strict_ready,
            evidence={"primary_mode": primary_mode, "macd_strict_ready": macd_strict_ready, "confirm_layer": "reverse_confirm"},
        )

    if macd_ready or macd_strict_ready or internal_probe_ready or internal_end_ready or structure_ready:
        source = "l0_interval_prepare"
        reason = str(getattr(profile, "reason", ""))
        if macd_strict_ready:
            source = "l0_strict_macd_divergence"
            reason = str(getattr(confirmation, "reason", "") or reason)
        elif macd_ready:
            source = "l0_macd_divergence"
            reason = str(getattr(confirmation, "reason", "") or reason)
        elif internal_probe_ready:
            source = str(internal_probe.get("source") or "l0_internal_probe")
            reason = str(internal_probe.get("reason") or reason)
        elif internal_end_ready:
            source = str(internal_end_probe.get("source") or "l0_internal_end_probe")
            reason = str(internal_end_probe.get("reason") or reason)
        anchor_idx = base_idx
        anchor_time = base_time
        anchor_price = base_price
        if internal_end_ready:
            anchor_idx = _as_int(internal_end_probe.get("segment_idx"), base_idx)
            anchor_time = str(internal_end_probe.get("time") or base_time)
            anchor_price = _as_float(internal_end_probe.get("price"), base_price)
        return IntervalConfirmResult(
            action="prepare",
            status=str(getattr(profile, "status", "watching") or "watching"),
            trigger_type_prefix="l0_interval_prepare",
            source=source,
            reason=reason,
            anchor_segment_idx=anchor_idx,
            anchor_time=anchor_time,
            anchor_price=anchor_price,
            macd_ready=macd_ready,
            structure_ready=structure_ready,
            internal_probe_ready=internal_probe_ready,
            internal_end_ready=internal_end_ready,
            strict_interval_confirmed=False,
            evidence={"primary_mode": primary_mode, "macd_strict_ready": macd_strict_ready, "confirm_layer": "prepare"},
        )

    return IntervalConfirmResult(
        action="wait",
        status=str(getattr(profile, "status", "watching") or "watching"),
        trigger_type_prefix="l0_wait",
        source="l0_waiting",
        reason=str(getattr(profile, "reason", "")),
        anchor_segment_idx=base_idx,
        anchor_time=base_time,
        anchor_price=base_price,
        macd_ready=macd_ready,
        structure_ready=structure_ready,
        internal_probe_ready=internal_probe_ready,
        internal_end_ready=internal_end_ready,
        strict_interval_confirmed=False,
        evidence={"primary_mode": primary_mode, "macd_strict_ready": macd_strict_ready, "confirm_layer": "prepare"},
    )
