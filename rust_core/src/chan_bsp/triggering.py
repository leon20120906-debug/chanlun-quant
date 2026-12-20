"""Convert a locator-confirmed BSP event into a risk-ranked trading signal."""
from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Mapping, Sequence

from .events import bsp_event_revision
from .execution_policy import event_execution_authorization
from .l2_context import classify_l2_context


def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get("segments") or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
    except (TypeError, ValueError):
        return []


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _invalidate_broken_second_class(
    result: dict[str, Any],
    *,
    reason: str,
) -> dict[str, Any]:
    result["analysis_state"] = result["state"] = "INVALIDATED"
    result["formal_bsp"] = False
    result["execution_allowed"] = False
    result["execution_authorization"] = {
        "status": "BLOCKED",
        "local_audit_allowed": True,
        "ea_export_allowed": False,
        "reasons": [reason],
    }
    result["actionability"] = {"status": "BLOCKED", "reason": reason}
    result["trigger"] = {"status": "BLOCKED", "reason": reason}
    result["delivery"] = {
        "status": "BLOCKED",
        "reason": reason,
        "ea_export_allowed": False,
    }
    result["invalidation"] = {
        **dict(result.get("invalidation") or {}),
        "status": "INVALIDATED",
        "reason": reason,
    }
    result["event_revision"] = bsp_event_revision(result)
    return result


def _second_class_trigger_gate(
    event: Mapping[str, Any],
    levels: Mapping[str, Any],
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]] | None = None,
    *,
    as_of_root_l0_idx: int,
) -> tuple[bool, str]:
    """Recompute 2B/2S anchor validity; never trust a legacy quality flag."""
    side = str(event.get("side") or "").lower()
    structural = dict(event.get("structural_candidate") or {})
    anchor = dict(event.get("anchor_first_event") or {})
    first_structural = _finite_number(structural.get("first_extreme"))
    first_anchor = _finite_number(anchor.get("first_extreme"))
    returned = _finite_number(structural.get("return_extreme"))
    event_price = _finite_number(event.get("event_price"))
    if (
        side not in {"buy", "sell"}
        or first_structural is None
        or first_anchor is None
        or returned is None
        or event_price is None
        or first_structural != first_anchor
        or returned != event_price
    ):
        return False, "second_class_anchor_extreme_evidence_missing_or_inconsistent"

    raw_critical_roots = (
        dict(event.get("critical_leg") or {}).get("root_l0_segment_indices")
        or []
    )
    raw_departure_roots = (
        dict(event.get("departure_leg") or {}).get("root_l0_segment_indices")
        or []
    )
    try:
        normalized_critical_roots = [int(root) for root in raw_critical_roots]
        normalized_departure_roots = [int(root) for root in raw_departure_roots]
    except (TypeError, ValueError):
        return False, "second_class_return_leg_geometry_missing_or_ambiguous"
    critical_roots = set(normalized_critical_roots)
    departure_roots = set(normalized_departure_roots)
    target_rows = sorted(
        _rows(levels.get(str(event.get("target_level") or "").upper())),
        key=lambda row: min(_roots(row), default=10**18),
    )
    matches = [
        (position, row)
        for position, row in enumerate(target_rows)
        if set(_roots(row)) == critical_roots
    ]
    departure_matches = [
        (position, row)
        for position, row in enumerate(target_rows)
        if set(_roots(row)) == departure_roots
    ]
    if (
        not critical_roots
        or len(critical_roots) != len(normalized_critical_roots)
        or not departure_roots
        or len(departure_roots) != len(normalized_departure_roots)
        or len(matches) != 1
        or len(departure_matches) != 1
    ):
        return False, "second_class_return_leg_geometry_missing_or_ambiguous"
    return_pos, row = matches[0]
    departure_pos, departure_row = departure_matches[0]
    if departure_pos < 1 or return_pos != departure_pos + 1:
        return False, "second_class_anchor_departure_return_sequence_inconsistent"
    anchor_row = target_rows[departure_pos - 1]

    return_values = [
        _finite_number(row.get("p1")),
        _finite_number(row.get("p2")),
        _finite_number(row.get("low" if side == "buy" else "high")),
    ]
    anchor_values = [
        _finite_number(anchor_row.get("p1")),
        _finite_number(anchor_row.get("p2")),
        _finite_number(anchor_row.get("low" if side == "buy" else "high")),
    ]
    departure_values = [
        _finite_number(departure_row.get("p1")),
        _finite_number(departure_row.get("p2")),
        _finite_number(departure_row.get("high" if side == "buy" else "low")),
    ]
    if any(value is None for value in [*return_values, *anchor_values, *departure_values]):
        return False, "second_class_return_leg_geometry_missing_or_non_finite"
    actual_return = (
        min(float(value) for value in return_values if value is not None)
        if side == "buy"
        else max(float(value) for value in return_values if value is not None)
    )
    actual_first = (
        min(float(value) for value in anchor_values if value is not None)
        if side == "buy"
        else max(float(value) for value in anchor_values if value is not None)
    )
    actual_departure = (
        max(float(value) for value in departure_values if value is not None)
        if side == "buy"
        else min(float(value) for value in departure_values if value is not None)
    )
    if round(actual_return, 8) != round(returned, 8):
        return False, "second_class_return_extreme_mismatches_authoritative_geometry"
    if round(actual_first, 8) != round(first_structural, 8):
        return False, "second_class_first_extreme_mismatches_authoritative_geometry"

    from .second_class import _evaluate_completed_second_class_return

    gate = _evaluate_completed_second_class_return(
        side=side,
        first_extreme=actual_first,
        departure_extreme=actual_departure,
        return_leg=row,
        levels=levels,
        macd_metrics_by_level=macd_metrics_by_level,
        as_of_root_l0_idx=as_of_root_l0_idx,
    )
    return bool(gate["passed"]), str(gate["reason"] or "")


