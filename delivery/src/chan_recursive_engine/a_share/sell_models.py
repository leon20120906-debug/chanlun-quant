from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .models import StockMeta, _as_float, _as_int


SELL_TYPE_FIRST_CENTER_THIRD_SELL = "FIRST_CENTER_THIRD_SELL"
SELL_TYPE_FIRST_SELL = "FIRST_SELL"
SELL_TYPE_SECOND_SELL = "SECOND_SELL"
SELL_TYPE_CENTER_UPPER_EDGE_SELL = "CENTER_UPPER_EDGE_SELL"
SELL_TYPE_CROSS_L2_THIRD_SELL = "CROSS_L2_THIRD_SELL"
SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL = "CROSS_L2_CENTER_UPPER_EDGE_SELL"

SELL_TYPE_PRIORITY = {
    SELL_TYPE_FIRST_SELL: 0,
    SELL_TYPE_SECOND_SELL: 1,
    SELL_TYPE_FIRST_CENTER_THIRD_SELL: 2,
    SELL_TYPE_CENTER_UPPER_EDGE_SELL: 3,
    SELL_TYPE_CROSS_L2_THIRD_SELL: 4,
    SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL: 5,
}

SELL_TYPE_LABEL = {
    SELL_TYPE_FIRST_CENTER_THIRD_SELL: "第一个中枢三卖",
    SELL_TYPE_FIRST_SELL: "一卖",
    SELL_TYPE_SECOND_SELL: "二卖",
    SELL_TYPE_CENTER_UPPER_EDGE_SELL: "中枢上沿卖点",
    SELL_TYPE_CROSS_L2_THIRD_SELL: "跨L2三卖",
    SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL: "跨L2中枢上沿卖点",
}


@dataclass
class SellPointCandidate:
    symbol: str
    name: str
    sell_type: str
    priority: int
    status: str
    anchor_time: str
    anchor_price: float
    latest_price: float
    exit_zone_low: float
    exit_zone_high: float
    risk_price: float
    support_reference: float
    l2_direction: str
    l1_structure: str
    l0_confirmation: str
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0
    rank: int = 0
    entry_action: str = ""
    entry_label: str = ""
    signal_bucket: str = ""
    scope: str = ""

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "SellPointCandidate":
        return cls(
            symbol=str(raw.get("symbol") or ""),
            name=str(raw.get("name") or ""),
            sell_type=str(raw.get("sell_type") or ""),
            priority=_as_int(raw.get("priority")),
            status=str(raw.get("status") or ""),
            anchor_time=str(raw.get("anchor_time") or ""),
            anchor_price=_as_float(raw.get("anchor_price")),
            latest_price=_as_float(raw.get("latest_price")),
            exit_zone_low=_as_float(raw.get("exit_zone_low")),
            exit_zone_high=_as_float(raw.get("exit_zone_high")),
            risk_price=_as_float(raw.get("risk_price")),
            support_reference=_as_float(raw.get("support_reference")),
            l2_direction=str(raw.get("l2_direction") or ""),
            l1_structure=str(raw.get("l1_structure") or ""),
            l0_confirmation=str(raw.get("l0_confirmation") or ""),
            reason=str(raw.get("reason") or ""),
            evidence=dict(raw.get("evidence") or {}),
            score=_as_float(raw.get("score")),
            rank=_as_int(raw.get("rank")),
            entry_action=str(raw.get("entry_action") or ""),
            entry_label=str(raw.get("entry_label") or ""),
            signal_bucket=str(raw.get("signal_bucket") or ""),
            scope=str(raw.get("scope") or ""),
        )

    def with_score(self, score: float, *, rank: int = 0) -> "SellPointCandidate":
        copied = SellPointCandidate.from_mapping(self.to_dict())
        copied.score = round(float(score), 4)
        copied.rank = int(rank)
        return copied

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": int(self.rank),
            "symbol": str(self.symbol),
            "name": str(self.name),
            "score": round(float(self.score), 4),
            "sell_type": str(self.sell_type),
            "sell_label": SELL_TYPE_LABEL.get(self.sell_type, self.sell_type),
            "priority": int(self.priority),
            "status": str(self.status),
            "anchor_time": str(self.anchor_time),
            "anchor_price": round(float(self.anchor_price), 8),
            "latest_price": round(float(self.latest_price), 8),
            "exit_zone_low": round(float(self.exit_zone_low), 8),
            "exit_zone_high": round(float(self.exit_zone_high), 8),
            "risk_price": round(float(self.risk_price), 8),
            "support_reference": round(float(self.support_reference), 8),
            "l2_direction": str(self.l2_direction),
            "l1_structure": str(self.l1_structure),
            "l0_confirmation": str(self.l0_confirmation),
            "entry_action": str(self.entry_action),
            "entry_label": str(self.entry_label),
            "signal_bucket": str(self.signal_bucket),
            "scope": str(self.scope),
            "reason": str(self.reason),
            "evidence": dict(self.evidence),
        }


@dataclass
class SellSymbolScanResult:
    symbol: str
    name: str = ""
    ok: bool = True
    reason: str = ""
    candidate_count: int = 0
    candidates: list[SellPointCandidate] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": str(self.symbol),
            "name": str(self.name),
            "ok": bool(self.ok),
            "reason": str(self.reason),
            "candidate_count": int(self.candidate_count),
            "candidates": [item.to_dict() for item in self.candidates],
            "diagnostics": dict(self.diagnostics),
        }


__all__ = [
    "SELL_TYPE_FIRST_CENTER_THIRD_SELL",
    "SELL_TYPE_FIRST_SELL",
    "SELL_TYPE_SECOND_SELL",
    "SELL_TYPE_CENTER_UPPER_EDGE_SELL",
    "SELL_TYPE_CROSS_L2_THIRD_SELL",
    "SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL",
    "SELL_TYPE_PRIORITY",
    "SELL_TYPE_LABEL",
    "SellPointCandidate",
    "SellSymbolScanResult",
    "StockMeta",
]
