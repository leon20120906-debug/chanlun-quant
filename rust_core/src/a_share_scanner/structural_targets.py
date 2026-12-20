"""Verified L0 Chan-structure reference targets for six BSP classes.

The values produced here are structural retest/rebound references, not fixed
returns, execution prices, or guaranteed profit objectives.  This module does
not change signal classification, confirmation, invalidation, or selection.
"""
from __future__ import annotations

import math
from copy import deepcopy
from datetime import datetime
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.production_api import canonical_revision


SCHEMA = "a_share_l0_structural_target_v1"
POLICY = "chan_l0_verified_structure_reference_v1"
POLICY_VERSION = "v1"

_CODE_META = {
    "1B": ("first", "buy"),
    "1S": ("first", "sell"),
    "2B": ("second", "buy"),
    "2S": ("second", "sell"),
    "3B": ("third", "buy"),
    "3S": ("third", "sell"),
}
_FIRST_FIELDS = {
    "buy": ("DD", "ZD", "ZG"),
    "sell": ("GG", "ZG", "ZD"),
}
_BASIS = {
    "1B": (
        "FIRST_BUY_FINAL_CENTER_NEAREST_UPWARD_REFERENCE",
        "一买：末个中枢的最近向上结构反弹参考（非收益承诺）",
    ),
    "1S": (
        "FIRST_SELL_FINAL_CENTER_NEAREST_DOWNWARD_REFERENCE",
        "一卖：末个中枢的最近向下结构回落参考（非做空收益承诺）",
    ),
    "2B": (
        "SECOND_BUY_CONFIRMED_DEPARTURE_P2_RETEST",
        "二买：已确认首次反弹段前高复测参考（非收益承诺）",
    ),
    "2S": (
        "SECOND_SELL_CONFIRMED_DEPARTURE_P2_RETEST",
        "二卖：已确认首次回落段前低复测参考（非做空收益承诺）",
    ),
    "3B": (
        "THIRD_BUY_CONFIRMED_DEPARTURE_P2_RETEST",
        "三买：已确认离开段前高复测参考（非收益承诺）",
    ),
    "3S": (
        "THIRD_SELL_CONFIRMED_DEPARTURE_P2_RETEST",
        "三卖：已确认离开段前低复测参考（非做空收益承诺）",
    ),
}


def _positive_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _integer_indices(value: Any) -> list[int] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or not value:
        return None
    result: list[int] = []
    try:
        for item in value:
            if isinstance(item, bool):
                return None
            index = int(item)
            if float(item) != index:
                return None
            result.append(index)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result == sorted(set(result)) else None


def _normalized_time(value: Any) -> tuple[datetime | None, str | None]:
    parsed = parse_datetime(value)
    if parsed is None:
        return None, None
    return parsed, parsed.strftime("%Y-%m-%d %H:%M:%S")


def _same_price(left: Any, right: Any) -> bool:
    left_number = _positive_number(left)
    right_number = _positive_number(right)
    return (
        left_number is not None
        and right_number is not None
        and math.isclose(left_number, right_number, rel_tol=0, abs_tol=1e-8)
    )


def _verified_source_lane(event: Mapping[str, Any]) -> str | None:
    # Lazy imports prevent a circular import when report/scanner modules attach
    # targets to freshly created prediction or formal events.
    from .l0_predictions import prediction_event_verified

    if prediction_event_verified(event):
        return "prediction"
    from .fractal_bsp import fractal_signal_verified

    if fractal_signal_verified(event):
        return "formal"
    return None


def _proof_for(event: Mapping[str, Any], lane: str, family: str) -> Mapping[str, Any] | None:
    if lane == "prediction":
        proof = event.get("structure_proof")
    else:
        evidence = event.get("signal_evidence")
        if not isinstance(evidence, Mapping):
            return None
        proof = evidence.get("outer" if family == "first" else "structure")
    return proof if isinstance(proof, Mapping) else None


def _target_payload(target: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in target.items() if key != "target_revision"}


def _finalize(target: dict[str, Any]) -> dict[str, Any]:
    target["target_revision"] = canonical_revision(_target_payload(target))
    return target


