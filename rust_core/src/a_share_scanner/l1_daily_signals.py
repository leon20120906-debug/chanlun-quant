"""Fail-closed daily adapters for official L1 BSP events.

This module projects the existing official L1 producer into reports.  It does
not create a new BSP or relax any structure, nesting, freshness, or causal gate.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from chan_bsp.events import bsp_event_revision, source_fingerprint
from chan_recursive_engine.a_share.kline_cache import parse_datetime

from .internal_trend_proof import (
    internal_front_preconfirmation_verified,
    internal_front_proof_verified,
    verify_parent_bound_internal_front,
)


BUY_CODES = {"1B", "2B", "3B"}
SELL_CODES = {"1S", "2S", "3S"}
FORMAL_ACTIONABILITY = {"ACTIVE", "LOCAL_AUDIT_ONLY"}
TARGET_SCHEMA = "a_share_l1_structural_target_v1"
NEAR_SCHEMA = "a_share_l1_near_confirmation_v1"

_L1_CONFIRMATION_CONTRACT = {
    "1B": ("buy", "down", "first", False),
    "2B": ("buy", "down", "second", True),
    "3B": ("buy", "down", "third", True),
    "1S": ("sell", "up", "first", False),
    "2S": ("sell", "up", "second", True),
    "3S": ("sell", "up", "third", True),
}


def _l1_confirmation_contract(
    event: Mapping[str, Any],
) -> tuple[str, str, str, bool] | None:
    code = str(event.get("bsp_code") or "").upper()
    contract = _L1_CONFIRMATION_CONTRACT.get(code)
    if contract is None:
        return None
    side, direction, family, allow_single_center = contract
    if (
        str(event.get("side") or "").lower() != side
        or str(event.get("bsp_family") or "").lower() != family
    ):
        return None
    return side, direction, family, allow_single_center


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _revision(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _candidate_revision_payload(value: Mapping[str, Any]) -> dict[str, Any]:
    # The scanner adds display-only metadata after construction.  Hash the
    # complete business projection explicitly, so presentation fields cannot
    # invalidate a genuine candidate and newly added unknown fields cannot
    # silently enter (or weaken) the signed meaning.
    business_fields = (
        "schema_version", "source_event", "event_id", "event_revision",
        "base_level", "target_level", "bsp_code", "bsp_family", "side",
        "event_time", "event_price", "critical_leg", "candidate_bucket",
        "analysis_lane",
        "candidate_bucket_label", "signal_kind", "signal_confirmed",
        "formal_bsp", "confirmation_time", "current_price",
        "fractal_confirmation_time", "evidence_confirmation_time",
        "confirmation_time_basis", "confirmation_time_semantics",
        "structural_target", "target_price", "target_space_pct",
        "target_basis", "target_basis_code", "target_status",
        "target_unavailable_reason", "internal_termination_proof",
        "internal_termination_verified", "prediction_readiness",
        "missing_confirmation",
    )
    return {key: deepcopy(value[key]) for key in business_fields if key in value}


def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get("segments") or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _roots(value: Any) -> list[int]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    try:
        roots = [int(item) for item in value]
    except (TypeError, ValueError):
        return []
    return roots if roots == sorted(set(roots)) and roots else []


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx", row.get("segment_idx")))
    except (TypeError, ValueError):
        return -1


def _as_int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _same_price(left: Any, right: Any) -> bool:
    a, b = _finite(left), _finite(right)
    return a is not None and b is not None and math.isclose(a, b, rel_tol=0, abs_tol=1e-8)


def _same_geometry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return (
        str(left.get("t1") or "") == str(right.get("t1") or "")
        and str(left.get("t2") or "") == str(right.get("t2") or "")
        and _same_price(left.get("p1"), right.get("p1"))
        and _same_price(left.get("p2"), right.get("p2"))
    )


def _l0_by_root(bundle: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    rows = _rows(dict(bundle.get("levels") or {}).get("L0"))
    result: dict[int, dict[str, Any]] = {}
    for row in rows:
        for root in _roots(row.get("source_root_l0_segment_indices")):
            if root in result:
                return {}
            result[root] = row
    return result


def _source_rows_for_roots(
    bundle: Mapping[str, Any], roots: Sequence[int]
) -> list[dict[str, Any]]:
    by_root = _l0_by_root(bundle)
    return [by_root[root] for root in roots] if by_root and all(root in by_root for root in roots) else []


def _fingerprint_matches(
    leg: Mapping[str, Any], bundle: Mapping[str, Any]
) -> bool:
    roots = _roots(leg.get("root_l0_segment_indices"))
    rows = _source_rows_for_roots(bundle, roots)
    return bool(rows and str(leg.get("source_fingerprint") or "") == source_fingerprint(rows))


def _bound_l1_segment(
    leg: Mapping[str, Any], bundle: Mapping[str, Any]
) -> dict[str, Any] | None:
    roots = _roots(leg.get("root_l0_segment_indices"))
    if not roots or not _fingerprint_matches(leg, bundle):
        return None
    matches = [
        row
        for row in _rows(dict(bundle.get("levels") or {}).get("L1"))
        if _idx(row) == _idx(leg)
        and _roots(row.get("source_root_l0_segment_indices")) == roots
    ]
    return matches[0] if len(matches) == 1 else None


def _centers(bundle: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    payload = dict(bundle.get("centers_by_level") or {}).get(level) or []
    if isinstance(payload, Mapping):
        payload = payload.get("centers") or []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _center_roots(
    center: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]],
    *, core_only: bool = False,
) -> list[int]:
    indices = (
        center.get("core_segment_indices") or center.get("segment_indices") or []
        if core_only else center.get("segment_indices") or []
    )
    try:
        member_indices = [int(value) for value in indices]
    except (TypeError, ValueError):
        return []
    groups = [_roots(segment_by_idx.get(idx, {}).get("source_root_l0_segment_indices"))
              for idx in member_indices]
    if not groups or any(not group for group in groups):
        return []
    roots = [root for group in groups for root in group]
    if (
        len(roots) != len(set(roots))
        or any(max(left) >= min(right) for left, right in zip(groups, groups[1:]))
        or roots != list(range(roots[0], roots[-1] + 1))
    ):
        return []
    return roots


def _center_levels(
    center: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]
) -> tuple[dict[str, float], list[dict[str, Any]], list[dict[str, Any]]] | None:
    try:
        member_ids = [int(value) for value in center.get("segment_indices") or []]
        core_ids = [int(value) for value in (
            center.get("core_segment_indices") or member_ids[:3]
        )]
    except (TypeError, ValueError):
        return None
    members = [dict(segment_by_idx[idx]) for idx in member_ids if idx in segment_by_idx]
    core = [dict(segment_by_idx[idx]) for idx in core_ids if idx in segment_by_idx]
    member_lows = [_finite(row.get("low")) for row in members]
    core_lows = [_finite(row.get("low")) for row in core]
    core_highs = [_finite(row.get("high")) for row in core]
    if (
        len(members) != len(member_ids) or len(core) != len(core_ids)
        or not members or not core
        or any(value is None for value in [*member_lows, *core_lows, *core_highs])
    ):
        return None
    levels = {
        "DD": min(member_lows),
        "ZD": max(core_lows),
        "ZG": min(core_highs),
    }
    if any(not _same_price(center.get(field.lower()), value) for field, value in levels.items()):
        return None
    return levels, members, core


def _center_parent_matches(
    center: Mapping[str, Any], parent_scope: Mapping[str, Any],
    bundle: Mapping[str, Any],
) -> bool:
    binding = str(parent_scope.get("binding") or "")
    level = str(parent_scope.get("level") or "").upper()
    center_level = str(center.get("parent_level") or "L2").upper()
    if center_level != level:
        return False
    if binding == "final_parent_provenance":
        parents = _rows(dict(bundle.get("levels") or {}).get(level))
        match = [row for row in parents if _idx(row) == _as_int(center.get("parent_segment_idx"))]
        expected_roots = _roots(parent_scope.get("root_l0_segment_indices"))
        return bool(
            len(match) == 1
            and _roots(match[0].get("source_root_l0_segment_indices")) == expected_roots
            and str(parent_scope.get("source_fingerprint") or "")
            == source_fingerprint(_source_rows_for_roots(bundle, expected_roots))
        )
    if binding == "legacy_parent_trend_id":
        return str(center.get("parent_trend_id") or "") == str(
            parent_scope.get("parent_trend_id") or ""
        )
    return False


def _first_buy_center_pair(
    event: Mapping[str, Any], bundle: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    structural = dict(event.get("structural_candidate") or {})
    try:
        previous_end = int(structural.get("previous_center_end_segment_idx"))
        current_end = int(structural.get("current_center_end_segment_idx"))
    except (TypeError, ValueError):
        return None
    centers = _centers(bundle, "L1")
    previous = [row for row in centers if _as_int(row.get("end_seg_idx"), -2) == previous_end]
    current = [row for row in centers if _as_int(row.get("end_seg_idx"), -2) == current_end]
    if len(previous) != 1 or len(current) != 1:
        return None
    l1_by_idx = {_idx(row): row for row in _rows(dict(bundle.get("levels") or {}).get("L1"))}
    previous_roots = _center_roots(previous[0], l1_by_idx)
    current_roots = _center_roots(current[0], l1_by_idx)
    context_roots = sorted(set(
        _center_roots(previous[0], l1_by_idx, core_only=True)
        + _center_roots(current[0], l1_by_idx, core_only=True)
    ))
    parent_scope = dict(structural.get("parent_scope") or {})
    combined = previous_roots + current_roots
    if (
        not previous_roots or not current_roots or not context_roots
        or previous_end >= current_end
        or not _center_parent_matches(previous[0], parent_scope, bundle)
        or not _center_parent_matches(current[0], parent_scope, bundle)
        or str(structural.get("reference_center_source_fingerprint") or "")
        != source_fingerprint(_source_rows_for_roots(bundle, combined))
        or str(structural.get("reference_center_context_fingerprint") or "")
        != source_fingerprint(_source_rows_for_roots(bundle, context_roots))
    ):
        return None
    return previous[0], current[0]


def _native_terminal_binding(
    event: Mapping[str, Any], bundle: Mapping[str, Any], rust_payload: Mapping[str, Any]
) -> tuple[dict[str, Any], int] | None:
    contract = _l1_confirmation_contract(event)
    if contract is None:
        return None
    expected_direction = contract[1]
    locator = dict(event.get("locator_confirmation") or {})
    try:
        terminal_l0_idx = int(locator.get("terminal_leg_segment_idx"))
    except (TypeError, ValueError):
        return None
    l0_matches = [
        row for row in _rows(dict(bundle.get("levels") or {}).get("L0"))
        if _idx(row) == terminal_l0_idx
    ]
    if len(l0_matches) != 1:
        return None
    atom = l0_matches[0]
    roots = _roots(atom.get("source_root_l0_segment_indices"))
    critical_roots = _roots(dict(event.get("critical_leg") or {}).get("root_l0_segment_indices"))
    if (
        str(atom.get("direction") or "").lower() != expected_direction
        or not roots
        or not set(roots).issubset(set(critical_roots))
        or max(roots) != max(critical_roots)
    ):
        return None
    raw = _rows(rust_payload.get("segments"))
    if len(roots) != 1 or not 0 < roots[0] <= len(raw) or not _same_geometry(atom, raw[roots[0] - 1]):
        return None
    native = [
        row for row in _rows(dict(rust_payload.get("terminal_source") or {}).get("segments"))
        if _same_geometry(row, raw[roots[0] - 1])
    ]
    return (atom, _idx(native[0])) if len(native) == 1 and _idx(native[0]) >= 0 else None


def _proof_bound_to_event(
    event: Mapping[str, Any], proof: Mapping[str, Any],
    atom: Mapping[str, Any], native_idx: int,
) -> bool:
    roots = _roots(atom.get("source_root_l0_segment_indices"))
    endpoint = dict(proof.get("endpoint") or {})
    critical_roots = _roots(dict(event.get("critical_leg") or {}).get("root_l0_segment_indices"))
    return bool(
        len(roots) == 1
        and roots[0] in critical_roots
        and _as_int(proof.get("root_l0_segment_index")) == roots[0]
        and _as_int(proof.get("native_parent_segment_idx")) == native_idx
        and parse_datetime(endpoint.get("time")) == parse_datetime(atom.get("t2")) is not None
        and _same_price(endpoint.get("price"), atom.get("p2"))
        and parse_datetime(event.get("event_time")) == parse_datetime(atom.get("t2")) is not None
        and _same_price(event.get("event_price"), atom.get("p2"))
    )


def _candidate_proof_bound(
    candidate: Mapping[str, Any], source: Mapping[str, Any], proof: Mapping[str, Any]
) -> bool:
    roots = _roots(dict(source.get("critical_leg") or {}).get("root_l0_segment_indices"))
    endpoint = dict(proof.get("endpoint") or {})
    return bool(
        roots
        and _as_int(proof.get("root_l0_segment_index")) == max(roots)
        and _as_int(proof.get("native_parent_segment_idx"))
        == _as_int(dict(candidate.get("critical_leg") or {}).get("native_segment_idx"))
        and parse_datetime(endpoint.get("time")) == parse_datetime(source.get("event_time")) is not None
        and _same_price(endpoint.get("price"), source.get("event_price"))
    )


def _candidate_source_fields_match(
    candidate: Mapping[str, Any], source: Mapping[str, Any]
) -> bool:
    return bool(
        candidate.get("event_id") == source.get("event_id")
        and candidate.get("event_revision") == source.get("event_revision")
        and str(candidate.get("base_level") or "").upper()
        == str(source.get("base_level") or "").upper()
        and str(candidate.get("target_level") or "").upper()
        == str(source.get("target_level") or "").upper()
        and str(candidate.get("bsp_code") or "").upper()
        == str(source.get("bsp_code") or "").upper()
        and str(candidate.get("bsp_family") or "").lower()
        == str(source.get("bsp_family") or "").lower()
        and str(candidate.get("side") or "").lower()
        == str(source.get("side") or "").lower()
        and parse_datetime(candidate.get("event_time"))
        == parse_datetime(source.get("event_time")) is not None
        and _same_price(candidate.get("event_price"), source.get("event_price"))
    )


def _formal_confirmation_fields(
    source: Mapping[str, Any], proof: Mapping[str, Any]
) -> dict[str, str] | None:
    fractal = proof.get("endpoint_fractal")
    if not isinstance(fractal, Mapping) or fractal.get("confirmed") is not True:
        return None
    trigger_value = dict(source.get("trigger") or {}).get("triggered_at")
    formed_value = fractal.get("formed_at_time")
    evidence_value = fractal.get("evidence_time")
    trigger_dt = parse_datetime(trigger_value)
    formed_dt = parse_datetime(formed_value)
    evidence_dt = parse_datetime(evidence_value)
    if (
        trigger_dt is None or formed_dt is None or evidence_dt is None
        or evidence_dt < formed_dt
    ):
        return None
    confirmation_value = evidence_value if evidence_dt >= trigger_dt else trigger_value
    return {
        "confirmation_time": str(confirmation_value),
        "fractal_confirmation_time": str(formed_value),
        "evidence_confirmation_time": str(evidence_value),
        "confirmation_time_basis": "LATER_OF_L1_TRIGGER_AND_ENDPOINT_FRACTAL_EVIDENCE",
        "confirmation_time_semantics": "SNAPSHOT_EVIDENCE_AVAILABLE_TIME_NOT_HISTORICAL_FIRST_DISCOVERY",
    }


def _candidate_confirmation_fields_verified(
    candidate: Mapping[str, Any], source: Mapping[str, Any], proof: Mapping[str, Any]
) -> bool:
    expected = _formal_confirmation_fields(source, proof)
    if candidate.get("candidate_bucket") == "watch":
        return bool(
            candidate.get("confirmation_time") == ""
            and candidate.get("fractal_confirmation_time") == ""
            and candidate.get("evidence_confirmation_time") == ""
            and candidate.get("confirmation_time_basis") == "NOT_FORMALLY_CONFIRMED"
            and candidate.get("confirmation_time_semantics")
            == "NEAR_CONFIRMATION_ONLY_NO_FORMAL_CONFIRMATION_TIME"
        )
    return bool(expected is not None and all(candidate.get(key) == value for key, value in expected.items()))


def _official_event_verified(event: Mapping[str, Any], bundle: Mapping[str, Any]) -> bool:
    try:
        contract = _l1_confirmation_contract(event)
        if contract is None:
            return False
        _, expected_direction, _, _ = contract
        if (
            event.get("schema_version") != "chan_bsp_event_v1"
            or str(event.get("target_level") or "").upper() != "L1"
            or str(event.get("locator_level") or "").upper() != "L0"
            or str(event.get("bsp_code") or "").upper()
            not in _L1_CONFIRMATION_CONTRACT
            or str(dict(event.get("structure_evidence") or {}).get("status") or "")
            != "MORPHOLOGY_CONFIRMED"
            or str(event.get("event_revision") or "") != bsp_event_revision(event)
        ):
            return False
        critical = dict(event.get("critical_leg") or {})
        critical_segment = _bound_l1_segment(critical, bundle)
        if (
            critical_segment is None
            or critical_segment.get("is_sure") is not True
            or str(critical_segment.get("direction") or "").lower()
            != expected_direction
        ):
            return False
        locator = dict(event.get("locator_confirmation") or {})
        nested = locator.get("nested_divergence_evidence") or []
        if (
            str(locator.get("status") or "") != "CONFIRMED"
            or _roots(locator.get("critical_parent_root_l0_indices"))
            != _roots(critical.get("root_l0_segment_indices"))
            or not isinstance(nested, Sequence)
            or not nested
            or not all(isinstance(item, Mapping) for item in nested)
            or dict(nested[-1].get("divergence") or {}).get("strict_macd_divergence") is not True
        ):
            return False
        if str(event.get("bsp_family") or "") == "second":
            anchor = dict(event.get("anchor_first_event") or {})
            if not str(anchor.get("event_id") or "") or not str(anchor.get("event_revision") or ""):
                return False
        return True
    except (TypeError, ValueError, OverflowError):
        return False


def _target(
    event: Mapping[str, Any], bundle: Mapping[str, Any], *,
    reference_price: Any, reference_time: Any,
) -> dict[str, Any]:
    price = _finite(reference_price)
    code = str(event.get("bsp_code") or "").upper()
    side = str(event.get("side") or "").lower()
    if side == "sell":
        result = {
            "schema_version": TARGET_SCHEMA,
            "target_level": "L1",
            "bsp_code": code,
            "side": "sell",
            "reference_price": price,
            "reference_time": str(reference_time or ""),
            "status": "UNAVAILABLE",
            "target_price": None,
            "target_space_pct": None,
            "space_direction": "DOWNWARD_SPACE",
            "basis": "持仓退出提醒：不提供做空或收益目标",
            "basis_code": "L1_HOLDING_EXIT_NO_FORWARD_TARGET",
            "conditional_on_confirmation": False,
            "unavailable_reason": "HOLDING_EXIT_SIGNAL_NO_FORWARD_TARGET",
            "selected_evidence": None,
            "reference_candidates": [],
            "original_reference_levels": [],
            "source_event_id": event.get("event_id"),
            "source_event_revision": event.get("event_revision"),
        }
        result["target_revision"] = _revision(result)
        return result
    target_price: float | None = None
    basis_code = ""
    basis = ""
    selected_evidence: dict[str, Any] | None = None
    reference_candidates: list[dict[str, Any]] = []
    original_reference_levels: list[dict[str, Any]] = []
    if code == "2B":
        source_leg = dict(event.get("departure_leg") or {})
        basis_code = "L1_SECOND_BUY_CONFIRMED_DEPARTURE_P2_RETEST"
        basis = "二买：L1已确认首次离开段前高复测参考"
    elif code == "3B":
        source_leg = dict(event.get("leave_leg") or {})
        basis_code = "L1_THIRD_BUY_CONFIRMED_DEPARTURE_P2_RETEST"
        basis = "三买：L1已确认离开段前高复测参考"
    else:
        source_leg = {}
    if source_leg:
        bound = _bound_l1_segment(source_leg, bundle)
        leg_roots = _roots(source_leg.get("root_l0_segment_indices"))
        source_rows = _source_rows_for_roots(bundle, leg_roots)
        bound_p1 = _finite(bound.get("p1")) if bound is not None else None
        bound_p2 = _finite(bound.get("p2")) if bound is not None else None
        bound_low = _finite(bound.get("low")) if bound is not None else None
        bound_high = _finite(bound.get("high")) if bound is not None else None
        if (
            bound is not None
            and bound.get("is_sure") is True
            and str(bound.get("direction") or "").lower() == "up"
            and None not in {bound_p1, bound_p2, bound_low, bound_high}
            and bound_low <= min(bound_p1, bound_p2)
            and bound_high >= max(bound_p1, bound_p2)
            and source_rows
            and all(row.get("is_sure") is True for row in source_rows)
            and str(source_leg.get("source_fingerprint") or "")
            == source_fingerprint(source_rows)
            and parse_datetime(bound.get("t1"))
            == parse_datetime(source_rows[0].get("t1")) is not None
            and parse_datetime(bound.get("t2"))
            == parse_datetime(source_rows[-1].get("t2")) is not None
            and _same_price(bound_p1, source_rows[0].get("p1"))
            and _same_price(bound_p2, source_rows[-1].get("p2"))
        ):
            target_price = bound_p2
            selected_evidence = {
                "kind": "confirmed_l1_departure_p2",
                "field": "p2", "value": target_price,
                "segment_idx": _idx(bound),
                "root_l0_segment_indices": _roots(
                    bound.get("source_root_l0_segment_indices")
                ),
                "source_fingerprint": source_leg.get("source_fingerprint"),
                "t1": bound.get("t1"), "t2": bound.get("t2"),
                "p1": bound_p1, "p2": target_price,
                "low": bound_low, "high": bound_high,
                "direction": "up", "is_sure": True,
                "source_rows": deepcopy(source_rows),
            }
            reference_candidates = [{
                "field": "p2", "price": target_price,
                "passed_by_reference_price": bool(
                    price is None or target_price is None or target_price <= price
                ),
            }]
    elif code == "1B":
        pair = _first_buy_center_pair(event, bundle)
        if pair is not None and price is not None:
            previous_center, center = pair
            structural = dict(event.get("structural_candidate") or {})
            l1_by_idx = {
                _idx(row): row
                for row in _rows(dict(bundle.get("levels") or {}).get("L1"))
            }
            rebuilt = _center_levels(center, l1_by_idx)
            if rebuilt is None:
                levels = {}
                members, core = [], []
            else:
                levels, members, core = rebuilt
            original_reference_levels = [
                {"field": field, "price": value, "is_target_candidate": True,
                 "passed_by_reference_price": bool(value is None or value <= price)}
                for field, value in levels.items()
            ]
            reference_candidates = [dict(row) for row in original_reference_levels]
            above = [(field, value) for field, value in levels.items()
                     if value is not None and value > price]
            selected = min(above, key=lambda item: item[1]) if above else None
            target_price = selected[1] if selected else None
            basis_code = "L1_FIRST_BUY_FINAL_CENTER_NEAREST_UPWARD_REFERENCE"
            basis = "一买：L1末中枢最近向上结构参考"
            if selected:
                selected_evidence = {
                    "kind": "final_center_level", "field": selected[0],
                    "value": selected[1], "center_id": center.get("center_id"),
                    "core_segment_indices": list(center.get("core_segment_indices") or []),
                    "segment_indices": list(center.get("segment_indices") or []),
                    "previous_center_end_segment_idx": structural.get(
                        "previous_center_end_segment_idx"
                    ),
                    "current_center_end_segment_idx": structural.get(
                        "current_center_end_segment_idx"
                    ),
                    "reference_center_source_fingerprint": structural.get(
                        "reference_center_source_fingerprint"
                    ),
                    "reference_center_context_fingerprint": structural.get(
                        "reference_center_context_fingerprint"
                    ),
                    "parent_scope": deepcopy(dict(structural.get("parent_scope") or {})),
                    "current_center_member_segments": deepcopy(members),
                    "current_center_core_segments": deepcopy(core),
                    "reference_center_source_rows": deepcopy(_source_rows_for_roots(
                        bundle,
                        _center_roots(previous_center, l1_by_idx)
                        + _center_roots(center, l1_by_idx),
                    )),
                    "reference_center_context_rows": deepcopy(_source_rows_for_roots(
                        bundle,
                        sorted(set(
                            _center_roots(previous_center, l1_by_idx, core_only=True)
                            + _center_roots(center, l1_by_idx, core_only=True)
                        )),
                    )),
                }
    verified_reference = selected_evidence is not None or bool(reference_candidates)
    status = "AVAILABLE" if price is not None and target_price is not None and target_price > price else "UNAVAILABLE"
    unavailable_reason = None
    if status != "AVAILABLE":
        unavailable_reason = (
            "NO_POSITIVE_DIRECTIONAL_SPACE"
            if price is not None and verified_reference
            else "NO_VERIFIED_FORWARD_L1_REFERENCE"
        )
    result = {
        "schema_version": TARGET_SCHEMA, "target_level": "L1", "bsp_code": code,
        "side": "buy", "reference_price": price, "reference_time": str(reference_time or ""),
        "status": status, "target_price": target_price if status == "AVAILABLE" else None,
        "target_space_pct": round((target_price / price - 1.0) * 100.0, 6)
        if status == "AVAILABLE" and price and target_price else None,
        "space_direction": "UPWARD_SPACE", "basis": basis, "basis_code": basis_code,
        "conditional_on_confirmation": False,
        "unavailable_reason": unavailable_reason,
        "selected_evidence": selected_evidence,
        "reference_candidates": reference_candidates,
        "original_reference_levels": original_reference_levels,
        "source_event_id": event.get("event_id"),
        "source_event_revision": event.get("event_revision"),
    }
    result["target_revision"] = _revision(result)
    return result


def _target_verified(target: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    source_side = str(source.get("side") or "").lower()
    if source_side == "sell":
        expected = {
            "schema_version": TARGET_SCHEMA,
            "target_level": "L1",
            "bsp_code": str(source.get("bsp_code") or "").upper(),
            "side": "sell",
            "reference_price": _finite(target.get("reference_price")),
            "reference_time": str(target.get("reference_time") or ""),
            "status": "UNAVAILABLE",
            "target_price": None,
            "target_space_pct": None,
            "space_direction": "DOWNWARD_SPACE",
            "basis": "持仓退出提醒：不提供做空或收益目标",
            "basis_code": "L1_HOLDING_EXIT_NO_FORWARD_TARGET",
            "conditional_on_confirmation": bool(target.get("conditional_on_confirmation")),
            "unavailable_reason": "HOLDING_EXIT_SIGNAL_NO_FORWARD_TARGET",
            "selected_evidence": None,
            "reference_candidates": [],
            "original_reference_levels": [],
            "source_event_id": source.get("event_id"),
            "source_event_revision": source.get("event_revision"),
        }
        expected["target_revision"] = _revision(expected)
        return dict(target) == expected
    if (
        target.get("schema_version") != TARGET_SCHEMA
        or target.get("target_revision") != _revision(
            {key: value for key, value in target.items() if key != "target_revision"}
        )
        or str(target.get("target_level") or "").upper() != "L1"
        or str(target.get("side") or "").lower() != "buy"
        or str(target.get("bsp_code") or "").upper()
        != str(source.get("bsp_code") or "").upper()
        or target.get("source_event_id") != source.get("event_id")
        or target.get("source_event_revision") != source.get("event_revision")
    ):
        return False
    price = _finite(target.get("reference_price"))
    raw_target = _finite(target.get("target_price"))
    selected = target.get("selected_evidence")
    candidates = target.get("reference_candidates") or []
    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes, bytearray)):
        return False
    code = str(target.get("bsp_code") or "").upper()
    if isinstance(selected, Mapping):
        value = _finite(selected.get("value"))
        if value is None:
            return False
        if code == "1B":
            structural = dict(source.get("structural_candidate") or {})
            members = selected.get("current_center_member_segments") or []
            core = selected.get("current_center_core_segments") or []
            member_by_idx = {
                _idx(dict(row)): dict(row) for row in members if isinstance(row, Mapping)
            }
            try:
                declared_core_ids = [int(value) for value in selected.get(
                    "core_segment_indices"
                ) or []]
            except (TypeError, ValueError):
                declared_core_ids = []
            core_bound_to_members = bool(
                declared_core_ids
                and len(core) == len(declared_core_ids)
                and all(
                    isinstance(row, Mapping)
                    and _idx(dict(row)) == expected_idx
                    and dict(row) == member_by_idx.get(expected_idx)
                    for row, expected_idx in zip(core, declared_core_ids)
                )
            )
            member_lows = [_finite(dict(row).get("low")) for row in members if isinstance(row, Mapping)]
            core_lows = [_finite(dict(row).get("low")) for row in core if isinstance(row, Mapping)]
            core_highs = [_finite(dict(row).get("high")) for row in core if isinstance(row, Mapping)]
            source_rows = selected.get("reference_center_source_rows") or []
            context_rows = selected.get("reference_center_context_rows") or []
            source_by_root: dict[int, Mapping[str, Any]] = {}
            for row in source_rows:
                if not isinstance(row, Mapping):
                    continue
                for root in _roots(row.get("source_root_l0_segment_indices")):
                    source_by_root[root] = row
            members_bound = True
            for member in members:
                roots = _roots(dict(member).get("source_root_l0_segment_indices"))
                rows = [source_by_root[root] for root in roots if root in source_by_root]
                row_lows = [_finite(dict(row).get("low")) for row in rows]
                row_highs = [_finite(dict(row).get("high")) for row in rows]
                if (
                    not roots or len(rows) != len(roots)
                    or dict(member).get("is_sure") is not True
                    or any(dict(row).get("is_sure") is not True for row in rows)
                    or any(value is None for value in [*row_lows, *row_highs])
                    or parse_datetime(dict(member).get("t1"))
                    != parse_datetime(dict(rows[0]).get("t1"))
                    or parse_datetime(dict(member).get("t2"))
                    != parse_datetime(dict(rows[-1]).get("t2"))
                    or not _same_price(dict(member).get("p1"), dict(rows[0]).get("p1"))
                    or not _same_price(dict(member).get("p2"), dict(rows[-1]).get("p2"))
                    or not _same_price(dict(member).get("low"), min(row_lows))
                    or not _same_price(dict(member).get("high"), max(row_highs))
                ):
                    members_bound = False
                    break
            rebuilt_levels = (
                {"DD": min(member_lows), "ZD": max(core_lows), "ZG": min(core_highs)}
                if members and core
                and len(member_lows) == len(members) and len(core_lows) == len(core)
                and len(core_highs) == len(core)
                and all(item is not None for item in [*member_lows, *core_lows, *core_highs])
                else {}
            )
            favorable = [candidate for candidate in candidates
                         if isinstance(candidate, Mapping)
                         and candidate.get("passed_by_reference_price") is False]
            nearest = min(favorable, key=lambda row: _finite(row.get("price")) or float("inf")) if favorable else None
            candidate_map = {
                str(row.get("field") or ""): row
                for row in candidates if isinstance(row, Mapping)
            }
            if (
                selected.get("kind") != "final_center_level"
                or str(selected.get("field") or "") not in {"DD", "ZD", "ZG"}
                or not rebuilt_levels
                or not core_bound_to_members
                or not _same_price(value, rebuilt_levels.get(str(selected.get("field"))))
                or nearest is None
                or nearest.get("field") != selected.get("field")
                or not _same_price(nearest.get("price"), value)
                or set(candidate_map) != {"DD", "ZD", "ZG"}
                or any(
                    not _same_price(candidate_map[field].get("price"), level)
                    or candidate_map[field].get("passed_by_reference_price")
                    is not bool(price is None or level <= price)
                    for field, level in rebuilt_levels.items()
                )
                or selected.get("current_center_end_segment_idx")
                != structural.get("current_center_end_segment_idx")
                or selected.get("previous_center_end_segment_idx")
                != structural.get("previous_center_end_segment_idx")
                or selected.get("reference_center_source_fingerprint")
                != structural.get("reference_center_source_fingerprint")
                or selected.get("reference_center_context_fingerprint")
                != structural.get("reference_center_context_fingerprint")
                or dict(selected.get("parent_scope") or {})
                != dict(structural.get("parent_scope") or {})
                or not list(selected.get("segment_indices") or [])
                or not source_rows or not context_rows
                or not members_bound
                or source_fingerprint(source_rows)
                != structural.get("reference_center_source_fingerprint")
                or source_fingerprint(context_rows)
                != structural.get("reference_center_context_fingerprint")
            ):
                return False
        elif code in {"2B", "3B"}:
            leg = dict(source.get("departure_leg") or {}) if code == "2B" else dict(
                source.get("leave_leg") or {}
            )
            source_rows = selected.get("source_rows") or []
            selected_p1 = _finite(selected.get("p1"))
            selected_p2 = _finite(selected.get("p2"))
            selected_low = _finite(selected.get("low"))
            selected_high = _finite(selected.get("high"))
            if (
                selected.get("kind") != "confirmed_l1_departure_p2"
                or selected.get("field") != "p2"
                or _as_int(selected.get("segment_idx")) != _idx(leg)
                or _roots(selected.get("root_l0_segment_indices"))
                != _roots(leg.get("root_l0_segment_indices"))
                or selected.get("source_fingerprint") != leg.get("source_fingerprint")
                or selected.get("is_sure") is not True
                or str(selected.get("direction") or "").lower() != "up"
                or not _same_price(value, selected.get("p2"))
                or None in {selected_p1, selected_p2, selected_low, selected_high}
                or selected_low > min(selected_p1, selected_p2)
                or selected_high < max(selected_p1, selected_p2)
                or not source_rows
                or any(not isinstance(row, Mapping) or row.get("is_sure") is not True
                       for row in source_rows)
                or sorted({root for row in source_rows for root in _roots(
                    dict(row).get("source_root_l0_segment_indices")
                )}) != _roots(leg.get("root_l0_segment_indices"))
                or source_fingerprint(source_rows) != leg.get("source_fingerprint")
                or parse_datetime(selected.get("t1"))
                != parse_datetime(dict(source_rows[0]).get("t1"))
                or parse_datetime(selected.get("t2"))
                != parse_datetime(dict(source_rows[-1]).get("t2"))
                or not _same_price(selected_p1, dict(source_rows[0]).get("p1"))
                or not _same_price(selected_p2, dict(source_rows[-1]).get("p2"))
                or len(candidates) != 1
                or not isinstance(candidates[0], Mapping)
                or candidates[0].get("field") != "p2"
                or not _same_price(candidates[0].get("price"), selected_p2)
                or candidates[0].get("passed_by_reference_price")
                is not bool(price is None or selected_p2 <= price)
            ):
                return False
        else:
            return False
    if target.get("status") == "AVAILABLE":
        expected_space = round((raw_target / price - 1.0) * 100.0, 6) if price else None
        return bool(
            price is not None and raw_target is not None and raw_target > price
            and isinstance(selected, Mapping)
            and _same_price(raw_target, selected.get("value"))
            and expected_space is not None
            and _same_price(target.get("target_space_pct"), expected_space)
        )
    if (
        target.get("status") != "UNAVAILABLE"
        or raw_target is not None
        or target.get("target_space_pct") is not None
    ):
        return False
    reason = str(target.get("unavailable_reason") or "")
    if reason == "NO_POSITIVE_DIRECTIONAL_SPACE":
        return bool(
            price is not None and candidates
            and all(isinstance(row, Mapping) and row.get("passed_by_reference_price") is True
                    for row in candidates)
        )
    return reason == "NO_VERIFIED_FORWARD_L1_REFERENCE" and not candidates and selected is None


def _candidate_target_verified(candidate: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    target = candidate.get("structural_target")
    return bool(
        isinstance(target, Mapping)
        and _target_verified(target, source)
        and target.get("conditional_on_confirmation")
        is (candidate.get("candidate_bucket") == "watch")
        and _same_price(candidate.get("current_price"), target.get("reference_price"))
        and (
            candidate.get("target_price") is None and target.get("target_price") is None
            or _same_price(candidate.get("target_price"), target.get("target_price"))
        )
        and (
            candidate.get("target_space_pct") is None
            and target.get("target_space_pct") is None
            or _same_price(candidate.get("target_space_pct"), target.get("target_space_pct"))
        )
        and candidate.get("target_basis") == target.get("basis")
        and candidate.get("target_basis_code") == target.get("basis_code")
        and candidate.get("target_status") == target.get("status")
        and candidate.get("target_unavailable_reason") == target.get("unavailable_reason")
    )


def _candidate(
    event: Mapping[str, Any], bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
    *, reference_price: Any, reference_time: Any, near: bool = False,
    proof: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    binding = _native_terminal_binding(event, bundle, rust_payload)
    if binding is None:
        return None
    _, native_idx = binding
    critical = deepcopy(dict(event.get("critical_leg") or {}))
    critical["native_segment_idx"] = native_idx
    target = _target(event, bundle, reference_price=reference_price, reference_time=reference_time)
    if near:
        confirmation_fields = {
            "confirmation_time": "",
            "fractal_confirmation_time": "",
            "evidence_confirmation_time": "",
            "confirmation_time_basis": "NOT_FORMALLY_CONFIRMED",
            "confirmation_time_semantics": "NEAR_CONFIRMATION_ONLY_NO_FORMAL_CONFIRMATION_TIME",
        }
    elif isinstance(proof, Mapping):
        confirmation_fields = _formal_confirmation_fields(event, proof)
        if confirmation_fields is None:
            return None
    else:
        return None
    result = {
        "schema_version": NEAR_SCHEMA if near else "a_share_l1_formal_daily_candidate_v1",
        "source_event": deepcopy(dict(event)),
        "event_id": str(event.get("event_id") or ""),
        "event_revision": str(event.get("event_revision") or ""),
        "symbol": str(event.get("symbol") or ""),
        "base_level": str(event.get("base_level") or ""),
        "target_level": "L1", "bsp_code": str(event.get("bsp_code") or "").upper(),
        "bsp_family": str(event.get("bsp_family") or ""),
        "side": str(event.get("side") or "").lower(),
        "event_time": str(event.get("event_time") or ""),
        "event_price": event.get("event_price"), "critical_leg": critical,
        "analysis_lane": str(event.get("analysis_lane") or "current_growth"),
        "candidate_bucket": "watch" if near else "confirmed",
        "candidate_bucket_label": "临近确认（未正式确认）" if near else "L1正式确认",
        "signal_kind": "l1_bsp_near_confirmation" if near else "l1_official_bsp",
        "signal_confirmed": not near, "formal_bsp": not near,
        **confirmation_fields,
        "current_price": target["reference_price"], "structural_target": target,
        "target_price": target["target_price"], "target_space_pct": target["target_space_pct"],
        "target_basis": target["basis"], "target_basis_code": target["basis_code"],
        "target_status": target["status"], "target_unavailable_reason": target["unavailable_reason"],
    }
    if proof is not None:
        result["internal_termination_proof"] = deepcopy(dict(proof))
        expected_direction = "down" if result["side"] == "buy" else "up"
        result["internal_termination_verified"] = internal_front_proof_verified(
            proof, expected_direction=expected_direction,
            allow_single_center=result["bsp_code"] in {"2B", "3B", "2S", "3S"},
        )
        if near:
            result["prediction_readiness"] = (
                "FORMAL_REGISTRATION_PENDING" if result["internal_termination_verified"]
                else "ENDPOINT_FRACTAL_PENDING"
            )
            result["missing_confirmation"] = [
                "formal_signal_ledger_registration_pending"
                if result["internal_termination_verified"]
                else "internal_front_terminal_fractal_missing"
            ]
            result["formal_bsp"] = False
            result["structural_target"]["conditional_on_confirmation"] = True
            result["structural_target"]["target_revision"] = _revision(
                {key: value for key, value in result["structural_target"].items()
                 if key != "target_revision"}
            )
    if not _target_verified(result["structural_target"], event):
        return None
    result["candidate_revision"] = _revision(_candidate_revision_payload(result))
    return result


def _internal_front_proof(
    event: Mapping[str, Any], bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    contract = _l1_confirmation_contract(event)
    if contract is None:
        return None
    _, direction, _, allow_single_center = contract
    binding = _native_terminal_binding(event, bundle, rust_payload)
    if binding is None:
        return None
    atom, native_idx = binding
    roots = _roots(atom.get("source_root_l0_segment_indices"))
    if len(roots) != 1:
        return None
    proof = verify_parent_bound_internal_front(
        direction=direction, root_l0_segment_index=roots[0], source_atom=atom,
        rust_payload=rust_payload, klines=klines,
        allow_single_center=allow_single_center,
        allow_pending_fractal=True,
    )
    return proof if isinstance(proof, Mapping) and _proof_bound_to_event(
        event, proof, atom, native_idx
    ) else None


def assess_l1_confirmation(
    event: Mapping[str, Any], bundle: Mapping[str, Any],
    rust_payload: Mapping[str, Any], klines: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Apply the shared L1→native L0→stroke→fractal confirmation gate.

    The result contains no market-specific target or reporting policy.  Both
    buy and sell events pass the same source-binding, divergence, endpoint and
    timing checks, with only their expected direction/fractal mirrored.
    """
    contract = _l1_confirmation_contract(event)
    if contract is None:
        return {
            "status": "rejected", "reason": "l1_code_side_family_mismatch",
            "proof": None, "confirmation": None,
        }
    _, direction, _, allow_single_center = contract
    if not _official_event_verified(event, bundle):
        return {
            "status": "rejected", "reason": "outer_or_locator_evidence_rejected",
            "proof": None, "confirmation": None,
        }
    proof = _internal_front_proof(event, bundle, rust_payload, klines)
    if not isinstance(proof, Mapping):
        return {
            "status": "rejected", "reason": "terminal_l0_native_binding_rejected",
            "proof": None, "confirmation": None,
        }
    formal_ready = internal_front_proof_verified(
        proof, expected_direction=direction,
        allow_single_center=allow_single_center,
    )
    endpoint_pending = internal_front_preconfirmation_verified(
        proof, expected_direction=direction,
        allow_single_center=allow_single_center,
    )
    producer_triggered = bool(
        str(event.get("analysis_state") or "") == "TRIGGERED"
        and str(dict(event.get("trigger") or {}).get("status") or "") == "TRIGGERED"
        and dict(event.get("freshness") or {}).get("fresh") is True
        and str(dict(event.get("actionability") or {}).get("status") or "")
        in FORMAL_ACTIONABILITY
    )
    confirmation = _formal_confirmation_fields(event, proof) if formal_ready else None
    if (
        event.get("formal_bsp") is True
        and producer_triggered
        and formal_ready
        and confirmation is not None
    ):
        return {
            "status": "formal", "reason": "l1_and_internal_fractal_confirmed",
            "proof": dict(proof), "confirmation": confirmation,
        }
    registration = dict(event.get("formal_registration_evidence") or {})
    if (
        formal_ready
        and confirmation is not None
        and producer_triggered
        and str(registration.get("status") or "") == "PENDING"
        and registration.get("missing_confirmation")
        == ["formal_signal_ledger_registration_pending"]
    ):
        return {
            "status": "near", "reason": "formal_signal_ledger_registration_pending",
            "proof": dict(proof), "confirmation": None,
        }
    if producer_triggered and endpoint_pending:
        return {
            "status": "near", "reason": "internal_front_terminal_fractal_missing",
            "proof": dict(proof), "confirmation": None,
        }
    reasons = proof.get("reasons") or []
    reason = str(reasons[0]) if reasons else (
        "producer_not_fresh_or_triggered" if not producer_triggered
        else "internal_front_not_ready"
    )
    return {
        "status": "rejected", "reason": reason,
        "proof": dict(proof), "confirmation": None,
    }


