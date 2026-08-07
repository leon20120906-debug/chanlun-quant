from __future__ import annotations

from typing import Any, Iterable, Mapping

from .sell_models import (
    SELL_TYPE_CENTER_UPPER_EDGE_SELL,
    SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL,
    SELL_TYPE_CROSS_L2_THIRD_SELL,
    SELL_TYPE_FIRST_CENTER_THIRD_SELL,
    SELL_TYPE_FIRST_SELL,
    SELL_TYPE_SECOND_SELL,
    SellPointCandidate,
)


BASE_SELL_TYPE_SCORE = {
    SELL_TYPE_FIRST_SELL: 40.0,
    SELL_TYPE_SECOND_SELL: 35.0,
    SELL_TYPE_FIRST_CENTER_THIRD_SELL: 28.0,
    SELL_TYPE_CENTER_UPPER_EDGE_SELL: 22.0,
    SELL_TYPE_CROSS_L2_THIRD_SELL: 24.0,
    SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL: 20.0,
}


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def score_sell_candidate(candidate: SellPointCandidate, config: Mapping[str, Any] | None = None) -> float:
    conf = dict(config or {})
    score = 0.0
    score += BASE_SELL_TYPE_SCORE.get(candidate.sell_type, 10.0)

    if candidate.sell_type == SELL_TYPE_FIRST_CENTER_THIRD_SELL and candidate.l2_direction == "down":
        score += 20.0
    elif candidate.sell_type == SELL_TYPE_FIRST_SELL and candidate.l2_direction == "up":
        score += 18.0
    elif candidate.sell_type == SELL_TYPE_SECOND_SELL:
        score += 15.0
    elif candidate.sell_type == SELL_TYPE_CENTER_UPPER_EDGE_SELL:
        score += 12.0
    elif candidate.sell_type == SELL_TYPE_CROSS_L2_THIRD_SELL:
        score += 14.0
    elif candidate.sell_type == SELL_TYPE_CROSS_L2_CENTER_UPPER_EDGE_SELL:
        score += 10.0
    else:
        score += 8.0

    if candidate.status == "triggered":
        score += 25.0
    elif candidate.status == "candidate":
        score += 18.0
    elif candidate.status == "watching":
        score += 12.0

    latest = max(0.0, float(candidate.latest_price))
    anchor = max(0.0, float(candidate.anchor_price))
    risk = max(0.0, float(candidate.risk_price))
    support = max(0.0, float(candidate.support_reference))
    if latest > 0.0 and anchor > 0.0:
        distance_pct = abs(latest - anchor) / anchor
        if distance_pct <= _as_float(conf.get("tight_distance_pct"), 0.01):
            score += 8.0
        elif distance_pct <= _as_float(conf.get("max_distance_pct"), 0.02):
            score += 5.0
        else:
            score -= 10.0
    if latest > 0.0 and risk > latest:
        risk_pct = (risk - latest) / latest
        if risk_pct <= _as_float(conf.get("tight_risk_pct"), 0.035):
            score += 8.0
        elif risk_pct <= _as_float(conf.get("max_risk_pct"), 0.08):
            score += 4.0
    if latest > 0.0 and support > 0.0 and support < latest:
        decline_pct = (latest - support) / latest
        if decline_pct >= _as_float(conf.get("min_downside_pct"), 0.04):
            score += 5.0

    if candidate.l0_confirmation.startswith(("l0_first_class_confirmed", "l0_macd_confirmed", "l0_internal_probe")):
        score += 7.0
    elif candidate.l0_confirmation.startswith(("l0_first_class_watch", "l0_turning_probe")):
        score += 4.0
    elif candidate.l0_confirmation.startswith("l0_wait"):
        score += 2.0

    return round(max(0.0, min(100.0, score)), 4)


def score_sell_candidates(
    candidates: Iterable[SellPointCandidate],
    config: Mapping[str, Any] | None = None,
) -> list[SellPointCandidate]:
    scored = [item.with_score(score_sell_candidate(item, config)) for item in candidates]
    scored.sort(
        key=lambda item: (
            int(item.priority),
            -float(item.score),
            str(item.symbol),
            str(item.anchor_time),
        )
    )
    return [item.with_score(item.score, rank=idx + 1) for idx, item in enumerate(scored)]