def _base_target(
    event: Mapping[str, Any],
    *,
    lane: str | None,
    reference_price: float | None,
    reference_time: str | None,
    proof_revision: str | None,
) -> dict[str, Any]:
    code = str(event.get("bsp_code") or "")
    side = str(event.get("side") or "")
    basis_code, basis = _BASIS.get(code, ("UNSUPPORTED_BSP_CODE", "无可用结构目标"))
    direction = "UPWARD_SPACE" if side == "buy" else "DOWNWARD_SPACE"
    return {
        "schema_version": SCHEMA,
        "policy": POLICY,
        "policy_version": POLICY_VERSION,
        "source_event_id": event.get("event_id"),
        "source_event_revision": event.get("event_revision"),
        "source_proof_revision": proof_revision,
        "source_lane": lane,
        "target_level": "L0",
        "bsp_code": code,
        "side": side,
        "reference_price": reference_price,
        "reference_time": reference_time,
        "status": "UNAVAILABLE",
        "target_price": None,
        "target_space_pct": None,
        "space_direction": direction,
        "space_interpretation": (
            "向上结构空间，不代表保证收益"
            if side == "buy"
            else "向下结构空间，不等同做空收益"
        ),
        "basis": basis,
        "basis_code": basis_code,
        "selected_evidence": None,
        "original_reference_levels": [],
        "reference_candidates": [],
        "conditional_on_confirmation": lane == "prediction",
        "target_condition": (
            "PREDICTION_REQUIRES_FORMAL_CONFIRMATION"
            if lane == "prediction"
            else "FORMAL_SIGNAL_STRUCTURE_REFERENCE"
        ),
        "unavailable_reason": None,
    }


def _unavailable(target: dict[str, Any], reason: str) -> dict[str, Any]:
    target["unavailable_reason"] = reason
    return _finalize(target)


def _space_pct(side: str, reference_price: float, target_price: float) -> float:
    try:
        raw = (
            (target_price / reference_price - 1.0) * 100.0
            if side == "buy"
            else (1.0 - target_price / reference_price) * 100.0
        )
    except OverflowError:
        return math.nan
    return round(raw, 4) if math.isfinite(raw) else math.nan


def _available(
    target: dict[str, Any],
    *,
    target_price: float,
    selected_evidence: Mapping[str, Any],
) -> dict[str, Any]:
    reference_price = target["reference_price"]
    side = target["side"]
    space = _space_pct(side, reference_price, target_price)
    if not math.isfinite(space):
        return _unavailable(target, "TARGET_SPACE_NONFINITE")
    if space <= 0:
        return _unavailable(target, "NO_POSITIVE_DIRECTIONAL_SPACE")
    target.update(
        status="AVAILABLE",
        target_price=target_price,
        target_space_pct=space,
        selected_evidence=dict(selected_evidence),
        unavailable_reason=None,
    )
    return _finalize(target)


