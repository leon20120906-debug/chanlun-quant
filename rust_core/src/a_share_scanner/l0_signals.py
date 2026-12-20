"""Stock recommendations from the authoritative L0 movement centers."""
from __future__ import annotations

import hashlib
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from chan_bsp import first_class, macd, second_class, third_class
from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision
from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.production_api import canonical_revision
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx
from chan_bsp import outer_intervals
from . import (
    internal_divergence, internal_trend_proof, l0_event_evidence, fractal_bsp,
    l0_signal_state, native_end, stroke_profile, fractal_history, fractal_anchor_replay,
    l0_predictions,
)
from .fractal_bsp import derive_fractal_bsp_events, fractal_signal_verified

SCHEMA = "a_share_l0_signals_v3"
LABELS = {"1B": "一买", "2B": "二买", "3B": "三买", "1S": "一卖", "2S": "二卖", "3S": "三卖"}
DEFAULT_MAX_EVENT_AGE_BARS = 48

_FAMILY_SIGNAL_COPY = {
    "first": {
        "basis": "first_class_outer_and_internal_divergence_endpoint_fractal",
        "trigger": "first_class_structure_and_internal_divergence_and_endpoint_fractal",
        "screen": "first_class_structure_internal_termination_fractal",
    },
    "second": {
        "basis": "second_class_first_return_internal_termination_endpoint_fractal",
        "trigger": "second_class_structure_and_internal_termination_and_endpoint_fractal",
        "screen": "second_class_structure_internal_termination_fractal",
    },
    "third": {
        "basis": "third_class_center_return_internal_termination_endpoint_fractal",
        "trigger": "third_class_structure_and_internal_termination_and_endpoint_fractal",
        "screen": "third_class_structure_internal_termination_fractal",
    },
}


def _fractal_signal_copy(raw: Mapping[str, Any]) -> Mapping[str, str]:
    family = str(raw.get("bsp_family") or "").strip().lower()
    if family not in _FAMILY_SIGNAL_COPY:
        code = str(raw.get("bsp_code") or "")
        family = {"1": "first", "2": "second", "3": "third"}.get(code[:1], "")
    if family not in _FAMILY_SIGNAL_COPY:
        raise ValueError("fractal_signal_family_invalid")
    return _FAMILY_SIGNAL_COPY[family]


def l0_signal_revision() -> str:
    digest = hashlib.sha256()
    for source in (__file__, first_class.__file__, second_class.__file__, third_class.__file__,
                   internal_divergence.__file__, stroke_profile.__file__, macd.__file__,
                   internal_trend_proof.__file__,
                   l0_event_evidence.__file__, l0_signal_state.__file__, native_end.__file__,
                   outer_intervals.__file__, fractal_bsp.__file__, fractal_history.__file__,
                   fractal_anchor_replay.__file__, l0_predictions.__file__):
        digest.update(Path(source).read_bytes())
    return "sha256:" + digest.hexdigest()