def _level_number(level: str) -> int:
    try:
        return int(str(level).upper()[1:])
    except (TypeError, ValueError):
        return -1


def _containing_context_segment(rows: Sequence[Mapping[str, Any]], event_roots: set[int], cutoff: int) -> Mapping[str, Any] | None:
    eligible = [row for row in rows if _roots(row) and max(_roots(row)) <= cutoff]
    containing = [row for row in eligible if event_roots and event_roots.issubset(set(_roots(row)))]
    if containing:
        return min(containing, key=lambda row: len(_roots(row)))
    return None


def trigger_confirmed_bsp_event(
    *,
    event: Mapping[str, Any],
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any] | None = None,
    as_of_root_l0_idx: int,
    decision_revision: str,
    max_context_level: str = "L4",
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Trigger every valid BSP, using higher levels for sizing—not validity.

    This deliberately avoids a direction hard veto. A countertrend first-class
    point remains a valid reversal probe; L3/L4 opposition reduces its risk
    multiplier and signal grade instead of rewriting its BSP definition.
    """
    result = deepcopy(dict(event))
    if (
        str(result.get("analysis_state") or "") != "NESTING_CONFIRMED"
        or str(dict(result.get("locator_confirmation") or {}).get("status") or "") != "CONFIRMED"
        or not (
            dict(result.get("locator_confirmation") or {}).get(
                "is_current_snapshot_tail"
            ) is True
            or dict(result.get("locator_confirmation") or {}).get(
                "is_current_observation"
            ) is True
        )
    ):
        return result
    side = str(result.get("side") or "").lower()
    family = str(result.get("bsp_family") or "").lower()
    if side not in {"buy", "sell"} or family not in {"first", "second", "third"}:
        return result
    if family == "second":
        valid_second, invalid_reason = _second_class_trigger_gate(
            result,
            levels,
            macd_metrics_by_level=macd_metrics_by_level,
            as_of_root_l0_idx=int(as_of_root_l0_idx),
        )
        if not valid_second:
            return _invalidate_broken_second_class(
                result,
                reason=invalid_reason or "second_class_first_extreme_strictly_broken",
            )
    critical_roots = {int(root) for root in (dict(result.get("critical_leg") or {}).get("root_l0_segment_indices") or [])}
    target_no = _level_number(str(result.get("target_level") or ""))
    max_no = min(_level_number(max_context_level), 4)
    expected_direction = "up" if side == "buy" else "down"
    contexts: list[dict[str, Any]] = []
    l2_context: dict[str, Any] = {}
    l2_trend_adjustment = 0
    l2_phase_adjustment = 0
    if target_no == 1 and max_no >= 2:
        l2_context = classify_l2_context(
            levels=levels,
            centers_by_level=dict(centers_by_level or {}),
            critical_root_l0_indices=sorted(critical_roots),
            as_of_root_l0_idx=int(as_of_root_l0_idx),
            side=side,
            event_price=result.get("event_price"),
        )
        l2_trend_adjustment = int(l2_context["trend_adjustment"])
        l2_phase_adjustment = int(l2_context["phase_adjustment"])
        contexts.append(l2_context)
    for number in range(max(target_no + 1, 3), max_no + 1):
        level = f"L{number}"
        context = _containing_context_segment(_rows(levels.get(level)), critical_roots, int(as_of_root_l0_idx))
        if context is None:
            continue
        direction = _direction(context)
        relation = "aligned" if direction == expected_direction else "opposed" if direction else "unknown"
        contexts.append({
            "level": level, "segment_idx": context.get("idx"), "direction": direction,
            "relation_to_signal": relation,
            "risk_weight": {2: 5, 3: 10, 4: 15}.get(number, 5),
            "root_l0_range": [min(_roots(context)), max(_roots(context))],
        })
    base_score = {"first": 55, "second": 65, "third": 70}[family]
    strategic_adjustment = sum(
        item["risk_weight"]
        if item["relation_to_signal"] == "aligned"
        else -item["risk_weight"]
        if item["relation_to_signal"] == "opposed"
        else 0
        for item in contexts
        if item.get("level") in {"L3", "L4"}
    )
    higher_level_adjustment = strategic_adjustment + l2_trend_adjustment + l2_phase_adjustment
    setup_quality_adjustment = (
        10
        if family == "second"
        and dict(result.get("second_third_merge") or {}).get("merged") is True
        else 0
    )
    score = base_score + higher_level_adjustment + setup_quality_adjustment
    score = max(0, min(100, score))
    if score >= 80:
        grade, risk_multiplier = "A", 1.0
    elif score >= 60:
        grade, risk_multiplier = "B", 0.5
    else:
        grade, risk_multiplier = "C", 0.25
    trade_mode = "reversal_probe" if family == "first" else "trend_confirmation" if family == "second" else "center_breakout_retest"
    result["analysis_state"] = result["state"] = "TRIGGERED"
    result["execution_authorization"] = event_execution_authorization(result)
    result["actionability"] = {
        "status": "LOCAL_AUDIT_ONLY",
        "reason": "realtime_structural_trigger_pending_human_and_semantic_acceptance",
    }
    result["trigger"] = {
        "status": "TRIGGERED", "signal_id": str(result.get("event_id") or ""),
        "decision_revision": str(decision_revision), "as_of_root_l0_idx": int(as_of_root_l0_idx),
        "signal_grade": grade, "score": score, "risk_multiplier": risk_multiplier,
        "score_breakdown": {
            "base_score": base_score,
            "higher_level_adjustment": higher_level_adjustment,
            "l2_trend_adjustment": l2_trend_adjustment,
            "l2_phase_adjustment": l2_phase_adjustment,
            "l3_l4_strategic_adjustment": strategic_adjustment,
            "setup_quality_adjustment": setup_quality_adjustment,
        },
        "trade_mode": trade_mode,
        "higher_level_policy": "l2_centers_define_regime_segment_defines_phase_l3_l4_size_risk_never_redefine_bsp",
        "l2_context": l2_context,
        "higher_level_context": contexts,
        "locator_confirmation_id": str(dict(result.get("locator_confirmation") or {}).get("confirmation_id") or ""),
        "triggered_at": str(
            result.get("confirmation_known_at")
            or result.get("detected_at")
            or result.get("observed_at")
            or dict(result.get("locator_confirmation") or {}).get("confirmed_at")
            or result.get("event_time")
            or ""
        ),
    }
    result["delivery"] = {
        "status": "LOCAL_AUDIT_PENDING",
        "idempotency_key": str(result.get("event_id") or ""),
        "ea_export_allowed": False,
    }
    result.setdefault("revisions", {})["decision_revision"] = str(decision_revision)
    result["event_revision"] = bsp_event_revision(result)
    return result


__all__ = ["trigger_confirmed_bsp_event"]
