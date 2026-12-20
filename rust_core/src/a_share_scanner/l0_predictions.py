"""Revocable six-class L0 predictions from the authoritative current frontier.

Predictions reuse the same type-specific structure proofs as formal BSPs.  They
never relax a source, role, center, boundary, or return gate.  The only omitted
fact is the bound internal termination/fractal proof that promotes a prediction
to the formal signal lane.
"""
from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
from chan_recursive_engine.production_api import canonical_revision

from . import fractal_bsp
from .internal_trend_proof import (
    internal_front_preconfirmation_verified,
    verify_parent_bound_internal_front,
)


SCHEMA = "a_share_l0_six_class_predictions_v1"
STATE_SCHEMA = "a_share_l0_six_class_prediction_state_v1"
POLICY = "formal_structure_front_without_internal_termination_v1"
LABELS = {"1B": "一买预测", "1S": "一卖预测", "2B": "二买预测",
          "2S": "二卖预测", "3B": "三买预测", "3S": "三卖预测"}
CODE_FAMILY = {"1B": ("first", "buy"), "1S": ("first", "sell"),
               "2B": ("second", "buy"), "2S": ("second", "sell"),
               "3B": ("third", "buy"), "3S": ("third", "sell")}


def prediction_revision() -> str:
    digest = hashlib.sha256()
    for source in (__file__, fractal_bsp.__file__):
        digest.update(Path(source).read_bytes())
    return "sha256:" + digest.hexdigest()


def _prediction_evidence_payload(event: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": event.get("schema_version"),
        "rule_version": event.get("rule_version"),
        "prediction_revision": event.get("prediction_revision"),
        "policy": event.get("policy"),
        "event_id": event.get("event_id"),
        "symbol": event.get("symbol"),
        "base_level": event.get("base_level"),
        "bsp_code": event.get("bsp_code"),
        "bsp_family": event.get("bsp_family"),
        "side": event.get("side"),
        "target_level": event.get("target_level"),
        "signal_kind": event.get("signal_kind"),
        "analysis_state": event.get("analysis_state"),
        "analysis_lane": event.get("analysis_lane"),
        "candidate_bucket": event.get("candidate_bucket"),
        "recommendation_status": event.get("recommendation_status"),
        "signal_confirmed": event.get("signal_confirmed"),
        "formal_bsp": event.get("formal_bsp"),
        "formal_completion": event.get("formal_completion"),
        "movement_complete_required": event.get("movement_complete_required"),
        "execution_claimed": event.get("execution_claimed"),
        "is_prospective": event.get("is_prospective"),
        "event_time": event.get("event_time"),
        "event_price": event.get("event_price"),
        "endpoint_revision": event.get("endpoint_revision"),
        "state_record_id": event.get("state_record_id"),
        "market_data_time": event.get("market_data_time"),
        "market_data_bar_count": event.get("market_data_bar_count"),
        "invalidation": event.get("invalidation"),
        "trigger_conditions": event.get("trigger_conditions"),
        "internal_termination_proof": event.get("internal_termination_proof"),
        "internal_termination_verified": event.get("internal_termination_verified"),
        "missing_confirmation": event.get("missing_confirmation"),
        "prediction_readiness": event.get("prediction_readiness"),
        "critical_leg": event.get("critical_leg"),
        "source_binding": event.get("source_binding"),
        "structure_proof": event.get("structure_proof"),
    }


def _expected_invalidation(*, family: str, side: str, event_price: Any,
                           proof: Mapping[str, Any]) -> tuple[float, str]:
    details = proof.get("structure") or {}
    boundary = (
        float(event_price) if family == "first"
        else float(details["first_extreme"]) if family == "second"
        else float(details["center_zg" if side == "buy" else "center_zd"])
    )
    if not math.isfinite(boundary):
        raise ValueError("prediction_invalidation_boundary_invalid")
    return boundary, "<" if side == "buy" else ">"


def _native_closed_row_binding(native: Mapping[str, Any],
                               rows: Sequence[Mapping[str, Any]]) -> bool:
    try:
        begin = int(native["begin_bar_idx"])
        end = int(native["end_bar_idx"])
        return (
            0 <= begin <= end < len(rows)
            and parse_datetime(native.get("t1"))
                == parse_datetime(rows[begin].get("time")) is not None
            and parse_datetime(native.get("t2"))
                == parse_datetime(rows[end].get("time")) is not None
        )
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return False