def _confirmed_fractal_signal(
    raw: Mapping[str, Any], annotation: Mapping[str, Any], *, rows: Sequence[Mapping[str, Any]],
    policy: Mapping[str, Any], expire_minutes: int, observed_at: str,
    algorithm_revision: str, signal_revision: str,
) -> dict[str, Any]:
    """Apply stock lifetime rules to a proven class-specific terminal signal."""
    event = dict(raw)
    signal_copy = _fractal_signal_copy(raw)
    cutoff = parse_datetime(rows[-1].get("closed_at") or rows[-1].get("time"))
    price_time = parse_datetime(raw.get("event_time"))
    confirmed = parse_datetime(annotation.get("confirmation_time"))
    if cutoff is None or price_time is None or confirmed is None or not price_time <= confirmed <= cutoff:
        raise ValueError("fractal_signal_time_binding_invalid")
    event_age = sum(price_time < parse_datetime(row.get("closed_at") or row.get("time")) <= cutoff for row in rows)
    lag = sum(price_time < parse_datetime(row.get("closed_at") or row.get("time")) <= confirmed for row in rows)
    trading_age = l0_signal_state.trading_minutes_since(rows, since=confirmed, until=cutoff)
    side = str(raw.get("side"))
    boundary = float((raw.get("invalidation") or {}).get("price", raw["event_price"]))
    invalidated_at = next((str(row.get("closed_at") or row.get("time")) for row in rows
                           if parse_datetime(row.get("closed_at") or row.get("time")) > price_time
                           and (float(row["low"]) < boundary if side == "buy" else float(row["high"]) > boundary)), None)
    current_price = float(rows[-1]["close"])
    gap = abs(current_price / float(raw["event_price"]) - 1) * 100 if float(raw["event_price"]) else None
    too_far = policy["max_entry_gap_pct"] is not None and (gap is None or gap > policy["max_entry_gap_pct"])
    replay = annotation.get("replay_observation") is True
    status = ("invalidated" if invalidated_at else "expired" if trading_age > expire_minutes else
              "aged_out" if event_age > policy["max_event_age_bars"] else "price_too_far" if too_far else
              "replay_only" if replay else "eligible")
    reasons = []
    if invalidated_at: reasons.append("invalidation_boundary_broken_after_price_event")
    if trading_age > expire_minutes: reasons.append("event_confirmation_expired_in_closed_5m_trading_bars")
    if event_age > policy["max_event_age_bars"]: reasons.append("price_event_too_old_in_closed_bars")
    if too_far: reasons.append("current_price_too_far_from_event_price")
    if replay: reasons.append("replay_observation_not_actionable")
    event.update(annotation)
    event.update(
        schema_version="a_share_divergence_fractal_signal_v1", rule_version=RULE_VERSION,
        algorithm_revision=algorithm_revision, signal_revision=signal_revision,
        bsp_label=LABELS.get(str(raw.get("bsp_code")), str(raw.get("bsp_code"))),
        state="SIGNAL_CONFIRMED", analysis_state="SIGNAL_CONFIRMED", analysis_lane="causal",
        signal_confirmed=True, formal_bsp=True, formal_completion=False, movement_complete_required=False,
        is_prospective=False, candidate_bucket="confirmed", candidate_bucket_label="分型触发买卖点",
        signal_time=annotation["confirmation_time"], signal_price=annotation.get("signal_price", current_price),
        completion_evidence_time=None, observed_at=observed_at, execution_claimed=False,
        current_fractal_confirmation_time=raw.get("fractal_confirmation_time"),
        recommendation_basis=signal_copy["basis"],
        recommendation_status=status, current_price=current_price,
        entry_gap_pct=round(gap, 6) if gap is not None else None,
        invalidated_at=invalidated_at, discovery_time_basis="actual_persisted_observation_ledger",
        trigger={"status": "TRIGGERED", "reason": signal_copy["trigger"]},
        readiness={"status": "SIGNAL_CONFIRMED"},
        actionability={"status": "SIGNAL_CONFIRMED", "reason": "closed_prefix_class_structure_and_terminal_fractal_proof"},
    )
    event["stock_screening"] = {"qualified": True, "reasons": [], "rule": signal_copy["screen"]}
    event["freshness"] = {
        "fresh": status == "eligible", "age_minutes": trading_age,
        "confirmation_age_minutes": trading_age, "confirmation_age_trading_minutes": trading_age,
        "confirmation_wall_age_minutes": round((cutoff-confirmed).total_seconds()/60, 2),
        "confirmation_expire_minutes": expire_minutes, "event_age_bars": event_age,
        "confirmation_lag_bars": lag, "max_event_age_bars": policy["max_event_age_bars"],
        "completion_evidence_lag_bars": None, "aged_out_at_completion_evidence": None,
        "current_price": current_price, "entry_gap_pct": event["entry_gap_pct"],
        "max_entry_gap_pct": policy["max_entry_gap_pct"], "reasons": reasons,
        "basis": "class_structure_terminal_fractal_first_observation_and_closed_5m_trading_bars",
    }
    event["event_revision"] = bsp_event_revision(event)
    return event


def normalize_screening_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate stock-only screening limits without changing the V33 rule engine."""
    raw = dict(policy or {})
    unknown = sorted(set(raw) - {"max_event_age_bars", "max_entry_gap_pct"})
    if unknown:
        raise ValueError(f"stock_l0_unknown_screening_policy:{','.join(unknown)}")
    max_age = raw.get("max_event_age_bars", DEFAULT_MAX_EVENT_AGE_BARS)
    if isinstance(max_age, bool) or not isinstance(max_age, int) or max_age < 0:
        raise ValueError("stock_l0_invalid_max_event_age_bars")
    max_gap = raw.get("max_entry_gap_pct")
    if max_gap is not None:
        if isinstance(max_gap, bool) or not isinstance(max_gap, (int, float)):
            raise ValueError("stock_l0_invalid_max_entry_gap_pct")
        max_gap = float(max_gap)
        if not math.isfinite(max_gap) or max_gap < 0:
            raise ValueError("stock_l0_invalid_max_entry_gap_pct")
    return {"max_event_age_bars": max_age, "max_entry_gap_pct": max_gap}


def _l0_report_payload(bundle: Mapping[str, Any]) -> Mapping[str, Any]:
    reports = (bundle.get("analysis_report") or {}).get("levels") or []
    report = next((row for row in reports if row.get("level") == "L0"), {})
    return report.get("payload") or {}


def _completion_by_root(bundle: Mapping[str, Any]) -> dict[int, str]:
    """Read the V33 completion witness; never use a movement's price endpoint."""
    payload = _l0_report_payload(bundle)
    atoms = {int(row["idx"]): row for row in payload.get("segments") or []}
    completed: dict[int, str] = {}
    for unit in payload.get("final_units") or []:
        if unit.get("completion_state") != "complete" or unit.get("is_sure") is not True:
            continue
        witness = atoms.get(unit.get("completion_confirming_seg_idx"), {})
        if witness.get("is_sure") is not True or not witness.get("source_root_l0_segment_indices"):
            continue
        when = str(witness.get("t2") or "")
        if parse_datetime(when) is None:
            continue
        for idx in unit.get("segment_indices") or []:
            atom = atoms.get(int(idx), {})
            for root in atom.get("source_root_l0_segment_indices") or []:
                completed[int(root)] = when
    return completed