def build_l1_daily_signal_bundle(
    *, event_bundle: Mapping[str, Any], bundle: Mapping[str, Any],
    rust_payload: Mapping[str, Any], klines: Sequence[Mapping[str, Any]],
    reference_price: Any, reference_time: Any,
) -> dict[str, Any]:
    formal: list[dict[str, Any]] = []
    near: list[dict[str, Any]] = []
    reason_counts: dict[str, int] = {}
    original_counts = {"buy": 0, "sell": 0}
    reference_dt = parse_datetime(reference_time)
    for raw in event_bundle.get("events") or []:
        if not isinstance(raw, Mapping):
            continue
        side = str(raw.get("side") or "").lower()
        if side not in original_counts:
            continue
        original_counts[side] += 1
        event = dict(raw)
        event_dt = parse_datetime(event.get("event_time"))
        if reference_dt is None or event_dt is None or event_dt.date() != reference_dt.date():
            reason_counts["event_not_on_market_data_date"] = reason_counts.get(
                "event_not_on_market_data_date", 0
            ) + 1
            continue
        assessment = assess_l1_confirmation(
            event, bundle, rust_payload, klines,
        )
        proof = assessment.get("proof")
        if assessment.get("status") == "formal" and isinstance(proof, Mapping):
            projected = _candidate(event, bundle, rust_payload,
                                   reference_price=reference_price,
                                   reference_time=reference_time, proof=proof)
            if projected is not None:
                formal.append(projected)
                continue
        if (
            side == "buy"
            and assessment.get("status") == "near"
            and isinstance(proof, Mapping)
        ):
            projected_near = _candidate(
                event, bundle, rust_payload,
                reference_price=reference_price, reference_time=reference_time,
                near=True, proof=proof,
            )
            if projected_near is not None:
                near.append(projected_near)
                continue
        reason = str(assessment.get("reason") or "internal_front_not_ready")
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    return {"schema_version": "a_share_l1_daily_signal_bundle_v1",
            "recommendation_level": "L1", "formal_signals": formal,
            "prediction_signals": near,
            "diagnostics": {
                            "original_buy_event_count": original_counts["buy"],
                            "original_sell_event_count": original_counts["sell"],
                            "formal_count": len(formal), "near_count": len(near),
                            "rejected_event_count": sum(reason_counts.values()),
                            "rejection_reason_counts": reason_counts}}


