from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


BUY_TYPE_FIRST_CENTER_THIRD_BUY = "FIRST_CENTER_THIRD_BUY"
BUY_TYPE_FIRST_BUY = "FIRST_BUY"
BUY_TYPE_SECOND_BUY = "SECOND_BUY"
BUY_TYPE_CENTER_LOWER_EDGE_BUY = "CENTER_LOWER_EDGE_BUY"
BUY_TYPE_CROSS_L2_THIRD_BUY = "CROSS_L2_THIRD_BUY"
BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY = "CROSS_L2_CENTER_LOWER_EDGE_BUY"

BUY_TYPE_PRIORITY = {
    BUY_TYPE_FIRST_CENTER_THIRD_BUY: 0,
    BUY_TYPE_FIRST_BUY: 1,
    BUY_TYPE_SECOND_BUY: 2,
    BUY_TYPE_CENTER_LOWER_EDGE_BUY: 3,
    BUY_TYPE_CROSS_L2_THIRD_BUY: 4,
    BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY: 5,
}

BUY_TYPE_LABEL = {
    BUY_TYPE_FIRST_CENTER_THIRD_BUY: "第一个中枢三买",
    BUY_TYPE_FIRST_BUY: "一买",
    BUY_TYPE_SECOND_BUY: "二买",
    BUY_TYPE_CENTER_LOWER_EDGE_BUY: "中枢下沿买点",
    BUY_TYPE_CROSS_L2_THIRD_BUY: "跨L2三买",
    BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY: "跨L2中枢下沿买点",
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


@dataclass
class StockMeta:
    symbol: str
    name: str = ""
    exchange: str = ""
    board: str = ""
    listed_date: str = ""
    industry: str = ""
    market_cap: float = 0.0
    avg_turnover_20d: float = 0.0

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "StockMeta":
        return cls(
            symbol=str(raw.get("symbol") or raw.get("code") or ""),
            name=str(raw.get("name") or ""),
            exchange=str(raw.get("exchange") or ""),
            board=str(raw.get("board") or ""),
            listed_date=str(raw.get("listed_date") or raw.get("ipo_date") or ""),
            industry=str(raw.get("industry") or ""),
            market_cap=_as_float(raw.get("market_cap")),
            avg_turnover_20d=_as_float(raw.get("avg_turnover_20d") or raw.get("turnover_20d")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": str(self.symbol),
            "name": str(self.name),
            "exchange": str(self.exchange),
            "board": str(self.board),
            "listed_date": str(self.listed_date),
            "industry": str(self.industry),
            "market_cap": round(float(self.market_cap), 4),
            "avg_turnover_20d": round(float(self.avg_turnover_20d), 4),
        }


@dataclass
class BuyPointCandidate:
    symbol: str
    name: str
    buy_type: str
    priority: int
    status: str
    anchor_time: str
    anchor_price: float
    latest_price: float
    entry_zone_low: float
    entry_zone_high: float
    invalid_price: float
    target_reference: float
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
    parent_l2_idx: int = 0

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "BuyPointCandidate":
        return cls(
            symbol=str(raw.get("symbol") or ""),
            name=str(raw.get("name") or ""),
            buy_type=str(raw.get("buy_type") or ""),
            priority=_as_int(raw.get("priority")),
            status=str(raw.get("status") or ""),
            anchor_time=str(raw.get("anchor_time") or ""),
            anchor_price=_as_float(raw.get("anchor_price")),
            latest_price=_as_float(raw.get("latest_price")),
            entry_zone_low=_as_float(raw.get("entry_zone_low")),
            entry_zone_high=_as_float(raw.get("entry_zone_high")),
            invalid_price=_as_float(raw.get("invalid_price")),
            target_reference=_as_float(raw.get("target_reference")),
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
            parent_l2_idx=_as_int(raw.get("parent_l2_idx")),
        )

    def with_score(self, score: float, *, rank: int = 0) -> "BuyPointCandidate":
        copied = BuyPointCandidate.from_mapping(self.to_dict())
        copied.score = round(float(score), 4)
        copied.rank = int(rank)
        return copied

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": int(self.rank),
            "symbol": str(self.symbol),
            "name": str(self.name),
            "score": round(float(self.score), 4),
            "buy_type": str(self.buy_type),
            "buy_label": BUY_TYPE_LABEL.get(self.buy_type, self.buy_type),
            "priority": int(self.priority),
            "status": str(self.status),
            "anchor_time": str(self.anchor_time),
            "anchor_price": round(float(self.anchor_price), 8),
            "latest_price": round(float(self.latest_price), 8),
            "entry_zone_low": round(float(self.entry_zone_low), 8),
            "entry_zone_high": round(float(self.entry_zone_high), 8),
            "invalid_price": round(float(self.invalid_price), 8),
            "target_reference": round(float(self.target_reference), 8),
            "l2_direction": str(self.l2_direction),
            "l1_structure": str(self.l1_structure),
            "l0_confirmation": str(self.l0_confirmation),
            "entry_action": str(self.entry_action),
            "entry_label": str(self.entry_label),
            "signal_bucket": str(self.signal_bucket),
            "scope": str(self.scope),
            "parent_l2_idx": int(self.parent_l2_idx),
            "reason": str(self.reason),
            "evidence": dict(self.evidence),
        }


@dataclass
class SymbolScanResult:
    symbol: str
    name: str = ""
    ok: bool = True
    reason: str = ""
    candidate_count: int = 0
    candidates: list[BuyPointCandidate] = field(default_factory=list)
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