def _derive_first(
    target: dict[str, Any], proof: Mapping[str, Any]
) -> dict[str, Any]:
    centers = proof.get("centers")
    if not isinstance(centers, Sequence) or isinstance(centers, (str, bytes)) or not centers:
        return _unavailable(target, "FINAL_CENTER_EVIDENCE_MISSING")
    front_indices = _integer_indices(proof.get("front_segment_indices"))
    if front_indices is None:
        return _unavailable(target, "FINAL_CENTER_FRONT_DOMAIN_INVALID")
    front_domain = set(front_indices)

    temporal_centers: list[tuple[tuple[int, int, int, int], Mapping[str, Any], list[int], list[int]]] = []
    for center in centers:
        if not isinstance(center, Mapping):
            return _unavailable(target, "FINAL_CENTER_EVIDENCE_INVALID")
        members = _integer_indices(center.get("segment_indices"))
        core = _integer_indices(center.get("core_segment_indices"))
        if members is None or core is None:
            return _unavailable(target, "FINAL_CENTER_TEMPORAL_IDENTITY_INVALID")
        if not set(core).issubset(members) or not set(members).issubset(front_domain):
            return _unavailable(target, "FINAL_CENTER_FRONT_DOMAIN_INVALID")
        temporal_centers.append(
            ((max(members), max(core), min(members), min(core)), center, members, core)
        )
    _, center, members, core = max(temporal_centers, key=lambda row: row[0])

    levels: dict[str, float] = {}
    for field in ("DD", "ZD", "ZG", "GG"):
        value = _positive_number(center.get(field.lower()))
        if value is None:
            return _unavailable(target, "FINAL_CENTER_LEVELS_INVALID")
        levels[field] = value
    if not (levels["DD"] <= levels["ZD"] <= levels["ZG"] <= levels["GG"]):
        return _unavailable(target, "FINAL_CENTER_LEVELS_INVALID")

    side = target["side"]
    gate = proof.get("current_center_extreme_gate")
    expected_boundary = "DD" if side == "buy" else "GG"
    if (
        not isinstance(gate, Mapping)
        or center.get("center_id") is None
        or gate.get("center_id") != center.get("center_id")
        or str(gate.get("boundary_name") or "").upper() != expected_boundary
        or not _same_price(gate.get("boundary_price"), levels[expected_boundary])
        or gate.get("operator") != ("<" if side == "buy" else ">")
    ):
        return _unavailable(target, "FINAL_CENTER_GATE_MISMATCH")
    reference_price = target["reference_price"]
    ordered_fields = _FIRST_FIELDS[side]
    original_levels = []
    for field in ("DD", "ZD", "ZG", "GG"):
        favorable = levels[field] > reference_price if side == "buy" else levels[field] < reference_price
        original_levels.append(
            {
                "field": field,
                "price": levels[field],
                "is_target_candidate": field in ordered_fields,
                "passed_by_reference_price": not favorable,
            }
        )
    candidates = []
    for priority, field in enumerate(ordered_fields):
        price = levels[field]
        favorable = price > reference_price if side == "buy" else price < reference_price
        candidates.append(
            {
                "field": field,
                "price": price,
                "priority": priority,
                "passed_by_reference_price": not favorable,
                "directional_distance": abs(price - reference_price),
            }
        )
    target["original_reference_levels"] = original_levels
    target["reference_candidates"] = candidates
    favorable_candidates = [row for row in candidates if not row["passed_by_reference_price"]]
    if not favorable_candidates:
        return _unavailable(target, "NO_POSITIVE_DIRECTIONAL_SPACE")
    selected = min(
        favorable_candidates,
        key=lambda row: (row["directional_distance"], row["priority"]),
    )
    return _available(
        target,
        target_price=selected["price"],
        selected_evidence={
            "kind": "final_center_level",
            "field": selected["field"],
            "value": selected["price"],
            "center_id": center.get("center_id"),
            "core_segment_indices": core,
            "segment_indices": members,
        },
    )


def _derive_departure(
    target: dict[str, Any], proof: Mapping[str, Any]
) -> dict[str, Any]:
    structure = proof.get("structure")
    leg = structure.get("departure_leg") if isinstance(structure, Mapping) else None
    if not isinstance(leg, Mapping):
        return _unavailable(target, "DEPARTURE_LEG_EVIDENCE_MISSING")
    if leg.get("is_sure") is not True:
        return _unavailable(target, "DEPARTURE_LEG_NOT_CONFIRMED")

    p1 = _positive_number(leg.get("p1"))
    p2 = _positive_number(leg.get("p2"))
    low = _positive_number(leg.get("low"))
    high = _positive_number(leg.get("high"))
    if None in {p1, p2, low, high} or low > min(p1, p2) or high < max(p1, p2):
        return _unavailable(target, "DEPARTURE_LEG_PRICES_INVALID")
    t1, t1_text = _normalized_time(leg.get("t1"))
    t2, t2_text = _normalized_time(leg.get("t2"))
    reference_time, _ = _normalized_time(target["reference_time"])
    if t1 is None or t2 is None or t1 > t2:
        return _unavailable(target, "DEPARTURE_LEG_TIME_INVALID")
    if reference_time is None or t2 > reference_time:
        return _unavailable(target, "DEPARTURE_LEG_AFTER_REFERENCE_TIME")

    side = target["side"]
    expected_direction = "up" if side == "buy" else "down"
    if str(leg.get("direction") or "").lower() != expected_direction:
        return _unavailable(target, "DEPARTURE_LEG_DIRECTION_INVALID")
    if (side == "buy" and p2 <= p1) or (side == "sell" and p2 >= p1):
        return _unavailable(target, "DEPARTURE_LEG_PRICE_DIRECTION_INVALID")

    favorable = p2 > target["reference_price"] if side == "buy" else p2 < target["reference_price"]
    reference_row = {
        "field": "p2",
        "price": p2,
        "passed_by_reference_price": not favorable,
        "directional_distance": abs(p2 - target["reference_price"]),
    }
    target["original_reference_levels"] = [reference_row]
    target["reference_candidates"] = [dict(reference_row, priority=0)]
    if not favorable:
        return _unavailable(target, "NO_POSITIVE_DIRECTIONAL_SPACE")
    return _available(
        target,
        target_price=p2,
        selected_evidence={
            "kind": "confirmed_departure_leg",
            "field": "p2",
            "value": p2,
            "segment_idx": leg.get("segment_idx"),
            "root_l0_segment_indices": list(leg.get("root_l0_segment_indices") or []),
            "t1": t1_text,
            "t2": t2_text,
            "as_of": target["reference_time"],
        },
    )