def l1_formal_candidate_verified(
    candidate: Mapping[str, Any], *, bundle: Mapping[str, Any] | None = None
) -> bool:
    source = candidate.get("source_event")
    if not isinstance(source, Mapping):
        return False
    if candidate.get("candidate_revision") != _revision(_candidate_revision_payload(candidate)):
        return False
    if source.get("event_revision") != bsp_event_revision(source):
        return False
    if bundle is not None and not _official_event_verified(source, bundle):
        return False
    proof = candidate.get("internal_termination_proof")
    code = str(candidate.get("bsp_code") or "")
    contract = _l1_confirmation_contract(source)
    if contract is None:
        return False
    expected_side, expected_direction, _, allow_single_center = contract
    return (
        candidate.get("schema_version") == "a_share_l1_formal_daily_candidate_v1"
        and candidate.get("target_level") == "L1"
        and candidate.get("event_id") == source.get("event_id")
        and candidate.get("event_revision") == source.get("event_revision")
        and str(candidate.get("side") or "").lower() == expected_side
        and _candidate_source_fields_match(candidate, source)
        and str(candidate.get("symbol") or "").upper()
        == str(source.get("symbol") or "").upper()
        and _roots(dict(candidate.get("critical_leg") or {}).get("root_l0_segment_indices"))
        == _roots(dict(source.get("critical_leg") or {}).get("root_l0_segment_indices"))
        and isinstance(proof, Mapping)
        and _candidate_proof_bound(candidate, source, proof)
        and _candidate_confirmation_fields_verified(candidate, source, proof)
        and _candidate_target_verified(candidate, source)
        and source.get("formal_bsp") is True
        and str(source.get("analysis_state") or "") == "TRIGGERED"
        and str(dict(source.get("trigger") or {}).get("status") or "") == "TRIGGERED"
        and dict(source.get("freshness") or {}).get("fresh") is True
        and str(dict(source.get("actionability") or {}).get("status") or "")
        in FORMAL_ACTIONABILITY
        and internal_front_proof_verified(
            proof,
            expected_direction=expected_direction,
            allow_single_center=allow_single_center,
        )
    )


