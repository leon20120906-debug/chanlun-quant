"""Select confirmed buys and independently proven near-confirmation watches."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import parse_datetime

from .internal_trend_proof import (
    internal_front_preconfirmation_verified,
    internal_front_proof_verified,
)
from .l0_predictions import prediction_event_verified
from .position_ledger import held_sell_candidate_verified


BUY_CODES = ("1B", "2B", "3B")
SELL_CODES = ("1S", "2S", "3S")
NOTIFICATION_POLICY = "confirmed_or_only_endpoint_fractal_or_registration_pending_v1"


def near_confirmation_buy_verified(event: Mapping[str, Any]) -> bool:
    """Require a bound full proof, never a readiness label or rejection alone."""
    try:
        if str(event.get("target_level") or "").upper() == "L1":
            from .l1_daily_signals import l1_near_candidate_verified

            return l1_near_candidate_verified(event)
        if (event.get("side") != "buy" or event.get("bsp_code") not in BUY_CODES
                or not prediction_event_verified(event)):
            return False
        proof = event.get("internal_termination_proof") or {}
        critical = event.get("critical_leg") or {}
        endpoint = proof.get("endpoint") or {}
        roots = critical.get("root_l0_segment_indices") or []
        if (len(roots) != 1 or proof.get("root_l0_segment_index") != roots[0]
                or proof.get("native_parent_segment_idx") != critical.get("native_segment_idx")
                or parse_datetime(endpoint.get("time")) != parse_datetime(event.get("event_time"))
                or float(endpoint["price"]) != float(event["event_price"])):
            return False
        single_center = event["bsp_code"] in {"2B", "3B"}
        if event.get("prediction_readiness") == "FORMAL_REGISTRATION_PENDING":
            return (
                event.get("internal_termination_verified") is True
                and event.get("missing_confirmation") == ["formal_signal_ledger_registration_pending"]
                and internal_front_proof_verified(
                    proof, expected_direction="down", allow_single_center=single_center,
                )
            )
        return (
            event.get("prediction_readiness") == "ENDPOINT_FRACTAL_PENDING"
            and event.get("internal_termination_verified") is False
            and event.get("missing_confirmation") == ["internal_front_terminal_fractal_missing"]
            and internal_front_preconfirmation_verified(
                proof, expected_direction="down", allow_single_center=single_center,
            )
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def buy_notification_items(
    items: Sequence[Mapping[str, Any]], *, predictions: bool = False,
) -> list[dict[str, Any]]:
    return [dict(item) for item in items
            if str(item.get("side") or "").lower() == "buy"
            and str(item.get("bsp_code") or "").upper() in BUY_CODES
            and (not predictions or near_confirmation_buy_verified(item))]


def held_sell_notification_items(
    items: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return confirmed exits backed by a pre-signal sellable holding."""

    return [
        dict(item)
        for item in items
        if str(item.get("side") or "").lower() == "sell"
        and str(item.get("bsp_code") or "").upper() in SELL_CODES
        and item.get("candidate_bucket") == "confirmed"
        and held_sell_candidate_verified(item)
    ]


__all__ = [
    "BUY_CODES",
    "SELL_CODES",
    "buy_notification_items",
    "held_sell_notification_items",
    "near_confirmation_buy_verified",
]
