from __future__ import annotations

from typing import Any, Iterable, Mapping

from .models import (
    BUY_TYPE_CENTER_LOWER_EDGE_BUY,
    BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY,
    BUY_TYPE_CROSS_L2_THIRD_BUY,
    BUY_TYPE_FIRST_BUY,
    BUY_TYPE_FIRST_CENTER_THIRD_BUY,
    BUY_TYPE_SECOND_BUY,
    BuyPointCandidate,
)


BASE_BUY_TYPE_SCORE = {
    BUY_TYPE_FIRST_CENTER_THIRD_BUY: 40.0,
    BUY_TYPE_FIRST_BUY: 30.0,
    BUY_TYPE_SECOND_BUY: 25.0,
    BUY_TYPE_CENTER_LOWER_EDGE_BUY: 22.0,
    BUY_TYPE_CROSS_L2_THIRD_BUY: 24.0,
    BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY: 20.0,
}


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def score_candidate(candidate: BuyPointCandidate, config: Mapping[str, Any] | None = None) -> float:
    conf = dict(config or {})
    score = 0.0
    score += BASE_BUY_TYPE_SCORE.get(candidate.buy_type, 10.0)

    if candidate.l2_direction == "up":
        score += 20.0
    elif candidate.buy_type == BUY_TYPE_FIRST_BUY and candidate.l2_direction == "down":
        score += 12.0
    elif candidate.buy_type == BUY_TYPE_SECOND_BUY:
        score += 15.0
    elif candidate.buy_type == BUY_TYPE_CENTER_LOWER_EDGE_BUY:
        score += 12.0
    elif candidate.buy_type == BUY_TYPE_CROSS_L2_THIRD_BUY:
        score += 14.0
    elif candidate.buy_type == BUY_TYPE_CROSS_L2_CENTER_LOWER_EDGE_BUY:
        score += 10.0
    else:
        score += 6.0

    if candidate.status == "triggered":
        score += 25.0
    elif candidate.status == "candidate":
        score += 18.0
    elif candidate.status == "watching":
        score += 12.0

    latest = max(0.0, float(candidate.latest_price))
    invalid = max(0.0, float(candidate.invalid_price))
    target = max(0.0, float(candidate.target_reference))
    if latest > 0.0 and invalid > 0.0 and invalid < latest:
        risk_pct = (latest - invalid) / latest
        if risk_pct <= _as_float(conf.get("tight_risk_pct"), 0.035):
            score += 10.0
        elif risk_pct <= _as_float(conf.get("max_risk_pct"), 0.08):
            score += 6.0
        else:
            score -= 8.0
    elif latest > 0.0 and invalid >= latest:
        score -= 12.0
    if latest > 0.0 and target > latest:
        reward_pct = (target - latest) / latest
        if reward_pct >= _as_float(conf.get("min_reward_pct"), 0.04):
            score += 5.0

    if candidate.l0_confirmation.startswith(("l0_first_class_confirmed", "l0_macd_confirmed", "l0_internal_probe")):
        score += 7.0
    elif candidate.l0_confirmation.startswith(("l0_first_class_watch", "l0_turning_probe")):
        score += 4.0
    elif candidate.l0_confirmation.startswith("l0_wait"):
        score += 2.0

    return round(max(0.0, min(100.0, score)), 4)


def score_candidates(
    candidates: Iterable[BuyPointCandidate],
    config: Mapping[str, Any] | None = None,
) -> list[BuyPointCandidate]:
    scored = [item.with_score(score_candidate(item, config)) for item in candidates]
    bucket_rank = {"enter": 0, "watch": 1}
    scored.sort(
        key=lambda item: (
            bucket_rank.get(str(item.signal_bucket), 2),
            int(item.priority),
            -float(item.score),
            str(item.symbol),
            str(item.anchor_time),
        )
    )
    return [item.with_score(item.score, rank=idx + 1) for idx, item in enumerate(scored)]
