from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


SIGNAL_SCHEMA_VERSION = "1.0"
SIGNAL_STATUSES = {"watching", "active", "candidate", "triggered", "invalidated", "confirmed", "expired"}
SIGNAL_SIDES = {"buy", "sell"}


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


@dataclass
class RealtimeSignal:
    idx: int
    id: str
    symbol: str
    base_level: str
    level: str
    side: str
    type: str
    status: str
    anchor_segment_idx: int
    anchor_time: str
    anchor_price: float
    created_at_segment_idx: int
    updated_at_segment_idx: int
    rule_id: str
    reason: str = ""
    confidence: float = 0.0
    invalid_after_segment_idx: int | None = None
    source_start_segment_idx: int | None = None
    source_end_segment_idx: int | None = None
    related_center_idx: int | None = None
    related_signal_idx: int | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], *, fallback_idx: int = 0) -> "RealtimeSignal":
        invalid_after = raw.get("invalid_after_segment_idx")
        source_start = raw.get("source_start_segment_idx")
        source_end = raw.get("source_end_segment_idx")
        related_center = raw.get("related_center_idx")
        related_signal = raw.get("related_signal_idx")
        return cls(
            idx=_as_int(raw.get("idx"), fallback_idx),
            id=str(raw.get("id") or ""),
            symbol=str(raw.get("symbol") or ""),
            base_level=str(raw.get("base_level") or ""),
            level=str(raw.get("level") or "").upper(),
            side=str(raw.get("side") or "").strip().lower(),
            type=str(raw.get("type") or ""),
            status=str(raw.get("status") or "candidate").strip().lower(),
            anchor_segment_idx=_as_int(raw.get("anchor_segment_idx")),
            anchor_time=str(raw.get("anchor_time") or ""),
            anchor_price=_as_float(raw.get("anchor_price")),
            created_at_segment_idx=_as_int(raw.get("created_at_segment_idx"), _as_int(raw.get("anchor_segment_idx"))),
            updated_at_segment_idx=_as_int(raw.get("updated_at_segment_idx"), _as_int(raw.get("anchor_segment_idx"))),
            invalid_after_segment_idx=None if invalid_after is None else _as_int(invalid_after),
            source_start_segment_idx=None if source_start is None else _as_int(source_start),
            source_end_segment_idx=None if source_end is None else _as_int(source_end),
            related_center_idx=None if related_center is None else _as_int(related_center),
            related_signal_idx=None if related_signal is None else _as_int(related_signal),
            confidence=_as_float(raw.get("confidence")),
            rule_id=str(raw.get("rule_id") or ""),
            reason=str(raw.get("reason") or ""),
            evidence=dict(raw.get("evidence") or {}),
        )

    def normalized(self, *, idx: int) -> "RealtimeSignal":
        level = str(self.level or "").upper()
        side = str(self.side or "").strip().lower()
        status = str(self.status or "").strip().lower()
        signal_id = str(self.id or "")
        if not signal_id:
            signal_id = (
                f"{self.symbol}_{self.base_level}_{level}_{side}_{self.type}_"
                f"{int(self.anchor_segment_idx):06d}_{int(idx):06d}"
            )
        return RealtimeSignal(
            idx=int(idx),
            id=signal_id,
            symbol=str(self.symbol),
            base_level=str(self.base_level),
            level=level,
            side=side if side in SIGNAL_SIDES else side,
            type=str(self.type),
            status=status if status in SIGNAL_STATUSES else status,
            anchor_segment_idx=int(self.anchor_segment_idx),
            anchor_time=str(self.anchor_time),
            anchor_price=round(float(self.anchor_price), 8),
            created_at_segment_idx=int(self.created_at_segment_idx),
            updated_at_segment_idx=int(self.updated_at_segment_idx),
            invalid_after_segment_idx=self.invalid_after_segment_idx,
            source_start_segment_idx=self.source_start_segment_idx,
            source_end_segment_idx=self.source_end_segment_idx,
            related_center_idx=self.related_center_idx,
            related_signal_idx=self.related_signal_idx,
            confidence=round(float(self.confidence), 6),
            rule_id=str(self.rule_id),
            reason=str(self.reason),
            evidence=dict(self.evidence),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "idx": int(self.idx),
            "id": str(self.id),
            "symbol": str(self.symbol),
            "base_level": str(self.base_level),
            "level": str(self.level).upper(),
            "side": str(self.side),
            "type": str(self.type),
            "status": str(self.status),
            "anchor_segment_idx": int(self.anchor_segment_idx),
            "anchor_time": str(self.anchor_time),
            "anchor_price": round(float(self.anchor_price), 8),
            "created_at_segment_idx": int(self.created_at_segment_idx),
            "updated_at_segment_idx": int(self.updated_at_segment_idx),
            "confidence": round(float(self.confidence), 6),
            "rule_id": str(self.rule_id),
            "reason": str(self.reason),
            "evidence": dict(self.evidence),
        }
        if self.invalid_after_segment_idx is not None:
            payload["invalid_after_segment_idx"] = int(self.invalid_after_segment_idx)
        if self.source_start_segment_idx is not None:
            payload["source_start_segment_idx"] = int(self.source_start_segment_idx)
        if self.source_end_segment_idx is not None:
            payload["source_end_segment_idx"] = int(self.source_end_segment_idx)
        if self.related_center_idx is not None:
            payload["related_center_idx"] = int(self.related_center_idx)
        if self.related_signal_idx is not None:
            payload["related_signal_idx"] = int(self.related_signal_idx)
        return payload