def _completed_unit_endpoints_by_root(bundle: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    """Bind retained root provenance to an authoritative completed V33 unit endpoint."""
    payload = _l0_report_payload(bundle)
    atoms = {int(row["idx"]): row for row in payload.get("segments") or []}
    endpoints: dict[int, dict[str, Any]] = {}
    for unit in payload.get("final_units") or []:
        if unit.get("completion_state") != "complete" or unit.get("is_sure") is not True:
            continue
        indices = [int(value) for value in unit.get("segment_indices") or []]
        if not indices:
            continue
        endpoint_idx = int(unit.get("end_seg_idx", indices[-1]))
        if endpoint_idx != indices[-1]:
            continue
        endpoint = atoms.get(endpoint_idx)
        members = [atoms.get(idx) for idx in indices]
        if endpoint is None or any(member is None for member in members):
            continue
        endpoint_roots = [int(root) for root in endpoint.get("source_root_l0_segment_indices") or []]
        if not endpoint_roots:
            continue
        direction = str(unit.get("direction") or endpoint.get("direction") or "").lower()
        same_direction_p2 = [
            float(member["p2"])
            for member in members
            if str(member.get("direction") or "").lower() == direction
            and isinstance(member.get("p2"), (int, float))
        ]
        endpoint_price = endpoint.get("p2")
        if not isinstance(endpoint_price, (int, float)) or not same_direction_p2:
            continue
        directional_extreme = min(same_direction_p2) if direction == "down" else max(same_direction_p2)
        facts = {
            "unit_id": unit.get("final_unit_id"),
            "unit_start_report_segment_idx": indices[0],
            "unit_end_report_segment_idx": endpoint_idx,
            "unit_direction": direction,
            "unit_segment_count": len(indices),
            "endpoint_root_l0_segment_indices": endpoint_roots,
            "endpoint_time": str(endpoint.get("t2") or ""),
            "endpoint_price": float(endpoint_price),
            "directional_extreme_p2": directional_extreme,
            "endpoint_is_directional_extreme_p2": math.isclose(
                float(endpoint_price), directional_extreme, rel_tol=0.0, abs_tol=1e-8
            ),
        }
        for root in endpoint_roots:
            if root in endpoints:
                raise ValueError("stock_l0_duplicate_completed_unit_endpoint_root")
            endpoints[root] = facts
    return endpoints


def _current_center_dd(raw: Mapping[str, Any], centers: Sequence[Mapping[str, Any]],
                       segments: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    structural = raw.get("structural_candidate") or {}
    try:
        center_end_idx = int(structural.get("current_center_end_segment_idx"))
    except (TypeError, ValueError):
        return {"available": False, "reason": "current_center_end_missing"}
    candidates = [row for row in centers if int(row.get("end_seg_idx", -1)) == center_end_idx]
    if len(candidates) != 1:
        return {"available": False, "reason": "current_center_not_unique",
                "current_center_end_segment_idx": center_end_idx, "match_count": len(candidates)}
    center = candidates[0]
    dd = center.get("dd")
    basis = "official_center_dd"
    if not isinstance(dd, (int, float)):
        members = {int(row.get("idx", -1)): row for row in segments}
        lows = [members[idx].get("low") for idx in center.get("segment_indices") or []
                if int(idx) in members and isinstance(members[int(idx)].get("low"), (int, float))]
        if not lows:
            return {"available": False, "reason": "current_center_dd_missing",
                    "current_center_end_segment_idx": center_end_idx}
        dd = min(float(value) for value in lows)
        basis = "formal_center_member_min_low"
    return {"available": True, "current_center_id": center.get("center_id"),
            "current_center_end_segment_idx": center_end_idx, "current_center_dd": float(dd),
            "dd_basis": basis}


def _screen_first_buy(raw: Mapping[str, Any], *, unit_endpoints: Mapping[int, Mapping[str, Any]],
                      centers: Sequence[Mapping[str, Any]], segments: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    reasons: list[str] = []
    event_price = raw.get("event_price")
    event_time = str(raw.get("event_time") or "")
    critical_roots = [int(root) for root in (raw.get("critical_leg") or {}).get("root_l0_segment_indices") or []]
    authority_center = (raw.get("stock_v40_event_evidence") or {}).get("current_center")
    if isinstance(authority_center, Mapping) and isinstance(authority_center.get("dd"), (int, float)):
        center = {
            "available": True,
            "current_center_id": authority_center.get("center_id"),
            "current_center_end_segment_idx": authority_center.get("end_seg_idx"),
            "current_center_dd": float(authority_center["dd"]),
            "dd_basis": "v40_authoritative_role_center_member_dd",
        }
    else:
        center = _current_center_dd(raw, centers, segments)
    dd = center.get("current_center_dd")
    breaks_dd = isinstance(event_price, (int, float)) and isinstance(dd, (int, float)) and float(event_price) < float(dd)
    if not center.get("available"):
        reasons.append(str(center.get("reason") or "current_center_dd_unavailable"))
    elif not breaks_dd:
        reasons.append("event_price_not_below_current_center_dd")

    authority_endpoint = (raw.get("stock_v40_event_evidence") or {}).get("authoritative_endpoint")
    if isinstance(authority_endpoint, Mapping):
        endpoint = dict(authority_endpoint)
        endpoint_source = "v40_authoritative_role_event_endpoint"
    else:
        endpoint_candidates = [unit_endpoints.get(root) for root in critical_roots]
        endpoint = endpoint_candidates[0] if endpoint_candidates and all(
            candidate is endpoint_candidates[0] for candidate in endpoint_candidates
        ) else None
        endpoint_source = "completed_unit_endpoint"
    endpoint_roots_match = bool(endpoint) and set(critical_roots) == set(endpoint.get("endpoint_root_l0_segment_indices") or [])
    endpoint_time_match = bool(endpoint) and parse_datetime(event_time) == parse_datetime(endpoint.get("endpoint_time"))
    endpoint_price_match = (
        bool(endpoint) and isinstance(event_price, (int, float))
        and math.isclose(float(event_price), float(endpoint.get("endpoint_price")), rel_tol=0.0, abs_tol=1e-8)
    )
    endpoint_direction_match = bool(endpoint) and endpoint.get("unit_direction") == "down"
    endpoint_is_lowest = bool(endpoint) and endpoint.get("endpoint_is_directional_extreme_p2") is True
    if not endpoint:
        reasons.append("critical_root_not_completed_unit_endpoint")
    else:
        if not endpoint_roots_match:
            reasons.append("critical_roots_do_not_match_unit_endpoint")
        if not endpoint_time_match:
            reasons.append("event_time_does_not_match_unit_endpoint")
        if not endpoint_price_match:
            reasons.append("event_price_does_not_match_unit_endpoint")
        if not endpoint_direction_match:
            reasons.append("completed_unit_direction_not_down")
        if not endpoint_is_lowest:
            reasons.append("completed_unit_endpoint_not_lowest_p2")
    return {
        "qualified": not reasons,
        "reasons": reasons,
        "rule": "stock_1b_below_current_center_dd_and_authoritative_v33_unit_lowest_endpoint",
        "current_center": center,
        "event_price": event_price,
        "strictly_below_current_center_dd": breaks_dd,
        "critical_root_l0_segment_indices": critical_roots,
        "authoritative_unit_endpoint": dict(endpoint or {}),
        "authoritative_unit_endpoint_source": endpoint_source,
        "endpoint_roots_match": endpoint_roots_match,
        "endpoint_time_match": endpoint_time_match,
        "endpoint_price_match": endpoint_price_match,
        "endpoint_direction_match": endpoint_direction_match,
        "endpoint_is_lowest_p2": endpoint_is_lowest,
    }


def _required_roots(value: Any) -> set[int]:
    roots: set[int] = set()
    if isinstance(value, Mapping):
        for key, child in value.items():
            if "root_l0" in key and isinstance(child, list) and all(isinstance(item, int) for item in child):
                roots.update(child)
            else:
                roots.update(_required_roots(child))
    elif isinstance(value, list):
        for child in value:
            roots.update(_required_roots(child))
    return roots


def build_l0_signal_bundle(*, bundle: Mapping[str, Any], klines: Sequence[Mapping[str, Any]],
                           symbol: str, base_level: str, expire_minutes: int,
                           screening_policy: Mapping[str, Any] | None = None,
                           rust_payload: Mapping[str, Any] | None = None,
                           previous_signal_state: Mapping[str, Any] | None = None,
                           observed_at: str | None = None,
                           replay: bool = False,
                           rust_bin: str | Path | None = None,
                           cold_full_initialization: bool = False) -> dict[str, Any]:
    policy = normalize_screening_policy(screening_policy)
    levels = bundle.get("levels") or {}
    centers = bundle.get("centers_by_level") or {}
    segments = (levels.get("L0") or {}).get("segments") or []
    roots = [int(root) for row in segments for root in row.get("source_root_l0_segment_indices") or []]
    algorithm_revision = str((bundle.get("manifest") or {}).get("algorithm_revision") or "")
    signal_revision = l0_signal_revision()
    strategy = {
        "rule_version": RULE_VERSION,
        "algorithm_revision": algorithm_revision,
        "signal_revision": signal_revision,
        "screening_policy": policy,
        "expire_minutes": int(expire_minutes),
    }
    if cold_full_initialization:
        strategy["rust_runner_sha256"] = fractal_anchor_replay.stock_rust_revision(rust_bin)
    strategy_revision = canonical_revision(strategy)
    result: dict[str, Any] = {
        "schema_version": SCHEMA, "target_level": "L0", "status": "ok",
        "rule_version": RULE_VERSION, "algorithm_revision": algorithm_revision,
        "signal_revision": signal_revision, "screening_policy": policy,
        "events": [], "unconfirmed_events": [], "recommendations": [],
        "funnel_counts": {"1B": {}, "3B": {}}, "diagnostics": {"rejection_reasons": {}},
    }
    report_payload = _l0_report_payload(bundle)
    prior = previous_signal_state or {}
    observations = (
        l0_signal_state.first_class_observations(prior, rows=klines)
        if cold_full_initialization and not replay else None
    )
    anchor_recovery = fractal_anchor_replay.recover_first_class_history(
        bundle=bundle, rows=klines, symbol=symbol, base_level=base_level,
        previous_history=prior.get("first_class_history"),
        previous_replay=prior.get("first_class_history_replay"),
        prefix_verified=l0_signal_state.signal_prefix_verified(
            prior, rows=klines, signal_revision=signal_revision,
            strategy_revision=strategy_revision, replay=replay),
        rust_bin=rust_bin,
        cold_full_initialization=cold_full_initialization,
        strategy_revision=strategy_revision,
        previous_observations=observations,
    )
    result["diagnostics"]["first_class_anchor_recovery"] = anchor_recovery["diagnostics"]
    fractal_payload = derive_fractal_bsp_events(
        bundle=bundle, rust_payload=rust_payload or {}, klines=klines,
        symbol=symbol, base_level=base_level,
        first_class_anchors=fractal_history.verified_first_class_anchors(
            anchor_recovery["history"], rows=klines, prefix_verified=True),
    )
    fractal_events = [dict(event) for event in fractal_payload.get("events") or []
                      if fractal_signal_verified(event)]

    def attach_predictions() -> None:
        prefix_valid = l0_signal_state.signal_prefix_verified(
            prior, rows=klines, signal_revision=signal_revision,
            strategy_revision=strategy_revision, replay=replay)
        prediction = l0_predictions.derive_l0_predictions(
            bundle=bundle, rust_payload=rust_payload or {}, klines=klines,
            symbol=symbol, base_level=base_level,
            first_class_anchors=fractal_history.verified_first_class_anchors(
                anchor_recovery["history"], rows=klines, prefix_verified=True),
            formal_signals=result.get("signals") or [], max_age_bars=policy["max_event_age_bars"],
            previous_state=prior.get("prediction_state") if prefix_valid else None,
            observed_at=observed_at)
        result["predictions"] = prediction.get("events") or []
        result["ended_predictions"] = prediction.get("ended_events") or []
        result.setdefault("diagnostics", {})["prediction_diagnostics"] = prediction.get("diagnostics") or {}
        result["signal_state_proposal"]["prediction_state"] = prediction.get("state_proposal") or {}

    if (not segments or not roots) and not fractal_events:
        empty_rows = [
            row for row in klines
            if parse_datetime(row.get("closed_at") or row.get("time")) is not None
        ]
        empty_observed_at = str(observed_at or datetime.now(timezone.utc).isoformat())
        proposal, _ = l0_signal_state.reconcile_confirmed_signal_state(
            previous_signal_state, [], rows=empty_rows,
            signal_revision=signal_revision,
            strategy_revision=strategy_revision,
            observed_at=empty_observed_at,
            replay=replay,
            prior_first_class_observations=observations,
        )
        proposal["first_class_history"] = fractal_history.reconcile_first_class_history(
            anchor_recovery["history"], fractal_events,
            rows=empty_rows, prefix_verified=True)
        proposal["first_class_history_replay"] = anchor_recovery["replay"]
        result["signal_state_proposal"] = proposal
        attach_predictions()
        return result
    if len(roots) != len(set(roots)):
        raise ValueError("stock_l0_duplicate_root_provenance")
    input_roots = [int(root) for row in report_payload.get("segments") or []
                   for root in row.get("source_root_l0_segment_indices") or []]
    if not input_roots or len(input_roots) != len(set(input_roots)) or not set(roots).issubset(input_roots):
        raise ValueError("stock_l0_report_root_provenance_mismatch")
    metrics = build_segment_macd_metrics_by_idx(segments=segments, klines=klines)
    revisions = {level: str(payload.get("revision") or canonical_revision(payload))
                 for level, payload in levels.items()}
    common = dict(symbol=symbol, base_level=base_level, target_level="L0", levels=levels,
                  centers_by_level=centers, as_of_root_l0_idx=max(input_roots),
                  input_snapshot_mode="current_live_snapshot",
                  structure_manifest_revision=canonical_revision(bundle.get("manifest") or {}),
                  algorithm_revision=algorithm_revision,
                  level_revision=revisions.get("L0", ""), level_revisions=revisions,
                  generation_revision=canonical_revision(bundle.get("mt5_generation") or {}),
                  snapshot_revision=canonical_revision({"levels": levels, "centers": centers}))
    first = first_class.detect_first_class_events(
        **common, macd_metrics_by_level={"L0": metrics},
        macd_revision=str(next(iter(metrics.values()), {}).get("macd_revision") or ""),
        require_stable_parent_scope=True, enumerate_history=True)
    second = second_class.detect_second_class_events(**common, first_class_events=first)
    third = third_class.detect_third_class_events(**common, require_stable_center_identity=True)
    projection_diagnostics: dict[str, int] = {}
    authority_events = l0_event_evidence.derive_v40_stock_events(
        bundle=bundle, klines=klines, common=common,
        diagnostics=projection_diagnostics,
    )
    authority_by_id = {str(event["event_id"]): event for event in authority_events}
    raw_events: list[dict[str, Any]] = []
    triggered_prices = {(event.get("bsp_code"), event.get("event_time"), event.get("event_price"))
                        for event in fractal_events}
    for raw in [*first, *second, *third, *authority_events]:
        if (raw.get("bsp_code"), raw.get("event_time"), raw.get("event_price")) in triggered_prices:
            continue
        event_id = str(raw.get("event_id") or "")
        if not event_id:
            continue
        # Prefer the authority-role projection when an event is also visible
        # through the completed formal stream.
        if event_id in authority_by_id and raw.get("stock_v40_event_evidence") is None:
            continue
        if any(existing.get("event_id") == event_id for existing in raw_events):
            continue
        raw_events.append(dict(raw))
    authority_first = [event for event in authority_events if event.get("bsp_family") == "first"]
    all_first = [*first, *authority_first]
    first_by_id = {event["event_id"]: event for event in all_first}
    completed = _completion_by_root(bundle)
    unit_endpoints = _completed_unit_endpoints_by_root(bundle)
    first_buy_screen_by_id = {
        raw["event_id"]: _screen_first_buy(
            raw, unit_endpoints=unit_endpoints, centers=centers.get("L0") or [], segments=segments
        )
        for raw in all_first if raw.get("bsp_code") == "1B"
    }
    for raw in all_first:
        if raw.get("bsp_code") != "1B":
            continue
        screen = first_buy_screen_by_id[raw["event_id"]]
        proof = internal_divergence.verify_terminal_internal_divergence(
            event=raw, source_atoms=report_payload.get("segments") or [],
            rust_payload=rust_payload, klines=klines, authoritative_bundle=bundle)
        screen["internal_divergence"] = proof
        if not internal_divergence.strict_internal_proof_verified(proof):
            screen["qualified"] = False
            screen["reasons"].extend(proof.get("reasons") or ["internal_divergence_not_verified"])
        raw["stock_screening"] = dict(screen)
    closed_rows = sorted(
        ((parse_datetime(row.get("closed_at") or row.get("time")), row) for row in klines),
        key=lambda item: item[0] or parse_datetime("1970-01-01 00:00:00"),
    )
    closed_rows = [(when, row) for when, row in closed_rows if when is not None]
    market_time = closed_rows[-1][0] if closed_rows else None
    current_row = closed_rows[-1][1] if closed_rows else {}
    current_price = current_row.get("close")
    observed_at = str(observed_at or datetime.now(timezone.utc).isoformat())
    observed_authority_events = [
        event for event in authority_events
        if event.get("bsp_code") != "1B"
        or (event.get("stock_screening") or {}).get("qualified") is True
    ]
    observed_authority_events.extend(fractal_events)
    signal_state_proposal, signal_annotations = l0_signal_state.reconcile_confirmed_signal_state(
        previous_signal_state,
        observed_authority_events,
        rows=[row for _when, row in closed_rows],
        signal_revision=signal_revision,
        strategy_revision=strategy_revision,
        observed_at=observed_at,
        replay=replay,
        prior_first_class_observations=observations,
    )
    signal_state_proposal["first_class_history"] = fractal_history.reconcile_first_class_history(
        anchor_recovery["history"], fractal_events,
        rows=[row for _when, row in closed_rows], prefix_verified=True)
    signal_state_proposal["first_class_history_replay"] = anchor_recovery["replay"]
    result["signal_state_proposal"] = signal_state_proposal
    source_atoms_by_root = {
        int(root): atom
        for atom in report_payload.get("segments") or []
        for root in atom.get("source_root_l0_segment_indices") or []
    }
    funnel = {"1B": Counter(), "3B": Counter()}
    rejections: Counter[str] = Counter()
    for raw in raw_events:
        code = str(raw.get("bsp_code") or "")
        if code in funnel:
            funnel[code]["detected_historical"] += 1
            if raw.get("stock_v40_event_evidence", {}).get("verified") is True:
                funnel[code]["authoritative_role_events"] += 1
        required = _required_roots(raw)
        if raw.get("bsp_family") == "second":
            anchor = first_by_id.get((raw.get("anchor_first_event") or {}).get("event_id"))
            if anchor is None:
                continue
            required.update(_required_roots(anchor))
        source_confirmed = bool(
            required
            and all(
                root in source_atoms_by_root and source_atoms_by_root[root].get("is_sure") is True
                for root in required
            )
        )
        if source_confirmed and code in funnel:
            funnel[code]["source_confirmed"] += 1
        authority_evidence = raw.get("stock_v40_event_evidence") or {}
        is_authority_event = authority_evidence.get("verified") is True
        if not source_confirmed or (raw.get("as_of") or {}).get("verified") is not True:
            rejections["source_not_confirmed_or_snapshot_unverified"] += 1
            continue
        if is_authority_event:
            annotation = signal_annotations.get(str(raw.get("event_id")))
            if annotation is None:
                stock_screening = dict(
                    raw.get("stock_screening")
                    or first_buy_screen_by_id.get(raw.get("event_id"))
                    or {}
                )
                if code == "1B" and stock_screening.get("qualified") is not True:
                    funnel[code]["internal_proof_failed"] += 1
                    reasons = list(
                        stock_screening.get("reasons")
                        or ["internal_divergence_not_verified"]
                    )
                    for reason in reasons:
                        rejections[f"{code}:stock_screening:{reason}"] += 1
                    result["unconfirmed_events"].append({
                        "event_id": raw.get("event_id"),
                        "bsp_code": code,
                        "bsp_label": LABELS.get(code, code),
                        "event_time": raw.get("event_time"),
                        "event_price": raw.get("event_price"),
                        "confirmation_time": None,
                        "evidence_confirmation_time": None,
                        "state": "INTERNAL_DIVERGENCE_NOT_CONFIRMED",
                        "analysis_state": "HISTORICAL_MORPHOLOGY_ONLY",
                        "recommendation_status": "structural_rejected",
                        "stock_screening": stock_screening,
                    })
                    continue
                rejections["authority_event_observation_missing"] += 1
                continue
            confirmation = str(annotation["confirmation_time"])
            completion_times = [completed[root] for root in required if root in completed]
            completion_evidence_time = (
                max(completion_times, key=parse_datetime)
                if len(completion_times) == len(required) else None
            )
        else:
            if not required.issubset(completed):
                rejections["historical_event_whole_completion_missing"] += 1
                continue
            confirmation = max((completed[root] for root in required), key=parse_datetime)
            completion_evidence_time = confirmation
            annotation = {
                "first_discovered_at": None,
                "first_observed_at": None,
                "first_observed_market_time": None,
                "evidence_confirmation_time": confirmation,
                "confirmation_time": confirmation,
                "confirmation_time_basis": "whole_movement_completion_historical_diagnostic",
                "historical_first_discovery_claimed": False,
                "replay_observation": True,
            }
        event_time = parse_datetime(raw.get("event_time"))
        confirmed_at = parse_datetime(confirmation)
        if market_time is None or event_time is None or confirmed_at < event_time or confirmed_at > market_time:
            rejections["event_confirmation_time_invalid"] += 1
            continue
        if code in funnel:
            funnel[code]["event_confirmed"] += 1
        event = dict(raw)
        event.update(analysis_lane="historical_morphology", analysis_state="MORPHOLOGY_CONFIRMED",
                     state="MORPHOLOGY_CONFIRMED", formal_bsp=False, signal_confirmed=False, is_prospective=False,
                     stock_l0_structure_candidate=True,
                     confirmation_time=confirmation, observed_at=observed_at,
                     evidence_confirmation_time=annotation.get("evidence_confirmation_time"),
                     completion_evidence_time=completion_evidence_time,
                     confirmation_time_basis=annotation.get("confirmation_time_basis"),
                     first_discovered_at=annotation.get("first_discovered_at"),
                     first_observed_at=annotation.get("first_observed_at"),
                     first_observed_market_time=annotation.get("first_observed_market_time"),
                     historical_first_discovery_claimed=False,
                     discovery_time_basis=(
                         "actual_persisted_observation_ledger"
                         if annotation.get("first_observed_at") else
                         "historical_prefix_discovery_not_recorded"
                     ),
                     recommendation_basis="authoritative_l0_movement_centers",
                     execution_claimed=False,
                     candidate_bucket="confirmed", candidate_bucket_label="L0结构确认",
                     bsp_label=LABELS.get(raw.get("bsp_code"), raw.get("bsp_code")))
        if event.get("bsp_code") == "1B":
            stock_screening = dict(first_buy_screen_by_id.get(event.get("event_id")) or {
                "qualified": False, "reasons": ["first_buy_screening_missing"]
            })
        elif event.get("bsp_code") == "2B":
            anchor_id = (event.get("anchor_first_event") or {}).get("event_id")
            anchor_screen = first_buy_screen_by_id.get(anchor_id)
            qualified = bool(anchor_screen and anchor_screen.get("qualified") is True)
            stock_screening = {
                "qualified": qualified,
                "reasons": [] if qualified else ["anchor_first_buy_failed_stock_screening"],
                "rule": "stock_2b_requires_qualified_stock_1b_anchor",
                "anchor_first_event_id": anchor_id,
                "anchor_first_buy_screening": dict(anchor_screen or {}),
            }
        else:
            stock_screening = {"qualified": True, "reasons": [],
                               "rule": "stock_first_buy_gate_not_applicable"}
        event["stock_screening"] = stock_screening
        if event.get("bsp_code") == "1B":
            proof = stock_screening.get("internal_divergence") or {}
            event["internal_divergence"] = proof
            if proof.get("qualified") is not True:
                event.update(state="INTERNAL_DIVERGENCE_NOT_CONFIRMED",
                             analysis_state="HISTORICAL_MORPHOLOGY_ONLY",
                             target_level_morphology_state="MORPHOLOGY_CONFIRMED",
                             candidate_bucket="rejected", candidate_bucket_label="历史形态·内部核验未通过",
                             bsp_label="一买历史形态（内部核验未通过）")
        event["trigger"] = {"status": "NOT_EVALUATED", "reason": "stock_l0_structure_screen"}
        event["actionability"] = {"status": "STRUCTURE_SCREEN_ONLY", "reason": "not_an_online_trigger"}
        # Evaluate every closed bar since the price event, including bars in
        # the physical pending tail which are absent from the formal stream.
        invalid = event.get("invalidation") or {}
        boundary = invalid.get("price")
        side = str(event.get("side"))
        invalidated = False
        if isinstance(boundary, (int, float)):
            for when, row in closed_rows:
                if when <= event_time:
                    continue
                if (side == "buy" and float(row["low"]) < boundary) or (side == "sell" and float(row["high"]) > boundary):
                    invalidated = True
                    break
        wall_age = (market_time - confirmed_at).total_seconds() / 60
        trading_age = l0_signal_state.trading_minutes_since(
            [row for _when, row in closed_rows], since=confirmed_at, until=market_time,
        )
        event_age_bars = sum(1 for when, _row in closed_rows if event_time < when <= market_time)
        confirmation_lag_bars = sum(1 for when, _row in closed_rows if event_time < when <= confirmed_at)
        completion_confirmed_at = parse_datetime(completion_evidence_time)
        completion_evidence_lag_bars = (
            sum(
                1 for when, _row in closed_rows
                if event_time < when <= completion_confirmed_at
            )
            if completion_confirmed_at is not None else None
        )
        gap_pct = None
        if (isinstance(current_price, (int, float)) and isinstance(event.get("event_price"), (int, float))
                and float(event["event_price"]) != 0):
            gap_pct = abs(float(current_price) / float(event["event_price"]) - 1.0) * 100.0
        aged_out = event_age_bars > policy["max_event_age_bars"]
        price_too_far = (
            policy["max_entry_gap_pct"] is not None
            and (gap_pct is None or gap_pct > policy["max_entry_gap_pct"])
        )
        if invalidated:
            status = "invalidated"
        elif trading_age > expire_minutes:
            status = "expired"
        elif stock_screening.get("qualified") is not True:
            status = "structural_rejected"
        elif aged_out:
            status = "aged_out"
        elif price_too_far:
            status = "price_too_far"
        elif not is_authority_event:
            # The ordinary detector is retained for morphology/funnel
            # diagnostics only.  Whole-unit completion is not proof that the
            # BSP event itself was observable on that historical prefix.
            status = "historical_only"
        elif is_authority_event and annotation.get("replay_observation") is True:
            status = "replay_only"
        else:
            status = "eligible"
        freshness_reasons = []
        if invalidated:
            freshness_reasons.append("invalidation_boundary_broken_after_price_event")
        if trading_age > expire_minutes:
            freshness_reasons.append("event_confirmation_expired_in_closed_5m_trading_bars")
        if stock_screening.get("qualified") is not True:
            freshness_reasons.extend(
                f"stock_screening:{reason}" for reason in stock_screening.get("reasons") or []
            )
        if aged_out:
            freshness_reasons.append("price_event_too_old_in_closed_bars")
        if price_too_far:
            freshness_reasons.append(
                "entry_gap_unavailable" if gap_pct is None else "current_price_too_far_from_event_price"
            )
        if not is_authority_event:
            freshness_reasons.append("historical_morphology_confirmation_unverified")
        if is_authority_event and annotation.get("replay_observation") is True:
            freshness_reasons.append("replay_observation_not_actionable")
        # Legacy role/whole-unit observations remain useful diagnostics, but
        # only the type-specific internal + terminal-fractal proof below may
        # produce a formal recommendation for any of the six classes.
        event["legacy_screening_status"] = status
        if status == "eligible":
            status = "historical_only"
        freshness_reasons.append("terminal_fractal_formal_proof_required")
        event["freshness"] = {
            "fresh": status == "eligible",
            "age_minutes": trading_age,
            "confirmation_age_minutes": trading_age,
            "confirmation_age_trading_minutes": trading_age,
            "confirmation_wall_age_minutes": round(wall_age, 2),
            "confirmation_expire_minutes": expire_minutes,
            "event_age_bars": event_age_bars,
            "confirmation_lag_bars": confirmation_lag_bars,
            "completion_evidence_lag_bars": completion_evidence_lag_bars,
            "aged_out_at_completion_evidence": (
                completion_evidence_lag_bars > policy["max_event_age_bars"]
                if completion_evidence_lag_bars is not None else None
            ),
            "max_event_age_bars": policy["max_event_age_bars"],
            "current_price": float(current_price) if isinstance(current_price, (int, float)) else None,
            "entry_gap_pct": round(gap_pct, 6) if gap_pct is not None else None,
            "max_entry_gap_pct": policy["max_entry_gap_pct"],
            "reasons": freshness_reasons,
            "basis": "v40_event_evidence_first_observation_and_closed_5m_trading_bars",
        }
        event["recommendation_status"] = status
        event["current_price"] = event["freshness"]["current_price"]
        event["entry_gap_pct"] = event["freshness"]["entry_gap_pct"]
        event["event_revision"] = bsp_event_revision(event)
        result["events"].append(event)
        if code in funnel:
            if event.get("bsp_code") != "1B" or stock_screening.get("internal_divergence", {}).get("qualified") is True:
                funnel[code]["internal_verified"] += 1
            if status == "eligible":
                funnel[code]["eligible"] += 1
        for reason in freshness_reasons:
            rejections[f"{code}:{reason}"] += 1
    for raw in fractal_events:
        annotation = signal_annotations.get(str(raw.get("event_id")))
        if annotation is None:
            if (signal_state_proposal.get("records", {}).get(str(raw.get("event_id")), {})
                    .get("state") in {"WITHDRAWN", "INVALIDATED"}):
                continue
            raise ValueError("fractal_signal_ledger_annotation_missing")
        event = _confirmed_fractal_signal(
            raw, annotation, rows=[row for _when, row in closed_rows], policy=policy,
            expire_minutes=expire_minutes, observed_at=observed_at,
            algorithm_revision=algorithm_revision, signal_revision=signal_revision,
        )
        result["events"].append(event)
        if event["recommendation_status"] == "eligible":
            result["recommendations"].append(event)
        code = str(event.get("bsp_code"))
        if code in funnel:
            funnel[code]["fractal_signal_confirmed"] += 1
            funnel[code]["internal_verified"] += 1
            if event["recommendation_status"] == "eligible": funnel[code]["eligible"] += 1
    result["signals"] = [event for event in result["events"] if event.get("signal_confirmed") is True]
    result["withdrawn_signals"] = [dict(record) for record in signal_state_proposal["records"].values()
                                   if record.get("signal_kind") == "divergence_fractal"
                                   and record.get("state") in {"WITHDRAWN", "INVALIDATED"}]
    for key in ("events", "recommendations"):
        result[key].sort(key=lambda row: (row["confirmation_time"], row["event_time"], row["event_id"]), reverse=True)
    result["unconfirmed_events"].sort(
        key=lambda row: (str(row.get("event_time") or ""), str(row.get("event_id") or "")),
        reverse=True,
    )
    result["event_count"] = len(result["events"])
    result["bsp_rules_revision"] = BSP_RULES_REVISION
    result["funnel_counts"] = {
        code: {stage: int(count) for stage, count in counts.items()}
        for code, counts in funnel.items()
    }
    result["diagnostics"] = {
        "rejection_reasons": {reason: int(count) for reason, count in rejections.items()},
        "authority_projection_rejections": projection_diagnostics,
        "fractal_signal_diagnostics": fractal_payload.get("diagnostics") or {},
        "first_class_anchor_recovery": anchor_recovery["diagnostics"],
        "event_confirmation_policy": "v40_role_or_three_stage_fractal_first_actual_closed_prefix_observation",
        "whole_movement_completion_is_event_confirmation": False,
        "expiry_clock": "closed_5m_trading_bars",
        "price_event_age_gate_preserved": True,
    }
    attach_predictions()
    return result