def derive_structural_target(
    source_event: Mapping[str, Any],
    *,
    reference_price: Any,
    reference_time: Any,
) -> dict[str, Any]:
    """Derive an independently hashed target from one verified raw event."""

    event = source_event if isinstance(source_event, Mapping) else {}
    lane = _verified_source_lane(event) if event else None
    code = str(event.get("bsp_code") or "")
    expected = _CODE_META.get(code)
    price = _positive_number(reference_price)
    reference_dt, time_text = _normalized_time(reference_time)
    proof: Mapping[str, Any] | None = None
    proof_revision: str | None = None
    if lane is not None and expected is not None:
        proof = _proof_for(event, lane, expected[0])
        if proof is not None and isinstance(proof.get("proof_revision"), str):
            proof_revision = str(proof.get("proof_revision"))
    target = _base_target(
        event,
        lane=lane,
        reference_price=price,
        reference_time=time_text,
        proof_revision=proof_revision,
    )
    if lane is None:
        return _unavailable(target, "SOURCE_EVENT_NOT_VERIFIED")
    if expected is None or str(event.get("side") or "") != expected[1]:
        return _unavailable(target, "BSP_CODE_SIDE_INVALID")
    if price is None:
        return _unavailable(target, "REFERENCE_PRICE_INVALID")
    if time_text is None:
        return _unavailable(target, "REFERENCE_TIME_INVALID")
    if proof is None or not proof_revision:
        return _unavailable(target, "STRUCTURE_PROOF_MISSING")
    event_dt, _ = _normalized_time(event.get("event_time"))
    if event_dt is None:
        return _unavailable(target, "SOURCE_EVENT_TIME_INVALID")
    if reference_dt < event_dt:
        return _unavailable(target, "REFERENCE_TIME_BEFORE_SOURCE_EVENT")
    if event.get("market_data_time") not in (None, ""):
        market_dt, _ = _normalized_time(event.get("market_data_time"))
        if market_dt is None:
            return _unavailable(target, "SOURCE_MARKET_DATA_TIME_INVALID")
        if reference_dt < market_dt:
            return _unavailable(target, "REFERENCE_TIME_BEFORE_MARKET_DATA_TIME")
    if lane == "formal":
        for field in ("fractal_confirmation_time", "signal_time", "confirmation_time"):
            if event.get(field) in (None, ""):
                continue
            evidence_dt, _ = _normalized_time(event.get(field))
            if evidence_dt is None:
                return _unavailable(target, "SOURCE_FORMAL_MARKET_TIME_INVALID")
            if reference_dt < evidence_dt:
                return _unavailable(target, "REFERENCE_TIME_BEFORE_FORMAL_CONFIRMATION")
    return (
        _derive_first(target, proof)
        if expected[0] == "first"
        else _derive_departure(target, proof)
    )


