"""Adapt authoritative forming-tail evidence for the predictive shadow lane.

This module does not classify movements, publish BSPs, or authorize execution.
It binds the current native L0 endpoint to the role interpretation already
selected by the recursive engine, then exposes one compact observation per
legal A/center/C comparison.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from typing import Any, Mapping, Sequence

from chan_recursive_engine.pipeline.provisional_extreme_observation import (
    _legal_roles,
)
from chan_recursive_engine.pipeline.l0_whole_priority import rule_configuration
from chan_recursive_engine.signals.l0_terminal import l0_terminal_identity
from mt5_sync_support.closed_bars import kline_close_time, parse_kline_open_time

from ..events import source_fingerprint
from ..outer_intervals import interval_span, role_centers
from .l0_internal import (
    _bind_watch_atom,
    _bound_native,
    _healthy_owner,
    _l0_report,
    _outer_evidence,
)


SCHEMA_VERSION = "chan_predictive_window_evidence_v1"
OBSERVATION_SCHEMA = "chan_bsp_predictive_window_observation_v1"
RULES_REVISION = "chan-predictive-window-local-evidence-v1"

_MOMENTUM_REASONS = {
    "outer_complete_A_C_macd_unavailable",
    "outer_complete_A_C_area_not_divergent",
}
_PRICE_REASONS = {
    "outer_C_price_not_beyond_A_and_center_envelope",
    "outer_C_price_not_beyond_A_extreme",
    "outer_C_not_current_directional_extreme",
    "outer_C_extreme_broken",
}


def _canonical_digest(prefix: str, value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return f"{prefix}_{hashlib.sha256(encoded).hexdigest()[:32]}"


def _time(value: Any) -> datetime:
    return parse_kline_open_time(value)


def _same_price(left: Any, right: Any) -> bool:
    try:
        return math.isclose(
            float(left), float(right), rel_tol=1e-10, abs_tol=1e-8
        )
    except (TypeError, ValueError):
        return False


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [
            int(value)
            for value in row.get("source_root_l0_segment_indices") or []
        ]
    except (TypeError, ValueError):
        return []


def _normalized_level(base_level: str) -> str:
    return str(base_level or "").strip().upper().removeprefix("KL_TYPE_K_")


def _bar_close_text(row: Mapping[str, Any], base_level: str) -> str:
    return kline_close_time(
        row, base_level=_normalized_level(base_level)
    ).strftime("%Y-%m-%d %H:%M:%S")


def _current_fractal(
    *,
    native: Mapping[str, Any],
    terminal_source: Mapping[str, Any],
    closed_klines: Sequence[Mapping[str, Any]],
    market_cutoff: str,
    base_level: str,
) -> dict[str, Any]:
    direction = _direction(native)
    kind = "bottom" if direction == "down" else "top"
    extreme_key = "low" if direction == "down" else "high"
    try:
        endpoint = int(native["end_bar_idx"])
    except (KeyError, TypeError, ValueError):
        return {"valid": False, "reason": "native_endpoint_index_invalid"}
    if not 0 <= endpoint < len(closed_klines):
        return {"valid": False, "reason": "native_endpoint_outside_prefix"}
    pivot = closed_klines[endpoint]
    if (_time(pivot["time"]) != _time(native["t2"])
            or not _same_price(pivot[extreme_key], native["p2"])):
        return {"valid": False, "reason": "native_endpoint_kline_binding_mismatch"}
    candidates: list[dict[str, Any]] = []
    future = False
    for raw in terminal_source.get("fractals") or []:
        if not isinstance(raw, Mapping):
            continue
        if (
            str(raw.get("type") or raw.get("kind") or "").strip().lower()
            != kind
            or raw.get("confirmed") is not True
            or raw.get("invalidated") is True
            or raw.get("valid") is False
            or raw.get("is_valid") is False
        ):
            continue
        middle = raw.get("middle") or {}
        right = raw.get("right") or {}
        try:
            middle_begin = int(middle["raw_begin_bar_idx"])
            middle_end = int(middle["raw_end_bar_idx"])
            formed = int(raw["formed_at_bar_idx"])
            right_end = int(right["raw_end_bar_idx"])
            right_time = right["time_end"]
        except (KeyError, TypeError, ValueError):
            continue
        if (
            not middle_begin <= endpoint <= middle_end
            or not _same_price(middle.get(extreme_key), native.get("p2"))
            or formed != right_end
        ):
            continue
        if not 0 <= middle_begin <= endpoint <= middle_end < formed < len(closed_klines):
            future = True
            continue
        right_bar = closed_klines[formed]
        confirmed_at = _bar_close_text(right_bar, base_level)
        if (_time(right_time) != _time(right_bar["time"])
                or raw.get("formed_at_time") != confirmed_at
                or _time(confirmed_at) > _time(market_cutoff)):
            future = True
            continue
        candidates.append(
            {
                "valid": True,
                "type": kind,
                "fractal_idx": raw.get("idx"),
                "extreme_time": str(native.get("t2") or ""),
                "extreme_price": float(native["p2"]),
                "confirmed_at": confirmed_at,
                "formed_at_bar_idx": formed,
                "source": "native_terminal_source_v1",
            }
        )
    if len(candidates) == 1:
        return candidates[0]
    return {
        "valid": False,
        "type": kind,
        "extreme_time": None,
        "extreme_price": None,
        "confirmed_at": None,
        "reason": (
            "native_endpoint_fractal_not_unique"
            if len(candidates) > 1
            else "native_endpoint_fractal_future"
            if future
            else "native_endpoint_fractal_missing"
        ),
        "source": "native_terminal_source_v1",
    }


def _local_structure_blockers(native, strokes, closed_klines) -> list[str]:
    """Use the Rust stroke/price/time binding already used by the L0 observer."""
    if native.get("is_sure") is not False:
        return ["native_terminal_not_forming"]
    try:
        _, chain = _bound_native(native, strokes_by_idx=strokes, rows=closed_klines, offset=0)
    except (KeyError, TypeError, ValueError) as exc:
        return [str(exc)]
    return [] if len(chain) >= 3 else ["native_terminal_local_structure_insufficient"]


def _extreme_path_blockers(
    *,
    native: Mapping[str, Any],
    closed_klines: Sequence[Mapping[str, Any]],
    macd_prefix: Any,
) -> list[str]:
    try:
        endpoint = int(macd_prefix.position(native.get("t2")))
        extreme = float(native["p2"])
    except (KeyError, TypeError, ValueError, StopIteration):
        return ["native_terminal_extreme_position_unbound"]
    if not 0 <= endpoint < len(closed_klines):
        return ["native_terminal_extreme_position_unbound"]
    direction = _direction(native)
    for row in closed_klines[endpoint + 1 :]:
        try:
            broken = (
                float(row["low"]) < extreme
                if direction == "down"
                else float(row["high"]) > extreme
            )
        except (KeyError, TypeError, ValueError):
            return ["closed_kline_price_path_invalid"]
        if broken:
            return ["current_extreme_broken_after_endpoint"]
    return []


def _role_owner(
    owner: Mapping[str, Any], atoms: Mapping[int, Mapping[str, Any]]
) -> tuple[dict[str, Any], list[str]]:
    result = dict(owner)
    if result.get("forming_complete_role_diagnostic") or result.get(
        "l0_whole_priority_role_facts"
    ):
        return result, []
    configuration = rule_configuration()
    if configuration["ruleset"] != "ver9" or configuration["endpoint_policy"] != "legacy_compatible":
        return result, ["open_role_replay_unavailable_for_current_rules"]
    try:
        source = [atoms[int(idx)] for idx in result.get("segment_indices") or []]
    except (KeyError, TypeError, ValueError):
        return result, ["authoritative_l0_owner_source_missing"]
    roles, failures = _legal_roles(source, open_roles=True)
    if roles.get("valid") is True and not failures:
        result["forming_complete_role_diagnostic"] = roles
        return result, []
    return result, sorted(
        set(["authoritative_open_role_observation_unavailable", *failures])
    )


def _single_center_evidence(
    *,
    owner: Mapping[str, Any],
    atoms: Mapping[int, Mapping[str, Any]],
    center: Mapping[str, Any],
    atom: Mapping[str, Any],
    native: Mapping[str, Any],
) -> dict[str, Any]:
    """Reuse the formal PZBC a+A+b interval and price rules without MACD."""

    reasons = [
        str(value) for value in owner.get("_internal_owner_health_reasons") or []
    ]
    try:
        core_start = int(center["core_start_seg_idx"])
        center_end = int(center["end_seg_idx"])
        center_indices = [int(value) for value in center["segment_indices"]]
        connectors = [int(value) for value in center["connector_global_indices"]]
        leaves = [int(value) for value in center["leave_global_indices"]]
    except (KeyError, TypeError, ValueError):
        return {"qualified": False, "reasons": ["outer_center_indices_invalid"]}
    a_ids = [idx for idx in connectors if idx < core_start]
    allowed = set(connectors + leaves)
    c_ids: list[int] = []
    cursor = center_end + 1
    while cursor in allowed:
        c_ids.append(cursor)
        cursor += 1
    if (
        not a_ids
        or a_ids != list(range(a_ids[0], core_start))
        or not c_ids
        or any(idx not in atoms for idx in [*a_ids, *c_ids, *center_indices])
    ):
        return {"qualified": False, "reasons": ["outer_complete_A_or_C_missing"]}
    entry_rows = [atoms[idx] for idx in a_ids]
    exit_rows = [atoms[idx] for idx in c_ids]
    direction = _direction(native)
    if (
        len(entry_rows) % 2 != 1
        or len(exit_rows) % 2 != 1
        or _direction(owner) != direction
        or _direction(entry_rows[0]) != direction
        or _direction(entry_rows[-1]) != direction
        or _direction(exit_rows[0]) != direction
        or _direction(exit_rows[-1]) != direction
    ):
        reasons.append("outer_complete_A_C_direction_mismatch")
    if (
        any(row.get("is_sure") is not True for row in entry_rows)
        or any(row.get("is_sure") is not True for row in exit_rows[:-1])
        or any(atoms[idx].get("is_sure") is not True for idx in center_indices)
    ):
        reasons.append("outer_complete_A_C_source_not_confirmed")
    if int(exit_rows[-1].get("idx", -1)) != int(atom.get("idx", -2)):
        reasons.append("outer_C_native_binding_mismatch")
    try:
        a_span = interval_span(entry_rows, direction=direction)
        c_span = interval_span(exit_rows, direction=direction)
    except (KeyError, TypeError, ValueError):
        return {"qualified": False, "reasons": ["outer_complete_A_or_C_missing"]}
    previous_extreme = float(
        a_span["high"] if direction == "up" else a_span["low"]
    )
    current_extreme = float(
        c_span["high"] if direction == "up" else c_span["low"]
    )
    terminal_extreme = max(
        float(exit_rows[-1].get("p1")),
        float(exit_rows[-1].get("p2")),
        float(exit_rows[-1].get("high", -math.inf)),
    ) if direction == "up" else min(
        float(exit_rows[-1].get("p1")),
        float(exit_rows[-1].get("p2")),
        float(exit_rows[-1].get("low", math.inf)),
    )
    if not _same_price(current_extreme, terminal_extreme):
        reasons.append("outer_C_terminal_not_complete_interval_extreme")
    if not _same_price(native.get("p2"), current_extreme):
        reasons.append("outer_C_not_current_directional_extreme")
    price_break = (
        current_extreme > previous_extreme
        if direction == "up"
        else current_extreme < previous_extreme
    )
    if not price_break:
        reasons.append("outer_C_price_not_beyond_A_extreme")
    return {
        "qualified": not reasons,
        "reasons": sorted(set(reasons)),
        "entry_interval": a_span,
        "exit_interval": c_span,
        "current_extreme": bool(price_break),
        "structure_type": "single_center_consolidation_divergence",
        "center": dict(center),
    }


def _macd_contract(macd_prefix: Any) -> tuple[Sequence[Mapping[str, Any]], Any, str, str]:
    rows = getattr(macd_prefix, "rows", ()) or ()
    periods = getattr(macd_prefix, "periods", None)
    revision = str(getattr(macd_prefix, "revision", "") or "")
    area_unit = str(
        getattr(
            macd_prefix,
            "area_unit",
            "sum_abs_directional_histogram_per_closed_bar",
        )
    )
    return rows, periods, revision, area_unit


def _full_context(
    *,
    legacy_observation: Mapping[str, Any],
    side: str,
    bsp_code: str,
    c_span: Mapping[str, Any],
    source_revision: str,
    contract: Mapping[str, Any],
) -> tuple[bool, list[str], bool | None]:
    blockers = [str(reason) for reason in contract.get("errors") or []]
    if contract.get("passed") is not True or contract.get("error_count", 0):
        blockers.append("authoritative_bundle_contract_failed")
    if legacy_observation.get("quality_blocked") is not False:
        blockers.append("legacy_quality_gate_blocked")
    if legacy_observation.get("source_revision") != source_revision:
        blockers.append("legacy_hypothesis_source_mismatch")
    diagnostics = legacy_observation.get("diagnostics") or {}
    for field in ("quality_gate_missing", "pending_errors"):
        blockers.extend(f"legacy_{field}:{reason}" for reason in diagnostics.get(field) or [])
    expected_kind = {
        "1B": "B1",
        "1S": "S1",
        "PZBC_B": "PZBC_B",
        "PZBC_S": "PZBC_S",
    }[bsp_code]
    matching = [
        row
        for row in legacy_observation.get("hypotheses") or []
        if isinstance(row, Mapping)
        and str(row.get("side") or "") == side
        and str(row.get("kind") or row.get("bsp_code") or "") == expected_kind
        and str((row.get("anchor") or {}).get("stable_identity", {}).get("time") or "")
        == str(c_span.get("t1") or "")
        and _same_price(
            (row.get("anchor") or {}).get("stable_identity", {}).get("price"),
            c_span.get("p1"),
        )
    ]
    if len(matching) != 1:
        blockers.append("legacy_type_anchor_hypothesis_missing_or_ambiguous")
    else:
        hypothesis = matching[0]
        if hypothesis.get("policy_passed") is not True:
            blockers.append("legacy_direction_policy_blocked")
        if hypothesis.get("operation_eligible") is not True:
            blockers.append("legacy_operation_eligibility_blocked")
        if hypothesis.get("temporal_scope") != "current":
            blockers.append("legacy_hypothesis_not_current")
        if hypothesis.get("journal_lifecycle") != "active":
            blockers.append("legacy_hypothesis_not_active")
        for field in ("invalidation", "local_invalidation", "frozen_invalidation", "frozen_local_invalidation"):
            if (hypothesis.get(field) or {}).get("triggered") is True:
                blockers.append(f"legacy_{field}_triggered")
        blockers.extend(f"legacy_requirement:{reason}" for reason in hypothesis.get("missing_evidence") or [])
        blockers.extend(f"legacy_operation_blocker:{reason}" for reason in hypothesis.get("operation_blockers") or [])
    # This OHLC replay has no source for time-matched contract costs. A caller's
    # ad-hoc passed boolean cannot stand in for the existing execution framework.
    blockers.append("execution_cost_gate_unknown")
    return False, sorted(set(blockers)), None


def build_predictive_window_evidence(
    *,
    bundle: Mapping[str, Any],
    terminal_source: Mapping[str, Any] | None,
    closed_klines: Sequence[Mapping[str, Any]],
    macd_prefix: Any,
    market_cutoff: str,
    closed_bar_seq: int,
    source_revision: str,
    symbol: str,
    base_level: str,
    legacy_observation: Mapping[str, Any],
    contract: Mapping[str, Any],
    replay_received_at_utc: str | None = None,
) -> dict[str, Any]:
    """Build flat, shadow-only observations from one proven closed prefix."""

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "rules_revision": RULES_REVISION,
        "status": "unavailable",
        "reason": "native_terminal_source_missing",
        "observations": [],
        "evaluations": [],
        "execution_allowed": False,
    }
    if not isinstance(terminal_source, Mapping) or not closed_klines:
        return result
    rows, periods, macd_revision, area_unit = _macd_contract(macd_prefix)
    if (not rows or len(rows) != len(closed_klines) or not periods
            or not macd_revision or not area_unit):
        result["reason"] = "shared_macd_prefix_contract_missing"
        return result
    if (macd_revision != source_revision or legacy_observation.get("source_revision") != source_revision
            or str(bundle.get("symbol", "")).upper() != str(symbol).upper()
            or _normalized_level(bundle.get("base_level", "")) != _normalized_level(base_level)):
        result["reason"] = "predictive_source_scope_or_revision_mismatch"
        return result
    latest_bar = closed_klines[-1]
    latest_open = str(latest_bar.get("time") or latest_bar.get("time_key") or "")
    latest_macd = rows[-1]
    latest_macd_time = str(
        latest_macd.get("time_key") or latest_macd.get("time") or ""
    )
    try:
        latest_close = _bar_close_text(latest_bar, base_level)
        terminal_schema = int(terminal_source.get("schema_version") or 0)
    except (TypeError, ValueError, KeyError):
        result["reason"] = "current_prefix_clock_invalid"
        return result
    if (
        terminal_schema != 1
        or _time(terminal_source.get("as_of_bar_time")) != _time(latest_open)
        or _time(terminal_source.get("as_of_close_time")) != _time(market_cutoff)
        or _time(latest_close) != _time(market_cutoff)
        or _time(latest_macd_time) != _time(latest_open)
    ):
        result["reason"] = "current_prefix_clock_mismatch"
        return result
    try:
        report = _l0_report(bundle)
        owner, atoms = _healthy_owner(report)
    except (KeyError, TypeError, ValueError) as exc:
        result["reason"] = str(exc)
        return result
    owner, role_failures = _role_owner(owner, atoms)
    owner_reasons = sorted(
        set(
            [
                str(value)
                for value in owner.get("_internal_owner_health_reasons") or []
            ]
            + role_failures
        )
    )
    try:
        centers = role_centers(owner) if not role_failures else []
    except (KeyError, TypeError, ValueError) as exc:
        centers = []
        owner_reasons.append(str(exc))
    if not centers:
        result.update(
            status="ok",
            reason="",
            evaluations=[
                {
                    "status": "BLOCKED",
                    "reason": "outer_center_missing",
                    "structure_blockers": sorted(
                        set([*owner_reasons, "outer_center_missing"])
                    ),
                }
            ],
        )
        return result

    current_center = centers[-1]
    core_atoms = [atoms[int(idx)] for idx in current_center["core_segment_indices"]]
    prior_core = ([atoms[int(idx)] for idx in centers[-2]["core_segment_indices"]]
                  if len(centers) > 1 else [])
    origin = atoms[owner["segment_indices"][0]]
    center_core_roots = [
        root
        for idx in current_center.get("core_segment_indices") or []
        for root in _roots(atoms.get(int(idx), {}))
    ]
    native_rows = terminal_source.get("segments") or []
    stroke_rows = terminal_source.get("strokes") or []
    try:
        strokes = {int(row["idx"]): row for row in stroke_rows}
        if len(strokes) != len(stroke_rows):
            raise ValueError("native_stroke_idx_not_unique")
    except (KeyError, TypeError, ValueError):
        result["reason"] = "native_stroke_source_invalid"
        return result
    for native in native_rows[-2:]:
        try:
            atom = _bind_watch_atom(native, atoms)
        except (KeyError, TypeError, ValueError) as exc:
            result["evaluations"].append({"status": "BLOCKED", "reason": str(exc)})
            continue
        local_errors = _local_structure_blockers(native, strokes, closed_klines)
        if local_errors:
            result["evaluations"].append({"status": "BLOCKED", "reason": local_errors[0],
                                          "terminal_identity": l0_terminal_identity(native)})
            continue
        outer = (
            _single_center_evidence(
                owner=owner,
                atoms=atoms,
                center=current_center,
                atom=atom,
                native=native,
            )
            if len(centers) == 1
            else _outer_evidence(
                unit=owner,
                atoms=atoms,
                atom=atom,
                native=native,
                rows=(),
                macd_rows=(),
            )
        )
        a_span = outer.get("entry_interval") or {}
        c_span = outer.get("exit_interval") or {}
        if not a_span or not c_span:
            result["evaluations"].append(
                {
                    "status": "BLOCKED",
                    "reason": str(
                        (outer.get("reasons") or ["outer_complete_A_or_C_missing"])[0]
                    ),
                    "structure_blockers": sorted(
                        set([*owner_reasons, *(outer.get("reasons") or [])])
                    ),
                    "terminal_identity": l0_terminal_identity(native),
                }
            )
            continue
        direction = _direction(native)
        side = "buy" if direction == "down" else "sell"
        reasons = sorted(set(str(value) for value in outer.get("reasons") or []))
        structure_blockers = sorted(
            set(
                owner_reasons
                + [
                    reason
                    for reason in reasons
                    if reason not in _MOMENTUM_REASONS | _PRICE_REASONS
                ]
            )
        )
        price_blockers = sorted(
            set(reason for reason in reasons if reason in _PRICE_REASONS)
        )
        if outer.get("current_extreme") is not True:
            price_blockers.append("outer_C_not_current_directional_extreme")
        price_blockers.extend(
            _extreme_path_blockers(
                native=native,
                closed_klines=closed_klines,
                macd_prefix=macd_prefix,
            )
        )
        price_blockers = sorted(set(price_blockers))
        try:
            a_area = float(
                macd_prefix.directional_area(
                    a_span["t1"], a_span["t2"], direction
                )
            )
            c_struct_area = float(
                macd_prefix.directional_area(
                    c_span["t1"], c_span["t2"], direction
                )
            )
            c_visible_area = float(
                macd_prefix.directional_area(
                    c_span["t1"], latest_macd_time, direction
                )
            )
            histogram = float(latest_macd["macd"])
            current_bar_area = max(
                histogram if direction == "up" else -histogram,
                0.0,
            ) if _time(latest_macd_time) > _time(c_span["t1"]) else 0.0
        except (KeyError, TypeError, ValueError, OverflowError):
            result["evaluations"].append(
                {
                    "status": "BLOCKED",
                    "reason": "shared_macd_area_contract_invalid",
                    "terminal_identity": l0_terminal_identity(native),
                }
            )
            continue
        numeric = [
            a_area,
            c_struct_area,
            c_visible_area,
            current_bar_area,
            histogram,
        ]
        if any(not math.isfinite(value) for value in numeric) or a_area <= 0:
            result["evaluations"].append(
                {
                    "status": "BLOCKED",
                    "reason": "shared_macd_area_contract_invalid",
                    "terminal_identity": l0_terminal_identity(native),
                }
            )
            continue
        comparison_fingerprint = _canonical_digest(
            "comparison",
            {
                "center_core": source_fingerprint(core_atoms),
                "prior_core": source_fingerprint(prior_core) if prior_core else None,
                "owner_start": [origin["t1"], origin["p1"]],
                "a": source_fingerprint([atoms[idx] for idx in a_span["source_atomic_segment_indices"]]),
            },
        )
        c_origin_fingerprint = _canonical_digest(
            "c_origin",
            {
                "direction": direction,
                "t1": c_span.get("t1"),
                "p1": c_span.get("p1"),
            },
        )
        opportunity_id = _canonical_digest(
            "predictive_opportunity",
            {
                "symbol": str(symbol).upper(),
                "base_level": str(base_level).upper(),
                "structure_level": "L0",
                "operation_level": "L1",
                "side": side,
                "comparison_fingerprint": comparison_fingerprint,
                "c_origin_fingerprint": c_origin_fingerprint,
            },
        )
        fractal = _current_fractal(
            native=native,
            terminal_source=terminal_source,
            closed_klines=closed_klines,
            market_cutoff=market_cutoff,
            base_level=base_level,
        )
        bsp_code = (
            "PZBC_B"
            if len(centers) == 1 and side == "buy"
            else "PZBC_S"
            if len(centers) == 1
            else "1B"
            if side == "buy"
            else "1S"
        )
        full_context_ok, context_blockers, cost_gate_ok = _full_context(
            legacy_observation=legacy_observation,
            side=side,
            bsp_code=bsp_code,
            c_span=c_span,
            source_revision=source_revision,
            contract=contract,
        )
        observation = {
            "schema_version": OBSERVATION_SCHEMA,
            "opportunity_id": opportunity_id,
            "source_stage": "PREWATCH",
            "symbol": str(symbol).upper(),
            "base_level": str(base_level).upper(),
            "structure_level": "L0",
            "operation_level": "L1",
            "bsp_code": bsp_code,
            "structure_type": str(
                outer.get("structure_type")
                or "two_center_trend_divergence"
            ),
            "side": side,
            "direction": direction,
            "comparison_fingerprint": comparison_fingerprint,
            "c_origin_fingerprint": c_origin_fingerprint,
            "closed_bar_seq": int(closed_bar_seq),
            "closed_bar_open_time": latest_open,
            "closed_bar_close_time": market_cutoff,
            "period_seconds": int(
                (_time(market_cutoff) - _time(latest_open)).total_seconds()
            ),
            "high": float(latest_bar["high"]),
            "low": float(latest_bar["low"]),
            "close": float(latest_bar["close"]),
            "histogram": histogram,
            "macd_revision": macd_revision,
            "macd_periods": periods,
            "area_unit": area_unit,
            "a_directional_area": a_area,
            "c_struct_directional_area": c_struct_area,
            "c_visible_directional_area": c_visible_area,
            "current_bar_directional_area": current_bar_area,
            "structure_ok": not structure_blockers,
            "structure_blockers": structure_blockers,
            "price_position_ok": not price_blockers,
            "price_position_blockers": price_blockers,
            "current_extreme_time": str(native.get("t2") or ""),
            "current_extreme_price": float(native["p2"]),
            "current_extreme_identity": l0_terminal_identity(native),
            "fractal_valid": fractal.get("valid") is True,
            "fractal_extreme_time": fractal.get("extreme_time"),
            "fractal_extreme_price": fractal.get("extreme_price"),
            "fractal_confirmed_at": fractal.get("confirmed_at"),
            "fractal_reason": fractal.get("reason", ""),
            "full_context_ok": full_context_ok,
            "context_blockers": context_blockers,
            "cost_gate_ok": cost_gate_ok,
            "source_revision": str(source_revision),
            "received_at": replay_received_at_utc,
            "source_lane": "authoritative_forming_l0_role_observation",
            "execution_allowed": False,
        }
        if not structure_blockers:
            result["observations"].append(observation)
        result["evaluations"].append(
            {
                "status": "BLOCKED" if structure_blockers or price_blockers else "ADMITTED",
                "reason": next(iter(structure_blockers or price_blockers), ""),
                "opportunity_id": opportunity_id,
                "bsp_code": bsp_code,
                "formal_bsp": False,
                "parent": {**{key: owner.get(key) for key in ("final_unit_id", "direction", "completion_state", "segment_indices")},
                           "origin_time": origin["t1"], "origin_price": origin["p1"]},
                "comparison": {
                    "a": a_span, "c": c_span,
                    "b": {key: current_center.get(key) for key in ("zd", "zg", "dd", "gg", "core_segment_indices", "segment_indices")},
                    "core_source_fingerprint": source_fingerprint(core_atoms),
                    "core_root_indices": center_core_roots,
                },
                "terminal_identity": l0_terminal_identity(native),
                "structure_blockers": structure_blockers,
                "price_position_blockers": price_blockers,
                "source_revision": str(source_revision),
                "source_lane": "authoritative_forming_l0_role_observation",
                "a_directional_area": a_area,
                "c_struct_directional_area": c_struct_area,
                "c_visible_directional_area": c_visible_area,
                "current_bar_directional_area": current_bar_area,
                "current_extreme_time": native.get("t2"),
                "current_extreme_price": native.get("p2"),
                "fractal_valid": fractal.get("valid") is True,
                "fractal_reason": fractal.get("reason", ""),
                "full_context_ok": full_context_ok,
                "context_blockers": context_blockers,
                "cost_gate_ok": cost_gate_ok,
            }
        )
    if not result["evaluations"]:
        result["evaluations"].append({"status": "BLOCKED", "reason": "native_forming_terminal_missing"})
    result.update(status="ok", reason="")
    return result


__all__ = [
    "RULES_REVISION",
    "SCHEMA_VERSION",
    "build_predictive_window_evidence",
]