@dataclass
class TrendBias:
    level: str
    bias: str
    direction: str
    side: str
    status: str
    source_segment_idx: int | None = None
    source_segment_t1: str = ""
    source_segment_t2: str = ""
    source_segment_p1: float = 0.0
    source_segment_p2: float = 0.0
    rule_id: str = "l2_last_effective_segment_direction"
    reason: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "level": str(self.level).upper(),
            "bias": str(self.bias),
            "direction": str(self.direction),
            "side": str(self.side),
            "status": str(self.status),
            "source_segment_t1": str(self.source_segment_t1),
            "source_segment_t2": str(self.source_segment_t2),
            "source_segment_p1": round(float(self.source_segment_p1), 8),
            "source_segment_p2": round(float(self.source_segment_p2), 8),
            "rule_id": str(self.rule_id),
            "reason": str(self.reason),
            "evidence": dict(self.evidence),
        }
        if self.source_segment_idx is not None:
            payload["source_segment_idx"] = int(self.source_segment_idx)
        return payload


@dataclass
class TradeSetup:
    level: str
    side: str
    setup_type: str
    status: str
    parent_bias: str
    watch_segment_idx: int | None = None
    rule_id: str = ""
    reason: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "level": str(self.level).upper(),
            "side": str(self.side),
            "setup_type": str(self.setup_type),
            "status": str(self.status),
            "parent_bias": str(self.parent_bias),
            "rule_id": str(self.rule_id),
            "reason": str(self.reason),
            "evidence": dict(self.evidence),
        }
        if self.watch_segment_idx is not None:
            payload["watch_segment_idx"] = int(self.watch_segment_idx)
        return payload


@dataclass
class TradeTrigger:
    level: str
    side: str
    trigger_type: str
    status: str
    parent_setup_type: str
    anchor_segment_idx: int
    anchor_time: str
    anchor_price: float
    rule_id: str = ""
    reason: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": str(self.level).upper(),
            "side": str(self.side),
            "trigger_type": str(self.trigger_type),
            "status": str(self.status),
            "parent_setup_type": str(self.parent_setup_type),
            "anchor_segment_idx": int(self.anchor_segment_idx),
            "anchor_time": str(self.anchor_time),
            "anchor_price": round(float(self.anchor_price), 8),
            "rule_id": str(self.rule_id),
            "reason": str(self.reason),
            "evidence": dict(self.evidence),
        }