def l1_near_candidate_verified(candidate: Mapping[str, Any]) -> bool:
    proof = candidate.get("internal_termination_proof")
    source = candidate.get("source_event")
    if (
        not isinstance(proof, Mapping)
        or not isinstance(source, Mapping)
        or candidate.get("schema_version") != NEAR_SCHEMA
        or candidate.get("target_level") != "L1"
        or candidate.get("candidate_revision") != _revision(_candidate_revision_payload(candidate))
        or source.get("event_revision") != bsp_event_revision(source)
        or candidate.get("event_id") != source.get("event_id")
        or candidate.get("event_revision") != source.get("event_revision")
        or not _candidate_source_fields_match(candidate, source)
        or str(candidate.get("symbol") or "").upper()
        != str(source.get("symbol") or "").upper()
        or str(source.get("target_level") or "").upper() != "L1"
        or str(source.get("side") or "").lower() not in {"buy", "sell"}
        or str(dict(source.get("structure_evidence") or {}).get("status") or "")
        != "MORPHOLOGY_CONFIRMED"
        or str(dict(source.get("locator_confirmation") or {}).get("status") or "")
        != "CONFIRMED"
        or _roots(dict(candidate.get("critical_leg") or {}).get("root_l0_segment_indices"))
        != _roots(dict(source.get("critical_leg") or {}).get("root_l0_segment_indices"))
        or not _candidate_proof_bound(candidate, source, proof)
        or not _candidate_confirmation_fields_verified(candidate, source, proof)
        or not _candidate_target_verified(candidate, source)
    ):
        return False
    code = str(candidate.get("bsp_code") or "")
    contract = _l1_confirmation_contract(source)
    if contract is None:
        return False
    _, expected_direction, _, single = contract
    if candidate.get("prediction_readiness") == "FORMAL_REGISTRATION_PENDING":
        registration = dict(source.get("formal_registration_evidence") or {})
        return (
            candidate.get("missing_confirmation") == ["formal_signal_ledger_registration_pending"]
            and str(source.get("analysis_state") or "") == "TRIGGERED"
            and str(dict(source.get("trigger") or {}).get("status") or "") == "TRIGGERED"
            and dict(source.get("freshness") or {}).get("fresh") is True
            and str(dict(source.get("actionability") or {}).get("status") or "")
            in FORMAL_ACTIONABILITY
            and registration.get("status") == "PENDING"
            and registration.get("missing_confirmation")
            == ["formal_signal_ledger_registration_pending"]
            and internal_front_proof_verified(
                proof,
                expected_direction=expected_direction,
                allow_single_center=single,
            )
        )
    return (
        candidate.get("prediction_readiness") == "ENDPOINT_FRACTAL_PENDING"
        and candidate.get("missing_confirmation") == ["internal_front_terminal_fractal_missing"]
        and str(source.get("analysis_state") or "") == "TRIGGERED"
        and str(dict(source.get("trigger") or {}).get("status") or "") == "TRIGGERED"
        and dict(source.get("freshness") or {}).get("fresh") is True
        and str(dict(source.get("actionability") or {}).get("status") or "")
        in FORMAL_ACTIONABILITY
        and internal_front_preconfirmation_verified(
            proof,
            expected_direction=expected_direction,
            allow_single_center=single,
        )
    )


__all__ = ["build_l1_daily_signal_bundle", "l1_formal_candidate_verified",
           "l1_near_candidate_verified"]
