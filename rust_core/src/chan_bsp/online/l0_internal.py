"""Current-prefix L0 internal divergence observations for MT5.

The builder is deliberately stateless.  It consumes the existing V33 L0
report and the Rust terminal source exported for the same closed prefix.  It
does not classify external L0 atoms again, write observer state, or publish a
formal BSP.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from typing import Any, Mapping, Sequence

from a_share_scanner.internal_prediction import analyze_internal_prediction
from chan_bsp.first_class import _center_relation, _contiguous_legs
from chan_bsp.macd import completed_leg_directional_macd_area_proxy
from chan_bsp.outer_intervals import (
    center_range_violations,
    complete_outer_intervals,
    interval_macd_metrics,
    interval_span,
    role_centers,
)
from chan_recursive_engine.signals.l0_terminal import l0_terminal_identity
from chan_recursive_engine.signals.macd_divergence import (
    build_segment_macd_metrics_by_idx,
)
from mt5_sync_support.closed_bars import (
    kline_close_time,
    parse_kline_open_time,
)


SCHEMA_VERSION = "mt5_l0_internal_observations_v1"
RULES_REVISION = "native-parent-pen-intercenter-terminal-area-v1"
MAX_AGE_BARS = 48


class _SourceError(ValueError):
    """A broken cross-source binding, rather than a rejected setup."""


def _parse_time(value: Any) -> datetime:
    return parse_kline_open_time(value)


def _time_text(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _row_open_time(row: Mapping[str, Any]) -> datetime:
    return _parse_time(row.get("time") or row.get("time_key") or row.get("datetime")
                       or row.get("timestamp"))


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _same_price(left: Any, right: Any) -> bool:
    try:
        a, b = float(left), float(right)
    except (TypeError, ValueError):
        return False
    return (math.isfinite(a) and math.isfinite(b)
            and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-8))


def _same_geometry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    try:
        return (_direction(left) == _direction(right)
                and _parse_time(left.get("t1")) == _parse_time(right.get("t1"))
                and _parse_time(left.get("t2")) == _parse_time(right.get("t2"))
                and _same_price(left.get("p1"), right.get("p1"))
                and _same_price(left.get("p2"), right.get("p2")))
    except (TypeError, ValueError):
        return False


def _low(row: Mapping[str, Any]) -> float:
    return min(
        float(row[key]) for key in ("p1", "p2", "low")
        if row.get(key) is not None
    )


def _high(row: Mapping[str, Any]) -> float:
    return max(
        float(row[key]) for key in ("p1", "p2", "high")
        if row.get(key) is not None
    )


def _roots(row: Mapping[str, Any]) -> list[int]:
    raw = row.get("source_root_l0_segment_indices") or []
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        return []
    try:
        return [int(value) for value in raw]
    except (TypeError, ValueError):
        return []


def _digest(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalized_level(base_level: str) -> str:
    value = str(base_level or "").strip().upper()
    return value.removeprefix("KL_TYPE_K_")


def _l0_report(bundle: Mapping[str, Any]) -> Mapping[str, Any]:
    for row in (bundle.get("analysis_report") or {}).get("levels") or []:
        if isinstance(row, Mapping) and str(row.get("level") or "").upper() == "L0":
            payload = row.get("payload")
            if isinstance(payload, Mapping):
                return payload
    raise _SourceError("authoritative_l0_report_missing")


def _healthy_owner(report: Mapping[str, Any]) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    atoms: dict[int, dict[str, Any]] = {}
    root_owners: dict[int, int] = {}
    for raw in report.get("segments") or []:
        if not isinstance(raw, Mapping):
            raise _SourceError("authoritative_l0_atom_invalid")
        atom = dict(raw)
        try:
            idx = int(atom["idx"])
        except (KeyError, TypeError, ValueError):
            raise _SourceError("authoritative_l0_atom_idx_invalid") from None
        roots = _roots(atom)
        if idx in atoms or len(roots) != 1 or roots[0] in root_owners:
            raise _SourceError("authoritative_l0_atom_root_not_unique")
        atoms[idx] = atom
        root_owners[roots[0]] = idx
    units = report.get("final_units") or []
    if not atoms:
        raise _SourceError("authoritative_l0_atoms_missing")
    if not units:
        return {"_internal_owner_health_reasons": [
            "authoritative_l0_forming_owner_missing"
        ]}, atoms
    if not isinstance(units[-1], Mapping):
        raise _SourceError("authoritative_l0_forming_owner_invalid")
    unit = dict(units[-1])
    health_reasons: list[str] = []
    if unit.get("completion_state") != "forming":
        health_reasons.append("authoritative_l0_owner_not_forming")
    if unit.get("unit_type") != "boundary_pending" or unit.get("is_sure") is not False:
        health_reasons.append("authoritative_l0_owner_not_boundary_pending")
    if unit.get("boundary_pending_side", "suffix") not in {"suffix", "both"}:
        health_reasons.append("authoritative_l0_owner_not_suffix")
    if unit.get("forming_kind") in {"blocked_suffix", "residual"}:
        health_reasons.append("authoritative_l0_owner_blocked")
    if (unit.get("hard_structure_violations") or unit.get("historical_prefix_excluded")
            or unit.get("forming_role_frontier_witness")
            or unit.get("forming_unabsorbable_ddgg_witness")
            or unit.get("reverse_origin_witness")):
        health_reasons.append("authoritative_l0_owner_hard_failure")
    if (unit.get("unresolved_reason", "rightmost_walk_still_forming")
            != "rightmost_walk_still_forming"):
        health_reasons.append("authoritative_l0_owner_unresolved_reason_invalid")
    try:
        indices = [int(value) for value in unit.get("segment_indices") or []]
    except (TypeError, ValueError):
        raise _SourceError("authoritative_l0_owner_indices_invalid") from None
    if not indices or len(indices) != len(set(indices)) or any(idx not in atoms for idx in indices):
        raise _SourceError("authoritative_l0_owner_source_missing")
    source = [atoms[idx] for idx in indices]
    if any(not _contiguous_legs(left, right) for left, right in zip(source, source[1:])):
        raise _SourceError("authoritative_l0_owner_source_not_contiguous")
    unit["_internal_owner_health_reasons"] = sorted(set(health_reasons))
    return unit, atoms


def _validate_prefix(
    *, terminal_source: Mapping[str, Any], klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]], base_level: str,
) -> tuple[list[dict[str, Any]], list[datetime], int, str]:
    if int(terminal_source.get("schema_version") or 0) != 1:
        raise _SourceError("native_terminal_schema_mismatch")
    rows = [row for row in klines if isinstance(row, Mapping)]
    if len(rows) != len(klines) or not rows:
        raise _SourceError("closed_kline_prefix_missing")
    times = [_row_open_time(row) for row in rows]
    if any(right <= left for left, right in zip(times, times[1:])):
        raise _SourceError("closed_kline_prefix_time_not_unique_increasing")
    positions = {value: idx for idx, value in enumerate(times)}
    if len(positions) != len(times):
        raise _SourceError("closed_kline_prefix_time_not_unique_increasing")
    opened = times[-1]
    close = kline_close_time(rows[-1], base_level=_normalized_level(base_level))
    if (_parse_time(terminal_source.get("as_of_bar_time")) != opened
            or _parse_time(terminal_source.get("as_of_close_time")) != close):
        raise _SourceError("native_terminal_prefix_clock_mismatch")
    if not macd_rows or len(macd_rows) != len(rows):
        raise _SourceError("shared_macd_prefix_mismatch")
    for macd, opened_at in zip(macd_rows, times):
        if not isinstance(macd, Mapping):
            raise _SourceError("shared_macd_prefix_mismatch")
        if _parse_time(macd.get("time_key") or macd.get("time")) != opened_at:
            raise _SourceError("shared_macd_prefix_mismatch")
        try:
            values = [float(macd[key]) for key in ("macd", "dif", "dea")]
        except (KeyError, TypeError, ValueError):
            raise _SourceError("shared_macd_prefix_mismatch") from None
        if any(not math.isfinite(value) for value in values):
            raise _SourceError("shared_macd_prefix_mismatch")

    strokes = terminal_source.get("strokes")
    natives = terminal_source.get("segments")
    fractals = terminal_source.get("fractals")
    if (not isinstance(strokes, Sequence) or isinstance(strokes, (str, bytes, bytearray))
            or not isinstance(natives, Sequence) or isinstance(natives, (str, bytes, bytearray))
            or not isinstance(fractals, Sequence) or isinstance(fractals, (str, bytes, bytearray))):
        raise _SourceError("native_terminal_collections_invalid")

    offsets: set[int] = set()

    def bind_index(local: Any, timestamp: Any, label: str) -> int:
        try:
            local_idx = int(local)
            actual = positions[_parse_time(timestamp)]
        except (KeyError, TypeError, ValueError):
            raise _SourceError(f"{label}_time_index_binding_invalid") from None
        offsets.add(actual - local_idx)
        return actual

    for row in [*strokes, *natives]:
        if not isinstance(row, Mapping):
            raise _SourceError("native_terminal_row_invalid")
        bind_index(row.get("begin_bar_idx"), row.get("t1"), "native")
        bind_index(row.get("end_bar_idx"), row.get("t2"), "native")
    for fractal in fractals:
        if not isinstance(fractal, Mapping):
            raise _SourceError("native_fractal_row_invalid")
        for key in ("left", "middle", "right"):
            element = fractal.get(key)
            if not isinstance(element, Mapping):
                raise _SourceError("native_fractal_source_range_missing")
            begin = bind_index(element.get("raw_begin_bar_idx"), element.get("time_begin"),
                               "native_fractal")
            end = bind_index(element.get("raw_end_bar_idx"), element.get("time_end"),
                             "native_fractal")
            if begin > end:
                raise _SourceError("native_fractal_source_range_invalid")
        try:
            formed = int(fractal["formed_at_bar_idx"])
            right_end = int(dict(fractal["right"])["raw_end_bar_idx"])
        except (KeyError, TypeError, ValueError):
            raise _SourceError("native_fractal_formed_index_invalid") from None
        if formed != right_end:
            raise _SourceError("native_fractal_formed_index_invalid")
    if len(offsets) != 1:
        raise _SourceError("native_terminal_bar_index_offset_not_uniform")
    offset = next(iter(offsets))
    if offset < 0:
        raise _SourceError("native_terminal_bar_index_offset_invalid")
    return rows, times, offset, _time_text(close)


def _rebase_stroke(
    stroke: Mapping[str, Any], *, offset: int, rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    result = dict(stroke)
    try:
        begin = int(stroke["begin_bar_idx"]) + offset
        end = int(stroke["end_bar_idx"]) + offset
    except (KeyError, TypeError, ValueError):
        raise _SourceError("native_stroke_bar_index_invalid") from None
    if not 0 <= begin < end < len(rows):
        raise _SourceError("native_stroke_bar_index_out_of_prefix")
    direction = _direction(stroke)
    if direction not in {"up", "down"}:
        raise _SourceError("native_stroke_direction_invalid")
    if (_row_open_time(rows[begin]) != _parse_time(stroke.get("t1"))
            or _row_open_time(rows[end]) != _parse_time(stroke.get("t2"))):
        raise _SourceError("native_stroke_bar_time_mismatch")
    begin_key, end_key = (("high", "low") if direction == "down" else ("low", "high"))
    if (not _same_price(stroke.get("p1"), rows[begin].get(begin_key))
            or not _same_price(stroke.get("p2"), rows[end].get(end_key))):
        raise _SourceError("native_stroke_bar_price_mismatch")
    result.update(begin_bar_idx=begin, end_bar_idx=end)
    return result


def _bound_native(
    native: Mapping[str, Any], *, strokes_by_idx: Mapping[int, Mapping[str, Any]],
    offset: int, rows: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        members = [int(value) for value in native.get("constituent_stroke_indices") or []]
    except (TypeError, ValueError):
        raise _SourceError("native_stroke_members_invalid") from None
    if (not members or members != list(range(members[0], members[-1] + 1))
            or len(members) != len(set(members))
            or any(idx not in strokes_by_idx for idx in members)):
        raise _SourceError("native_stroke_members_not_contiguous_exact_once")
    chain = [_rebase_stroke(strokes_by_idx[idx], offset=offset, rows=rows) for idx in members]
    if any(pen.get("is_sure") is not True or pen.get("is_virtual") is True
           for pen in chain[:-1]):
        raise _SourceError("native_parent_internal_pen_unconfirmed_or_virtual")
    for left, right in zip(chain, chain[1:]):
        if (int(left["end_bar_idx"]) != int(right["begin_bar_idx"])
                or _parse_time(left.get("t2")) != _parse_time(right.get("t1"))
                or not _same_price(left.get("p2"), right.get("p1"))
                or _direction(left) == _direction(right)):
            raise _SourceError("native_stroke_chain_not_contiguous")
    parent = dict(native)
    try:
        parent.update(begin_bar_idx=int(native["begin_bar_idx"]) + offset,
                      end_bar_idx=int(native["end_bar_idx"]) + offset)
    except (KeyError, TypeError, ValueError):
        raise _SourceError("native_parent_bar_index_invalid") from None
    aggregate = {
        "direction": _direction(native), "t1": chain[0].get("t1"),
        "t2": chain[-1].get("t2"), "p1": chain[0].get("p1"), "p2": chain[-1].get("p2"),
    }
    if (not _same_geometry(aggregate, native)
            or parent["begin_bar_idx"] != chain[0]["begin_bar_idx"]
            or parent["end_bar_idx"] != chain[-1]["end_bar_idx"]):
        raise _SourceError("native_parent_stroke_geometry_mismatch")
    return parent, chain


def _bind_watch_atom(native: Mapping[str, Any], atoms: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    matches = [dict(atom) for atom in atoms.values()
               if len(_roots(atom)) == 1 and _same_geometry(atom, native)]
    if len(matches) != 1:
        raise _SourceError("native_watch_atom_binding_not_unique")
    return matches[0]


def _fractal_evidence(
    *, native: Mapping[str, Any], terminal_source: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]], offset: int, base_level: str, cutoff: str,
) -> dict[str, Any]:
    direction = _direction(native)
    kind = "bottom" if direction == "down" else "top"
    extreme_key = "low" if direction == "down" else "high"
    endpoint = int(native["end_bar_idx"])
    candidates: list[dict[str, Any]] = []
    future = False
    for raw in terminal_source.get("fractals") or []:
        if (str(raw.get("type") or raw.get("kind") or "").strip().lower() != kind
                or raw.get("confirmed") is not True):
            continue
        middle = raw.get("middle") or {}
        right = raw.get("right") or {}
        try:
            middle_begin = int(middle["raw_begin_bar_idx"]) + offset
            middle_end = int(middle["raw_end_bar_idx"]) + offset
            formed = int(raw["formed_at_bar_idx"]) + offset
            right_end = int(right["raw_end_bar_idx"]) + offset
        except (KeyError, TypeError, ValueError):
            continue
        if (not middle_begin <= endpoint <= middle_end
                or not _same_price(middle.get(extreme_key), native.get("p2"))
                or formed != right_end):
            continue
        if not 0 <= formed < len(rows):
            future = True
            continue
        evidence = kline_close_time(rows[formed], base_level=_normalized_level(base_level))
        if evidence > _parse_time(cutoff):
            future = True
            continue
        candidates.append({
            "confirmed": True,
            "fractal_idx": raw.get("idx"),
            "type": kind,
            "formed_at_bar_idx": formed,
            "right_raw_end_bar_idx": right_end,
            "middle_raw_begin_bar_idx": middle_begin,
            "middle_raw_end_bar_idx": middle_end,
            "evidence_time": _time_text(evidence),
            "time_basis": "rust_right_raw_end_open_row_plus_base_period",
            "pivot_bar_idx": endpoint,
            "pivot_time": str(rows[endpoint].get("time") or rows[endpoint].get("time_key")),
            "pivot_price": float(native["p2"]),
        })
    if len(candidates) == 1:
        return candidates[0]
    return {
        "confirmed": False,
        "reason": ("native_endpoint_fractal_not_unique" if len(candidates) > 1
                   else "native_endpoint_fractal_future" if future
                   else "native_endpoint_fractal_missing"),
        "pivot_bar_idx": endpoint,
        "pivot_time": str(rows[endpoint].get("time") or rows[endpoint].get("time_key")),
        "pivot_price": float(native["p2"]),
    }


def _center_roots(center: Mapping[str, Any], atoms: Mapping[int, Mapping[str, Any]]) -> list[int]:
    try:
        indices = [int(value) for value in center.get("core_segment_indices") or []]
    except (TypeError, ValueError):
        return []
    roots = [root for idx in indices if idx in atoms for root in _roots(atoms[idx])]
    return roots if len(indices) >= 3 and len(roots) == len(indices) else []


def _outer_evidence(
    *, unit: Mapping[str, Any], atoms: Mapping[int, Mapping[str, Any]],
    atom: Mapping[str, Any], native: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    reasons: list[str] = [
        str(value) for value in unit.get("_internal_owner_health_reasons") or []
    ]
    direction = _direction(native)
    try:
        unit_indices = [int(value) for value in unit.get("segment_indices") or []]
        atom_idx = int(atom["idx"])
    except (KeyError, TypeError, ValueError):
        return {"qualified": False, "reasons": ["outer_owner_binding_invalid"]}
    source = [atoms[idx] for idx in unit_indices]
    observed_centers = [
        dict(value) for value in unit.get("forming_center_observations") or []
        if isinstance(value, Mapping)
    ]
    if _direction(unit) != direction or atom_idx not in unit_indices:
        reasons.append("native_C_not_owned_by_current_forming_unit")
    try:
        centers = role_centers(unit)
    except (KeyError, TypeError, ValueError):
        reasons.append("outer_complete_role_evidence_missing")
        # Unselected forming observations explain an already blocked raw
        # pending owner; they cannot veto the authority's selected role proof.
        if len(observed_centers) >= 2:
            reasons.extend(center_range_violations(observed_centers, atoms))
        if len(observed_centers) < 2:
            reasons.append("outer_two_separated_centers_missing")
        elif _center_relation(observed_centers[-2], observed_centers[-1]) != direction:
            reasons.append("outer_centers_not_same_direction_separated")
        return {
            "qualified": False,
            "reasons": sorted(set(reasons)),
            "centers": observed_centers,
        }
    reasons.extend(center_range_violations(centers, atoms))
    if len(centers) < 2:
        reasons.append("outer_two_separated_centers_missing")
        return {"qualified": False, "reasons": reasons, "centers": centers}
    previous, current = centers[-2:]
    if _center_relation(previous, current) != direction:
        reasons.append("outer_centers_not_same_direction_separated")
    try:
        center_indices = [int(value) for value in current.get("segment_indices") or []]
        previous_indices = [int(value) for value in previous.get("segment_indices") or []]
        core_indices = [int(value) for value in current.get("core_segment_indices") or []]
        prior_core = [int(value) for value in previous.get("core_segment_indices") or []]
    except (TypeError, ValueError):
        reasons.append("outer_center_indices_invalid")
        return {"qualified": False, "reasons": sorted(set(reasons)), "centers": centers}
    claimed = [*center_indices, *previous_indices, *core_indices, *prior_core]
    if (not center_indices or not previous_indices or len(core_indices) < 3 or len(prior_core) < 3
            or any(idx not in unit_indices or idx not in atoms for idx in claimed)
            or any(atoms[idx].get("is_sure") is not True
                   for idx in set([*center_indices, *previous_indices]))):
        reasons.append("outer_center_source_not_confirmed")
    try:
        core_start = int(current["core_start_seg_idx"])
        center_end = int(current["end_seg_idx"])
        entry_rows, exit_rows = complete_outer_intervals(
            previous, current, atoms, direction=direction,
        )
        entry_span = interval_span(entry_rows, direction=direction)
        exit_span = interval_span(exit_rows, direction=direction)
    except (KeyError, TypeError, ValueError) as exc:
        reasons.append("outer_complete_A_or_C_missing")
        return {
            "qualified": False,
            "reasons": sorted(set(reasons)),
            "centers": centers,
            "interval_error": str(exc),
        }
    entry = entry_rows[-1]
    leave = exit_rows[-1]
    center_first = atoms.get(core_start)
    center_end_row = atoms.get(center_end)
    if (any(row.get("is_sure") is not True for row in entry_rows)
            or any(row.get("is_sure") is not True for row in exit_rows[:-1])
            or center_first is None or center_end_row is None
            or not _contiguous_legs(entry, center_first)
            or not _contiguous_legs(center_end_row, exit_rows[0])):
        reasons.append("outer_complete_A_C_source_not_confirmed")
    if (_direction(entry) != direction or _direction(leave) != direction):
        reasons.append("outer_complete_A_C_direction_mismatch")
    if current.get("leave_seg_idx") is not None:
        try:
            if int(current["leave_seg_idx"]) != int(exit_rows[0]["idx"]):
                reasons.append("outer_center_leave_binding_mismatch")
        except (TypeError, ValueError):
            reasons.append("outer_center_leave_binding_mismatch")
    if int(leave.get("idx", -1)) != atom_idx or not _same_geometry(leave, native):
        reasons.append("outer_C_native_binding_mismatch")
    c_extreme = float(exit_span["low"] if direction == "down" else exit_span["high"])
    terminal_extreme = _low(leave) if direction == "down" else _high(leave)
    if not _same_price(c_extreme, terminal_extreme):
        reasons.append("outer_C_terminal_not_complete_interval_extreme")
    if center_indices and all(idx in atoms for idx in center_indices):
        envelope_low = min(_low(atoms[idx]) for idx in center_indices)
        envelope_high = max(_high(atoms[idx]) for idx in center_indices)
        a_extreme = float(entry_span["low"] if direction == "down" else entry_span["high"])
        if not (c_extreme < min(a_extreme, envelope_low) if direction == "down"
                else c_extreme > max(a_extreme, envelope_high)):
            reasons.append("outer_C_price_not_beyond_A_and_center_envelope")
    directional_ends = [float(value["p2"]) for value in source
                        if _direction(value) == direction]
    current_extreme = bool(directional_ends) and (
        float(leave["p2"]) <= min(directional_ends) if direction == "down"
        else float(leave["p2"]) >= max(directional_ends)
    )
    if not current_extreme:
        reasons.append("outer_C_not_current_directional_extreme")
    pivot_idx = int(native["end_bar_idx"])
    later = rows[pivot_idx + 1:]
    broken = next((idx + pivot_idx + 1 for idx, row in enumerate(later)
                   if ((direction == "down" and float(row["low"]) < float(native["p2"]))
                       or (direction == "up" and float(row["high"]) > float(native["p2"])))), None)
    if broken is not None:
        reasons.append("outer_C_extreme_broken")
    comparison_rows = [*entry_rows, *exit_rows]
    metrics = build_segment_macd_metrics_by_idx(
        segments=comparison_rows, klines=rows, macd_rows=macd_rows,
    )
    try:
        revisions = {
            str(value.get("macd_revision") or "") for value in metrics.values()
        }
        if len(revisions) != 1 or not next(iter(revisions), ""):
            raise ValueError("outer_complete_A_C_macd_binding_invalid")
        revision = next(iter(revisions))
        entry_metric = interval_macd_metrics(
            entry_rows, metrics, direction=direction, revision=revision,
        )
        exit_metric = interval_macd_metrics(
            exit_rows, metrics, direction=direction, revision=revision,
        )
        strength = completed_leg_directional_macd_area_proxy(
            entry_metric, exit_metric, direction=direction,
        )
    except (KeyError, TypeError, ValueError):
        strength = {"available": False}
    if strength.get("available") is not True:
        reasons.append("outer_complete_A_C_macd_unavailable")
    elif strength.get("macd_area_shrink") is not True:
        reasons.append("outer_complete_A_C_area_not_divergent")
    core_roots = _center_roots(current, atoms)
    if (not core_roots or len(core_roots) != len(set(core_roots))
            or core_roots != list(range(core_roots[0], core_roots[-1] + 1))):
        reasons.append("outer_center_core_roots_invalid")
    return {
        "qualified": not reasons,
        "reasons": sorted(set(reasons)),
        "direction": direction,
        "entry_leg": dict(entry),
        "exit_leg": dict(leave),
        "entry_interval": entry_span,
        "exit_interval": exit_span,
        "previous_center": previous,
        "current_center": current,
        "center_root_indices": core_roots,
        "macd": strength,
        "area_a": strength.get("previous_leg_macd_area"),
        "area_c": strength.get("current_leg_macd_area"),
        "current_extreme": current_extreme,
        "broken_at_bar_idx": broken,
        "owner_unit": {
            key: unit.get(key) for key in (
                "final_unit_id", "segment_indices", "direction", "completion_state",
                "unit_type", "forming_kind", "current_leave_segment_idx",
            )
        },
    }


def _internal_areas(proof: Mapping[str, Any]) -> tuple[Any, Any]:
    strength = proof.get("macd") or {}
    return strength.get("previous_leg_macd_area"), strength.get("current_leg_macd_area")


def _evaluation(
    *, native: Mapping[str, Any], atom: Mapping[str, Any], chain: Sequence[Mapping[str, Any]],
    proof: Mapping[str, Any], fractal: Mapping[str, Any], outer: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]], symbol: str, base_level: str, cutoff: str,
) -> dict[str, Any]:
    direction = _direction(native)
    side = "buy" if direction == "down" else "sell"
    bsp_code = "1B" if side == "buy" else "1S"
    roots = _roots(atom)
    age = len(rows) - 1 - int(native["end_bar_idx"])
    reasons: list[str] = []
    if native.get("is_sure") is not False:
        reasons.append("native_segment_already_ended")
    if age > MAX_AGE_BARS:
        reasons.append("candidate_age_exceeded_48_closed_bars")
    if outer.get("qualified") is not True:
        reasons.extend(str(value) for value in outer.get("reasons") or ["outer_divergence_missing"])
    if proof.get("terminal_qualified") is not True:
        reasons.extend(str(value) for value in proof.get("reasons") or ["internal_divergence_missing"])
    if fractal.get("confirmed") is not True:
        reasons.append(str(fractal.get("reason") or "native_endpoint_fractal_missing"))
    ready = not reasons
    area_a, area_c = _internal_areas(proof)
    center_roots = [int(value) for value in outer.get("center_root_indices") or []]
    identity = {
        "symbol": str(symbol).upper(), "base_level": str(base_level).upper(),
        "side": side, "center_roots": center_roots,
        "terminal_roots": roots, "terminal_t1": str(native.get("t1")),
        "terminal_p1": float(native["p1"]),
    }
    item = {
        "observation_id": "l0i_" + _digest(identity)[:32],
        "symbol": str(symbol).upper(), "base_level": str(base_level).upper(),
        "bsp_code": bsp_code, "side": side,
        "native_segment_idx": native.get("idx"),
        "status": ("POSITIONING_READY" if ready else "NATIVE_SEGMENT_ENDED" if native.get("is_sure") is True
                   else "STRUCTURE_REJECTED" if proof.get("status") == "STRUCTURE_REJECTED" else "WATCH"),
        "reason": "" if ready else reasons[0],
        "rejection_reasons": sorted(set(reasons)),
        "pivot_time": str(fractal.get("pivot_time")),
        "pivot_price": float(fractal.get("pivot_price", native["p2"])),
        "center": {key: (outer.get("current_center") or {}).get(key) for key in ("zd", "zg")},
        "center_root_indices": center_roots,
        "terminal_l0_root_indices": roots,
        "terminal_identity": l0_terminal_identity(native),
        "terminal_geometry": {key: native.get(key) for key in ("direction", "t1", "t2", "p1", "p2")},
        "native_root_binding": {
            "native_segment_idx": native.get("idx"),
            "watch_root_indices": roots,
            "watch_atom_idx": atom.get("idx"),
            "method": "unique_exact_geometry_and_single_source_root_at_same_closed_prefix",
        },
        "native_segment_end": {
            "confirmed": native.get("is_sure") is True,
            "t1": native.get("t1"), "t2": native.get("t2"),
            "p1": native.get("p1"), "p2": native.get("p2"),
            "direction": direction, "native_segment_idx": native.get("idx"),
            "root_l0_indices": roots,
        },
        "evidence_complete_time": fractal.get("evidence_time") if ready else None,
        "trigger_price": float(rows[-1]["close"]) if ready else None,
        "internal_evidence": dict(proof),
        "internal_kind": proof.get("prediction_kind") or proof.get("internal_structure_kind"),
        "pen_count": len(chain),
        # Compatibility names retained for existing displays. They now map to
        # the last closed inter-center connector and current terminal leave.
        "area_a": area_a, "area_c": area_c,
        "baseline_intercenter_area": area_a, "current_terminal_area": area_c,
        "internal_area_semantics": "intercenter_baseline_vs_current_terminal_leave",
        "outer_qualified": outer.get("qualified") is True,
        "fractal_confirmed": fractal.get("confirmed") is True,
        "outer_evidence": dict(outer), "fractal": dict(fractal),
        "event_age_bars": age, "max_age_bars": MAX_AGE_BARS,
        "cutoff": cutoff,
        "source_mapping": {
            "index_basis": "full_closed_prefix_after_verified_uniform_offset",
            "constituent_stroke_indices": [int(row["idx"]) for row in chain],
            "pens": [dict(row) for row in chain],
        },
        "formal_bsp": False, "execution_allowed": False,
        "revocable": True,
    }
    return item


def build_internal_l0_observations(
    *, bundle: Mapping[str, Any], terminal_source: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]], macd_rows: Sequence[Mapping[str, Any]],
    symbol: str, base_level: str,
) -> dict[str, Any]:
    """Build current-prefix 1B/1S positioning evidence from native L0 pens."""
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "rules_revision": RULES_REVISION,
        "status": "unavailable",
        "reason": "native_terminal_source_missing",
        "evaluations": [],
        "observations": [],
        "native_analyses": [],
        "formal_bsp": False,
        "execution_allowed": False,
        "max_age_bars": MAX_AGE_BARS,
    }
    if not isinstance(bundle, Mapping) or not isinstance(terminal_source, Mapping):
        return result
    try:
        rows, _, offset, cutoff = _validate_prefix(
            terminal_source=terminal_source, klines=klines, macd_rows=macd_rows,
            base_level=base_level,
        )
        report = _l0_report(bundle)
        unit, atoms = _healthy_owner(report)
        raw_strokes = terminal_source.get("strokes") or []
        strokes_by_idx: dict[int, Mapping[str, Any]] = {}
        for raw in raw_strokes:
            try:
                idx = int(raw["idx"])
            except (KeyError, TypeError, ValueError):
                raise _SourceError("native_stroke_idx_invalid") from None
            if idx in strokes_by_idx:
                raise _SourceError("native_stroke_idx_not_unique")
            strokes_by_idx[idx] = raw
        natives = [dict(row) for row in terminal_source.get("segments") or []
                   if isinstance(row, Mapping)]
        if len(natives) != len(terminal_source.get("segments") or []):
            raise _SourceError("native_terminal_segment_invalid")
        if not natives:
            result.update(status="ok", reason="")
            return result

        for native in natives[-2:]:
            parent, chain = _bound_native(
                native, strokes_by_idx=strokes_by_idx, offset=offset, rows=rows,
            )
            atom = _bind_watch_atom(parent, atoms)
            proof = analyze_internal_prediction(
                strokes=chain, rows=rows, parent=parent, symbol=symbol,
                macd_rows=macd_rows,
            )
            proof["as_of_market_time"] = cutoff
            proof["raw_bar_time_basis"] = "open"
            fractal = _fractal_evidence(
                native=parent, terminal_source=terminal_source, rows=rows,
                offset=offset, base_level=base_level, cutoff=cutoff,
            )
            outer = _outer_evidence(
                unit=unit, atoms=atoms, atom=atom, native=parent,
                rows=rows, macd_rows=macd_rows,
            )
            evaluation = _evaluation(
                native=parent, atom=atom, chain=chain, proof=proof,
                fractal=fractal, outer=outer, rows=rows, symbol=symbol,
                base_level=base_level, cutoff=cutoff,
            )
            result["evaluations"].append(evaluation)
            result["native_analyses"].append({
                "native_segment_idx": parent.get("idx"),
                "terminal_l0_root_indices": _roots(atom),
                "proof": proof,
                "fractal": fractal,
                "pen_count": len(chain),
                "event_age_bars": len(rows) - 1 - int(parent["end_bar_idx"]),
                "native_segment_end": {
                    "confirmed": parent.get("is_sure") is True,
                    "t1": parent.get("t1"), "t2": parent.get("t2"),
                    "p1": parent.get("p1"), "p2": parent.get("p2"),
                    "direction": _direction(parent),
                    "native_segment_idx": parent.get("idx"),
                    "root_l0_indices": _roots(atom),
                },
                "source_mapping": evaluation["source_mapping"],
            })
            if evaluation["status"] == "POSITIONING_READY":
                result["observations"].append(evaluation)
        result.update(
            status="ok", reason="", as_of_close_time=cutoff,
            native_source_revision="sha256:" + _digest(terminal_source),
            authoritative_owner_final_unit_id=unit.get("final_unit_id"),
            index_rebase_offset=offset,
        )
        return result
    except (_SourceError, KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
        result.update(
            status="unavailable", reason=str(exc), observations=[],
            evaluations=[], native_analyses=[],
        )
        return result


__all__ = [
    "MAX_AGE_BARS",
    "RULES_REVISION",
    "SCHEMA_VERSION",
    "build_internal_l0_observations",
]