def _candidate_source_bound(candidate: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    for key in ("event_id", "event_revision", "bsp_code", "side", "symbol"):
        if not candidate.get(key) or candidate.get(key) != source.get(key):
            return False
    candidate_time, _ = _normalized_time(candidate.get("event_time"))
    source_time, _ = _normalized_time(source.get("event_time"))
    return (
        candidate_time is not None
        and candidate_time == source_time
        and _same_price(candidate.get("event_price"), source.get("event_price"))
    )


def attach_structural_target(
    candidate: Mapping[str, Any],
    *,
    source_event: Mapping[str, Any] | None = None,
    reference_price: Any = None,
    reference_time: Any = None,
) -> dict[str, Any]:
    """Return a copy of *candidate* with a verified structural target attached."""

    if not isinstance(candidate, Mapping):
        raise TypeError("candidate must be a mapping")
    source = source_event if source_event is not None else candidate
    if not isinstance(source, Mapping) or not _candidate_source_bound(candidate, source):
        raise ValueError("candidate/source event binding mismatch")
    if reference_price is None:
        reference_price = source.get("current_price")
        if reference_price is None:
            reference_price = candidate.get("current_price")
    if reference_time is None:
        reference_time = source.get("market_data_time")
        if reference_time is None:
            reference_time = candidate.get("market_data_time")
    normalized_reference = _positive_number(reference_price)
    if source.get("current_price") is not None and not _same_price(
        source.get("current_price"), normalized_reference
    ):
        raise ValueError("source/reference current price mismatch")
    if candidate.get("current_price") is not None and not _same_price(
        candidate.get("current_price"), normalized_reference
    ):
        raise ValueError("candidate/reference current price mismatch")
    target = derive_structural_target(
        source,
        reference_price=reference_price,
        reference_time=reference_time,
    )
    result = dict(candidate)
    result["current_price"] = target["reference_price"]
    result["structural_target"] = deepcopy(target)
    result["target_price"] = target["target_price"]
    result["target_space_pct"] = target["target_space_pct"]
    result["target_basis"] = target["basis"]
    return result


def structural_target_verified(
    target: Mapping[str, Any],
    *,
    source_event: Mapping[str, Any],
    reference_price: Any = None,
    reference_time: Any = None,
) -> bool:
    """Recompute the target from source evidence and compare the full object."""

    if not isinstance(target, Mapping) or not isinstance(source_event, Mapping):
        return False
    if reference_price is None:
        reference_price = source_event.get("current_price")
        if reference_price is None:
            return False
    elif source_event.get("current_price") is not None and not _same_price(
        source_event.get("current_price"), reference_price
    ):
        return False
    if reference_time is None:
        reference_time = target.get("reference_time")
    expected = derive_structural_target(
        source_event,
        reference_price=reference_price,
        reference_time=reference_time,
    )
    return dict(target) == expected


def attached_structural_target_verified(
    candidate: Mapping[str, Any],
    *,
    source_event: Mapping[str, Any] | None = None,
) -> bool:
    """Verify event binding, recomputed nested target, and report mirror fields."""

    if not isinstance(candidate, Mapping):
        return False
    source = source_event if source_event is not None else candidate
    target = candidate.get("structural_target")
    if (
        not isinstance(source, Mapping)
        or not isinstance(target, Mapping)
        or not _candidate_source_bound(candidate, source)
        or not _same_price(candidate.get("current_price"), target.get("reference_price"))
        or (
            source.get("current_price") is not None
            and not _same_price(source.get("current_price"), target.get("reference_price"))
        )
        or not structural_target_verified(
            target,
            source_event=source,
            reference_price=candidate.get("current_price"),
            reference_time=target.get("reference_time"),
        )
    ):
        return False
    return (
        candidate.get("target_price") == target.get("target_price")
        and candidate.get("target_space_pct") == target.get("target_space_pct")
        and candidate.get("target_basis") == target.get("basis")
    )


__all__ = [
    "SCHEMA",
    "POLICY",
    "POLICY_VERSION",
    "derive_structural_target",
    "attach_structural_target",
    "structural_target_verified",
    "attached_structural_target_verified",
]