def prediction_event_verified(event: Mapping[str, Any]) -> bool:
    """Recognize only this module's hard-bound, non-formal prediction events."""
    if not isinstance(event, Mapping):
        return False
    code = str(event.get("bsp_code") or "")
    expected = CODE_FAMILY.get(code)
    if expected is None:
        return False
    family, side = expected
    proof = event.get("structure_proof") or {}
    endpoint = proof.get("endpoint") or {}
    critical = event.get("critical_leg") or {}
    binding = event.get("source_binding") or {}
    invalidation = event.get("invalidation") or {}
    expected_atom = proof.get("terminal_atom_idx" if family == "first" else "critical_atom_idx")
    proof_schema = (fractal_bsp.OUTER_PROOF_SCHEMA if family == "first"
                    else fractal_bsp.STRUCTURE_PROOF_SCHEMA)
    try:
        roots = [int(value) for value in critical.get("root_l0_segment_indices") or []]
        event_time = parse_datetime(event.get("event_time"))
        market_time = parse_datetime(event.get("market_data_time"))
        native_begin = int(binding.get("native_begin_bar_idx"))
        native_end = int(binding.get("native_end_bar_idx"))
        bar_count = int(event.get("market_data_bar_count"))
        boundary, boundary_operator = _expected_invalidation(
            family=family, side=side, event_price=event.get("event_price"), proof=proof)
        expected_triggers = [
            {
                "first": "outer_trend_structure_remains_valid",
                "second": "formal_first_anchor_and_first_return_structure_remain_valid",
                "third": "center_departure_and_first_return_structure_remain_valid",
            }[family],
            "bound_internal_termination_at_same_endpoint",
            f"confirmed_{'bottom' if side == 'buy' else 'top'}_fractal_at_same_endpoint",
            "formal_signal_ledger_registration",
        ]
        internal_verified = event.get("internal_termination_verified")
        internal_proof = event.get("internal_termination_proof")
        missing = event.get("missing_confirmation")
        readiness = event.get("prediction_readiness")
        if internal_verified is True:
            internal_stage_valid = (
                isinstance(internal_proof, Mapping)
                and internal_proof.get("verified") is True
                and missing == ["formal_signal_ledger_registration_pending"]
                and readiness == "FORMAL_REGISTRATION_PENDING"
            )
        elif internal_verified is False:
            internal_stage_valid = (
                isinstance(internal_proof, Mapping)
                and internal_proof.get("verified") is not True
                and isinstance(missing, list) and bool(missing)
                and (
                    readiness == "INTERNAL_TERMINATION_PENDING"
                    or (
                        readiness == "ENDPOINT_FRACTAL_PENDING"
                        and missing == ["internal_front_terminal_fractal_missing"]
                        and internal_front_preconfirmation_verified(
                            internal_proof,
                            expected_direction="down" if side == "buy" else "up",
                            allow_single_center=family in {"second", "third"},
                        )
                    )
                )
            )
        else:
            internal_stage_valid = (
                internal_verified is None and internal_proof is None
                and missing is None and readiness is None
            )
        production_proof_verified = (
            fractal_bsp._outer_proof_verified(
                proof, expected_direction="down" if side == "buy" else "up")
            if family == "first" else
            fractal_bsp._structure_proof_verified(
                proof, expected_family=family,
                expected_direction="down" if side == "buy" else "up")
        )
        verified = (
            event.get("schema_version") == SCHEMA
            and event.get("rule_version") == RULE_VERSION
            and event.get("prediction_revision") == prediction_revision()
            and event.get("policy") == POLICY
            and event.get("state_record_id") == _state_record_id(
                str(event.get("event_id") or ""), str(event.get("endpoint_revision") or ""))
            and event.get("signal_kind") == "bsp_prediction"
            and event.get("analysis_lane") == "stock_l0_six_class_prediction"
            and event.get("target_level") == "L0"
            and event.get("bsp_family") == family
            and event.get("side") == side
            and event.get("candidate_bucket") == "watch"
            and event.get("is_prospective") is True
            and event.get("signal_confirmed") is False
            and event.get("formal_bsp") is False
            and event.get("formal_completion") is False
            and event.get("movement_complete_required") is False
            and event.get("execution_claimed") is False
            and event_time is not None and market_time is not None
            and event_time <= market_time
            and 0 <= native_begin <= native_end < bar_count
            and parse_datetime(binding.get("native_t1")) is not None
            and parse_datetime(binding.get("native_t1")) <= event_time
            and parse_datetime(binding.get("native_t2")) == event_time
            and proof.get("schema_version") == proof_schema
            and proof.get("verified") is True
            and production_proof_verified is True
            and proof.get("direction") == ("down" if side == "buy" else "up")
            and (family == "first" or proof.get("family") == family)
            and proof.get("formal_completion") is False
            and proof.get("movement_complete_required") is False
            and isinstance(proof.get("proof_revision"), str)
            and bool(proof.get("proof_revision"))
            and int(critical.get("segment_idx")) == int(expected_atom)
            and len(roots) == 1
            and int(binding.get("root_l0_segment_index")) == roots[0]
            and int(binding.get("native_segment_idx")) == int(critical.get("native_segment_idx"))
            and int(binding.get("source_atom_idx")) == int(expected_atom)
            and parse_datetime(binding.get("endpoint_time")) == parse_datetime(event.get("event_time"))
            and fractal_bsp._same_price(binding.get("endpoint_price"), event.get("event_price"))
            and parse_datetime(endpoint.get("time")) == parse_datetime(event.get("event_time"))
            and fractal_bsp._same_price(endpoint.get("price"), event.get("event_price"))
            and invalidation.get("rule") == "prediction_structure_boundary_broken"
            and invalidation.get("operator") == boundary_operator
            and fractal_bsp._same_price(invalidation.get("price"), boundary)
            and event.get("trigger_conditions") == expected_triggers
            and internal_stage_valid
            and event.get("evidence_hash") == canonical_revision(
                _prediction_evidence_payload(event))
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return bool(verified)


def _time(row: Mapping[str, Any]) -> str:
    return str(row.get("closed_at") or row.get("time") or "")


def _prefix_proof(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    values = [[_time(row), *(row.get(key) for key in ("open", "high", "low", "close", "volume"))]
              for row in rows]
    return {
        "first_time": values[0][0] if values else "",
        "last_time": values[-1][0] if values else "",
        "bar_count": len(values),
        "digest": canonical_revision(values),
    }


def _validated_previous_state(
    previous: Mapping[str, Any] | None, *, rows: Sequence[Mapping[str, Any]],
    symbol: str, base_level: str, revision: str,
) -> dict[str, Any] | None:
    prior = previous if isinstance(previous, Mapping) else {}
    proof = prior.get("prefix_proof") or {}
    retained = [row for row in rows if proof.get("first_time", "") <= _time(row) <= proof.get("last_time", "")]
    try:
        prior_last = parse_datetime(proof.get("last_time"))
        current_last = parse_datetime(_time(rows[-1])) if rows else None
    except (TypeError, ValueError, OverflowError):
        prior_last = current_last = None
    usable = (
        prior.get("schema_version") == STATE_SCHEMA
        and prior.get("rule_version") == RULE_VERSION
        and prior.get("prediction_revision") == revision
        and str(prior.get("symbol") or "").upper() == str(symbol).upper()
        and str(prior.get("base_level") or "").upper() == str(base_level).upper()
        and bool(retained) and _prefix_proof(retained) == proof
        and prior_last is not None and current_last is not None and prior_last <= current_last
    ) if rows else False
    return deepcopy(dict(prior)) if usable else None


def _previous_records(previous: Mapping[str, Any] | None, *, rows: Sequence[Mapping[str, Any]],
                      symbol: str, base_level: str, revision: str) -> dict[str, dict[str, Any]]:
    state = _validated_previous_state(
        previous, rows=rows, symbol=symbol, base_level=base_level, revision=revision)
    return ({str(key): deepcopy(dict(value))
             for key, value in ((state or {}).get("records") or {}).items()
             if isinstance(value, Mapping)})


def _cold_short(unit: Mapping[str, Any], report: Mapping[str, Any]) -> bool:
    for value in (unit.get("cold_short_pending_initialization"),
                  (report.get("tail_window_optimization") or {}).get("cold_short_pending_initialization"),
                  (report.get("diagnostics") or {}).get("cold_short_pending_initialization")):
        if isinstance(value, Mapping) and value.get("activated") is True:
            return True
    return False


def _event_age(rows: Sequence[Mapping[str, Any]], event_time: Any) -> int | None:
    point = parse_datetime(event_time)
    cutoff = parse_datetime(_time(rows[-1])) if rows else None
    if point is None or cutoff is None or point > cutoff:
        return None
    return sum(point < parse_datetime(_time(row)) <= cutoff for row in rows)


def _invalidated(rows: Sequence[Mapping[str, Any]], *, event_time: Any, side: str,
                 boundary: float) -> str | None:
    point = parse_datetime(event_time)
    if point is None:
        return _time(rows[-1]) if rows else ""
    for row in rows:
        when = parse_datetime(_time(row))
        if when is None or when <= point:
            continue
        if ((side == "buy" and float(row["low"]) < boundary)
                or (side == "sell" and float(row["high"]) > boundary)):
            return _time(row)
    return None


def _formal_match(formal_signals: Sequence[Mapping[str, Any]], *, code: str,
                  root: int, event_time: Any, event_price: Any) -> Mapping[str, Any] | None:
    for event in formal_signals:
        critical = event.get("critical_leg") or {}
        if (event.get("bsp_code") == code and event.get("signal_confirmed") is True
                and event.get("formal_bsp") is True
                and [int(value) for value in critical.get("root_l0_segment_indices") or []] == [root]
                and parse_datetime(event.get("event_time")) == parse_datetime(event_time)
                and fractal_bsp._same_price(event.get("event_price"), event_price)):
            return event
    return None


def _code_for(family: str, direction: Any) -> str | None:
    suffix = "B" if str(direction).lower() == "down" else (
        "S" if str(direction).lower() == "up" else "")
    code = {"first": "1", "second": "2", "third": "3"}.get(family, "") + suffix
    return code if code in LABELS else None


def _identity(*, symbol: str, base_level: str, code: str, family: str,
              root: int, native: Mapping[str, Any], structure: Mapping[str, Any]) -> str:
    details = structure.get("structure") or {}
    center = details.get("center") or {}
    departure = details.get("departure_leg") or {}
    origin = (
        (details.get("first_anchor_event") or {}).get("event_id") if family == "second"
        else {
            "center_owner_unit_id": details.get("center_owner_unit_id"),
            "center_core_segment_indices": center.get("core_segment_indices"),
            "center_segment_indices": center.get("segment_indices"),
            "center_zd": details.get("center_zd"), "center_zg": details.get("center_zg"),
            "departure": {key: departure.get(key) for key in (
                "segment_idx", "t1", "p1", "root_l0_segment_indices")},
        } if family == "third"
        else (structure.get("source_anchor") or {})
    )
    payload = {
        "symbol": str(symbol).upper(), "base_level": str(base_level).upper(),
        "bsp_code": code, "family": family, "root": root,
        "native_origin": {key: native.get(key) for key in ("idx", "begin_bar_idx", "t1", "p1")},
        "structure_origin": origin,
    }
    return "l0_prediction_" + canonical_revision(payload).split(":", 1)[-1]


def _state_record_id(event_id: str, endpoint_revision: str) -> str:
    return f"{event_id}@{endpoint_revision.split(':', 1)[-1]}"


def _candidate(*, family: str, structure: Mapping[str, Any], report: Mapping[str, Any],
               rust_payload: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
               symbol: str, base_level: str, max_age_bars: int,
               formal_signals: Sequence[Mapping[str, Any]], observed_at: str,
               previous: Mapping[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
    direction = str(structure.get("direction") or "").lower()
    side = "buy" if direction == "down" else "sell" if direction == "up" else ""
    code = _code_for(family, direction) or ""
    if code not in LABELS:
        return None, None, "prediction_direction_invalid"
    atoms = {int(row["idx"]): row for row in report.get("segments") or []}
    atom_idx = int(structure.get("terminal_atom_idx") if family == "first"
                   else structure.get("critical_atom_idx"))
    atom = atoms.get(atom_idx)
    if atom is None:
        return None, None, f"{family}_prediction_atom_missing"
    binding = fractal_bsp._native_binding_for_atom(atom=atom, rust_payload=rust_payload)
    if binding is None:
        return None, None, f"{family}_prediction_native_binding_invalid"
    root, native = binding
    endpoint = structure.get("endpoint") or {}
    event_time, event_price = endpoint.get("time"), endpoint.get("price")
    event_dt = parse_datetime(event_time)
    cutoff_dt = parse_datetime(_time(rows[-1]))
    if (event_dt is None or cutoff_dt is None or event_dt > cutoff_dt
            or not isinstance(event_price, (int, float))
            or not fractal_bsp._same_geometry(atom, native)):
        return None, None, f"{family}_prediction_endpoint_invalid"
    if not _native_closed_row_binding(native, rows):
        return None, None, f"{family}_prediction_native_closed_row_binding_invalid"
    age = _event_age(rows, event_time)
    if age is None:
        return None, None, "prediction_event_time_invalid"
    boundary, boundary_operator = _expected_invalidation(
        family=family, side=side, event_price=event_price, proof=structure)
    invalidated_at = _invalidated(rows, event_time=event_time, side=side, boundary=boundary)
    event_id = _identity(symbol=symbol, base_level=base_level, code=code, family=family,
                         root=root, native=native, structure=structure)
    endpoint_revision = canonical_revision({
        "time": event_time, "price": event_price, "structure": structure,
    })
    record_id = _state_record_id(event_id, endpoint_revision)
    previous_versions = [
        value for value in previous.values()
        if isinstance(value, Mapping) and value.get("event_id") == event_id
    ]
    old = next((value for value in previous_versions
                if value.get("endpoint_revision") == endpoint_revision), {})
    if any(
        value.get("state") == "INVALIDATED"
        and (value.get("invalidation") or {}).get("operator") == boundary_operator
        and fractal_bsp._same_price(
            (value.get("invalidation") or {}).get("price"), boundary)
        for value in previous_versions
    ):
        return None, None, "prediction_previously_invalidated_same_native"
    common = {
        "schema_version": SCHEMA, "rule_version": RULE_VERSION,
        "prediction_revision": prediction_revision(), "policy": POLICY,
        "event_id": event_id, "symbol": symbol, "base_level": str(base_level).upper(),
        "endpoint_revision": endpoint_revision, "state_record_id": record_id,
        "target_level": "L0", "bsp_code": code, "bsp_label": LABELS[code],
        "bsp_family": family, "side": side, "signal_kind": "bsp_prediction",
        "event_time": str(event_time), "event_price": float(event_price),
        "signal_time": None, "confirmation_time": None,
        "state": "WATCH", "analysis_state": "PREDICTION_STRUCTURE_PROVEN",
        "analysis_lane": "stock_l0_six_class_prediction", "candidate_bucket": "watch",
        "candidate_bucket_label": "预测买卖点", "recommendation_status": "prediction_only",
        "signal_confirmed": False, "formal_bsp": False, "formal_completion": False,
        "movement_complete_required": False, "execution_claimed": False,
        "is_prospective": True, "event_age_bars": age, "max_age_bars": max_age_bars,
        "observed_at": observed_at, "market_data_time": _time(rows[-1]),
        "market_data_bar_count": len(rows),
        "current_price": float(rows[-1]["close"]),
        "invalidation": {"price": boundary, "operator": boundary_operator,
                           "rule": "prediction_structure_boundary_broken"},
        "critical_leg": {"segment_idx": atom_idx, "root_l0_segment_indices": [root],
                           "native_segment_idx": int(native["idx"]),
                           "constituent_stroke_indices": list(native.get("constituent_stroke_indices") or [])},
        "source_binding": {
            "source_atom_idx": atom_idx, "root_l0_segment_index": root,
            "native_segment_idx": int(native["idx"]),
            "native_begin_bar_idx": native.get("begin_bar_idx"),
            "native_end_bar_idx": native.get("end_bar_idx"),
            "native_t1": native.get("t1"), "native_p1": native.get("p1"),
            "native_t2": native.get("t2"), "native_p2": native.get("p2"),
            "endpoint_time": str(event_time), "endpoint_price": float(event_price),
        },
        "structure_proof": deepcopy(dict(structure)),
        "trigger_conditions": [
            {
                "first": "outer_trend_structure_remains_valid",
                "second": "formal_first_anchor_and_first_return_structure_remain_valid",
                "third": "center_departure_and_first_return_structure_remain_valid",
            }[family],
            "bound_internal_termination_at_same_endpoint",
            f"confirmed_{'bottom' if side == 'buy' else 'top'}_fractal_at_same_endpoint",
            "formal_signal_ledger_registration",
        ],
        "trigger": {"status": "WATCH", "reason": "type_specific_structure_proven_internal_termination_pending"},
        "internal_termination_proof": None, "internal_termination_verified": None,
        "missing_confirmation": None, "prediction_readiness": None,
        "first_seen_at": old.get("first_seen_at") or observed_at,
        "first_seen_market_time": old.get("first_seen_market_time") or _time(rows[-1]),
        "first_seen_event_time": old.get("first_seen_event_time") or str(event_time),
        "first_seen_event_price": old.get("first_seen_event_price", float(event_price)),
    }
    formal = _formal_match(formal_signals, code=code, root=root,
                           event_time=event_time, event_price=event_price)
    if formal:
        ended = {**common, "state": "CONFIRMED", "reason": "matching_formal_signal_confirmed",
                 "formal_event_id": formal.get("event_id"),
                 "ended_at_market_time": _time(rows[-1])}
        ended["evidence_hash"] = canonical_revision(_prediction_evidence_payload(ended))
        return None, ended, None
    if invalidated_at or age > max_age_bars:
        reason = "prediction_boundary_broken" if invalidated_at else "prediction_age_exceeded"
        ended = {**common, "state": "INVALIDATED" if invalidated_at else "EXPIRED",
                 "reason": reason, "invalidated_at": invalidated_at,
                 "ended_at_market_time": invalidated_at or _time(rows[-1])}
        ended["evidence_hash"] = canonical_revision(_prediction_evidence_payload(ended))
        return None, ended, None
    internal = verify_parent_bound_internal_front(
        direction=direction, root_l0_segment_index=root, source_atom=atom,
        rust_payload=rust_payload, klines=rows,
        allow_single_center=family in {"second", "third"},
        allow_pending_fractal=True,
    )
    missing = [] if internal.get("verified") is True else list(internal.get("reasons") or [
        "bound_internal_termination_not_verified"])
    if internal.get("verified") is True:
        missing.append("formal_signal_ledger_registration_pending")
    near_fractal = internal_front_preconfirmation_verified(
        internal, expected_direction=direction,
        allow_single_center=family in {"second", "third"},
    )
    common.update(
        internal_termination_proof=internal,
        internal_termination_verified=internal.get("verified") is True,
        missing_confirmation=missing,
        prediction_readiness=("FORMAL_REGISTRATION_PENDING" if internal.get("verified") is True
                              else "ENDPOINT_FRACTAL_PENDING" if near_fractal
                              else "INTERNAL_TERMINATION_PENDING"),
        actionability={"status": "WATCH_ONLY", "reason": "formal_signal_not_confirmed"},
    )
    common["evidence_hash"] = canonical_revision(_prediction_evidence_payload(common))
    common["event_revision"] = canonical_revision({
        key: common.get(key) for key in (
            "event_id", "bsp_code", "event_time", "event_price", "state",
            "structure_proof", "internal_termination_proof", "missing_confirmation",
            "invalidation", "endpoint_revision")
    })
    return common, None, None


def derive_l0_predictions(
    *, bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]], symbol: str, base_level: str,
    first_class_anchors: Sequence[Mapping[str, Any]] = (),
    formal_signals: Sequence[Mapping[str, Any]] = (), max_age_bars: int = 48,
    previous_state: Mapping[str, Any] | None = None, observed_at: str | None = None,
) -> dict[str, Any]:
    """Derive revocable 1/2/3 buy and sell predictions at the current frontier."""
    if isinstance(max_age_bars, bool) or not isinstance(max_age_bars, int) or max_age_bars < 0:
        raise ValueError("prediction_max_age_bars_invalid")
    revision = prediction_revision()
    result: dict[str, Any] = {
        "schema_version": SCHEMA, "rule_version": RULE_VERSION,
        "prediction_revision": revision, "policy": POLICY,
        "target_level": "L0", "events": [], "ended_events": [],
        "diagnostics": {
            "considered": 0, "rejections": [],
            "per_code": {
                code: {"considered": 0, "active": 0, "formal": 0, "ended": 0,
                       "rejections": {}}
                for code in LABELS
            },
        },
    }

    def reject(reason: Any, code: str | None = None) -> None:
        value = str(reason or "")
        if not value:
            return
        result["diagnostics"]["rejections"].append(value)
        if code in LABELS:
            counts = result["diagnostics"]["per_code"][code]["rejections"]
            counts[value] = int(counts.get(value, 0)) + 1

    for formal in formal_signals:
        code = str(formal.get("bsp_code") or "")
        if (code in LABELS and formal.get("signal_confirmed") is True
                and formal.get("formal_bsp") is True):
            result["diagnostics"]["per_code"][code]["formal"] += 1
    rows = [dict(row) for row in klines if parse_datetime(_time(row)) is not None]
    report = fractal_bsp._report_payload(bundle)
    validated_previous = _validated_previous_state(
        previous_state, rows=rows, symbol=symbol, base_level=base_level, revision=revision)
    old_records = ({str(key): deepcopy(dict(value))
                    for key, value in ((validated_previous or {}).get("records") or {}).items()
                    if isinstance(value, Mapping)})
    if not rows or report.get("rule_version") != RULE_VERSION:
        reject("prediction_rows_missing" if not rows else "prediction_rule_version_mismatch")
        result["state_proposal"] = {
            "schema_version": STATE_SCHEMA, "rule_version": RULE_VERSION,
            "prediction_revision": revision, "symbol": symbol, "base_level": str(base_level).upper(),
            "prefix_proof": _prefix_proof(rows), "records": {},
        }
        return result
    terminal = rust_payload.get("terminal_source") or {}
    if parse_datetime(terminal.get("as_of_bar_time")) != parse_datetime(_time(rows[-1])):
        reject("prediction_source_snapshot_mismatch")
        result["diagnostics"]["previous_state_preserved"] = validated_previous is not None
        result["state_proposal"] = validated_previous or {
            "schema_version": STATE_SCHEMA, "rule_version": RULE_VERSION,
            "prediction_revision": revision, "symbol": symbol,
            "base_level": str(base_level).upper(), "prefix_proof": _prefix_proof(rows),
            "last_market_time": _time(rows[-1]), "records": {},
        }
        return result
    units = list(report.get("final_units") or [])
    evaluated_at = str(observed_at or datetime.now(timezone.utc).isoformat())
    if not units:
        reject("prediction_authoritative_units_missing")
    elif _cold_short(units[-1], report):
        reject("cold_short_pending_prediction_forbidden")
    if not units or (units and _cold_short(units[-1], report)):
        reason = ("authoritative_units_missing" if not units
                  else "cold_short_pending_prediction_forbidden")
        records: dict[str, dict[str, Any]] = {}
        for key, old in old_records.items():
            if old.get("state") == "WATCH":
                withdrawn = {
                    **old, "state": "WITHDRAWN", "reason": reason,
                    "ended_at_market_time": _time(rows[-1]), "observed_at": evaluated_at,
                }
                records[key] = withdrawn
                result["ended_events"].append(withdrawn)
            else:
                records[key] = dict(old)
        result["state_proposal"] = {
            "schema_version": STATE_SCHEMA, "rule_version": RULE_VERSION,
            "prediction_revision": revision, "symbol": symbol,
            "base_level": str(base_level).upper(), "prefix_proof": _prefix_proof(rows),
            "last_market_time": _time(rows[-1]), "records": records,
        }
        for event in result["ended_events"]:
            code = str(event.get("bsp_code") or "")
            if code in LABELS:
                result["diagnostics"]["per_code"][code]["ended"] += 1
    else:
        atoms = {int(row["idx"]): row for row in report.get("segments") or []}
        structures: list[tuple[str, Mapping[str, Any], str]] = []
        owner = units[-1]
        indices = [int(value) for value in owner.get("segment_indices") or []]
        first_code: str | None = None
        if fractal_bsp._eligible_owner(owner) and indices and all(idx in atoms for idx in indices):
            source = [atoms[idx] for idx in indices]
            direction = str(owner.get("direction") or "").lower()
            first_code = _code_for("first", direction)
            for idx in indices[-2:]:
                if fractal_bsp._direction(atoms[idx]) != direction:
                    continue
                proof = fractal_bsp._outer_front_proof(
                    unit=owner, source=source, direction=direction,
                    terminal_atom_idx=idx, klines=rows)
                if proof.get("verified") is True:
                    if first_code:
                        structures.append(("first", proof, first_code))
                    break
                for reason in proof.get("reasons") or []:
                    reject(reason, first_code)
        for atom_idx in sorted(atoms)[-2:]:
            for family in ("second", "third"):
                expected_code = _code_for(family, fractal_bsp._direction(atoms[atom_idx]))
                if expected_code:
                    result["diagnostics"]["per_code"][expected_code]["considered"] += 1
                    result["diagnostics"]["considered"] += 1
                proof = fractal_bsp._v40_current_structure_proof(
                    family=family, report=report, symbol=symbol, base_level=base_level,
                    first_class_anchors=first_class_anchors, cutoff=_time(rows[-1]),
                    terminal_atom_idx=atom_idx)
                if proof.get("verified") is True:
                    if expected_code:
                        structures.append((family, proof, expected_code))
                else:
                    for reason in proof.get("reasons") or []:
                        reject(reason, expected_code)
        if first_code:
            result["diagnostics"]["per_code"][first_code]["considered"] += 1
            result["diagnostics"]["considered"] += 1
        current_record_ids: set[str] = set()
        ended_by_id: dict[str, dict[str, Any]] = {}
        for family, structure, expected_code in structures:
            event, ended, rejection = _candidate(
                family=family, structure=structure, report=report, rust_payload=rust_payload,
                rows=rows, symbol=symbol, base_level=base_level, max_age_bars=max_age_bars,
                formal_signals=formal_signals, observed_at=evaluated_at, previous=old_records)
            if rejection:
                reject(rejection, expected_code)
            candidate_record_id = str((event or ended or {}).get("state_record_id") or "")
            prior_terminal = old_records.get(candidate_record_id) or {}
            if candidate_record_id and prior_terminal.get("state") in {
                "CONFIRMED", "INVALIDATED", "EXPIRED", "WITHDRAWN",
            }:
                event = ended = None
            if event:
                current_record_ids.add(event["state_record_id"])
                result["events"].append(event)
            if ended:
                ended_by_id[ended["state_record_id"]] = ended
        for record_id, old in old_records.items():
            if (record_id not in current_record_ids and record_id not in ended_by_id
                    and old.get("state") == "WATCH"):
                ended_by_id[record_id] = {
                    **old, "state": "WITHDRAWN", "reason": "authoritative_structure_no_longer_qualified",
                    "ended_at_market_time": _time(rows[-1]), "observed_at": evaluated_at,
                }
        result["ended_events"] = list(ended_by_id.values())
        records = {
            event_id: dict(event) for event_id, event in old_records.items()
            if event.get("state") in {"CONFIRMED", "INVALIDATED", "EXPIRED", "WITHDRAWN"}
        }
        records.update({event["state_record_id"]: dict(event) for event in result["events"]})
        records.update({event["state_record_id"]: dict(event)
                        for event in result["ended_events"]})
        result["state_proposal"] = {
            "schema_version": STATE_SCHEMA, "rule_version": RULE_VERSION,
            "prediction_revision": revision, "symbol": symbol,
            "base_level": str(base_level).upper(), "prefix_proof": _prefix_proof(rows),
            "last_market_time": _time(rows[-1]), "records": records,
        }
        for event in result["events"]:
            result["diagnostics"]["per_code"][str(event["bsp_code"])]["active"] += 1
        for event in result["ended_events"]:
            code = str(event.get("bsp_code") or "")
            if code in LABELS:
                result["diagnostics"]["per_code"][code]["ended"] += 1
    result["diagnostics"]["rejections"] = list(dict.fromkeys(
        str(value) for value in result["diagnostics"]["rejections"] if value))
    result["events"].sort(key=lambda row: (row["bsp_code"], row["event_time"], row["event_id"]))
    result["ended_events"].sort(key=lambda row: (str(row.get("bsp_code")), str(row.get("event_id"))))
    if "state_proposal" not in result:
        result["state_proposal"] = {
            "schema_version": STATE_SCHEMA, "rule_version": RULE_VERSION,
            "prediction_revision": revision, "symbol": symbol,
            "base_level": str(base_level).upper(), "prefix_proof": _prefix_proof(rows),
            "last_market_time": _time(rows[-1]) if rows else "", "records": {},
        }
    return result


__all__ = ["SCHEMA", "STATE_SCHEMA", "derive_l0_predictions",
           "prediction_event_verified", "prediction_revision"]
