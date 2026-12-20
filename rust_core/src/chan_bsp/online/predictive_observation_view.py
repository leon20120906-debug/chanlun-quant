"""Independent, causal L1 shadow evidence; never publish/modify formal structure.

Only the authoritative suffix is inspected. A forming L1 leg is an observation
object, not a projected or confirmed atom. The original joint-role parser and
hard gates select roles before any MACD is read. No search over MACD ratios.
"""

from __future__ import annotations
from datetime import timedelta
import math
from .predictive_window_evidence import (
    _canonical_digest,
    _current_fractal,
    _extreme_path_blockers,
    _macd_contract,
    _normalized_level,
    _time,
    _bar_close_text,
    OBSERVATION_SCHEMA,
)
from .l0_internal import (
    _healthy_owner,
    _l0_report,
    _bind_watch_atom,
    _bound_native,
    _direction,
    _same_geometry,
    _same_price,
    _low,
    _high,
    _roots,
)
from ..outer_intervals import role_centers, center_range_violations, interval_span, complete_outer_intervals
from ..first_class import _center_relation, _contiguous_legs
from ..macd import evaluate_center_zero_axis_pullback
from chan_recursive_engine.pipeline.provisional_extreme_observation import _legal_roles
from chan_recursive_engine.pipeline.l0_whole_priority import rule_configuration, same_level_geometry_rows
from .predictive_gate_diagnostics import annotate_view

RULES_REVISION = "l1-visible-shadow-evidence-v4-first-return"

_FIRST_VISIBLE_MOMENTUM_SCHEMA = "l1-first-visible-momentum-v1"


def _report(bundle, level):
    hits = [r["payload"] for r in bundle["analysis_report"]["levels"] if r["level"] == level]
    if len(hits) != 1:
        raise ValueError("authoritative_level_report_missing:" + level)
    return hits[0]


def _scope(report, level):
    units = report.get("final_units") or []
    if not units:
        raise ValueError("pending_owner_missing:" + level)
    owner = units[-1]
    if (
        owner.get("unit_type") != "boundary_pending"
        or owner.get("completion_state") != "forming"
        or owner.get("is_sure") is not False
        or owner.get("boundary_pending_side") not in ("suffix", "both")
        or owner.get("forming_kind") in ("blocked_suffix", "residual")
        or owner.get("hard_structure_violations")
        or owner.get("forming_role_frontier_witness")
        or owner.get("forming_unabsorbable_ddgg_witness")
        or owner.get("reverse_origin_witness")
    ):
        raise ValueError("pending_owner_not_healthy:" + level)
    rows = same_level_geometry_rows(report["segments"], base_level=level)
    by = {int(r["idx"]): r for r in rows}
    ids = list(map(int, owner["segment_indices"]))
    if (
        len(by) != len(rows)
        or not ids
        or ids != list(range(ids[0], ids[-1] + 1))
        or any(i not in by for i in ids)
        or ids[-1] != max(by)
    ):
        raise ValueError("pending_scope_not_exact:" + level)
    source = [by[i] for i in ids]
    if any(r.get("is_sure") not in (True, False) or type(r.get("is_sure")) is not bool for r in source):
        raise ValueError("source_confirmation_unknown:" + level)
    if any(not _contiguous_legs(a, b) or _direction(a) == _direction(b) for a, b in zip(source, source[1:])):
        raise ValueError("pending_source_disconnected:" + level)
    if any(r["is_sure"] is False for r in source[:-1]):
        raise ValueError("pending_source_confirmation_gap:" + level)
    if _direction(source[0]) != _direction(owner):
        raise ValueError("owner_direction_mismatch:" + level)
    return owner, source, by


def _parse(rows):
    proof, failures = _legal_roles(rows, open_roles=True)
    if failures or proof.get("valid") is not True:
        return [], list(failures or ["role_proof_invalid"]), proof
    ids = [int(r["idx"]) for r in rows]
    centers = role_centers({"segment_indices": ids, "forming_complete_role_diagnostic": proof})
    by = {int(r["idx"]): r for r in rows}
    blockers = center_range_violations(centers, by)
    for c in centers:
        members = c["segment_indices"]
        if len(members) >= 9:
            blockers.append("center_segment_count_gte_9")
        if any(by[i].get("is_sure") is not True for i in members):
            blockers.append("center_member_not_confirmed")
    return centers, sorted(set(blockers)), proof


def _center_fact(c, by, status):
    ids = list(c.get("segment_indices") or [])
    return {
        "status": status,
        "member_ids": ids,
        "core_ids": list(c.get("core_segment_indices") or []),
        "extension_ids": list(c.get("extension_segment_indices") or []),
        "zd": c.get("zd"),
        "zg": c.get("zg"),
        "dd": c.get("dd", c.get("range_low")),
        "gg": c.get("gg", c.get("range_high")),
        "member_confirmed": [by.get(i, {}).get("is_sure") for i in ids],
        "member_roots": [list(_roots(by.get(i, {}))) for i in ids],
        "formal_eligible": False,
    }


def _identity(row):
    # Use actual geometry, not changing source indices/revision/cutoff.
    return [str(row["t1"]), str(row["t2"]), float(row["p1"]), float(row["p2"])]


def _center_key(c, by):
    return {
        "core": [_identity(by[i]) for i in c["core_segment_indices"]],
        "zd": float(c["zd"]),
        "zg": float(c["zg"]),
    }


def _physical_range(rows, macd, start):
    j = macd.position(start)
    raw = rows[j:]
    if not raw:
        raise ValueError("price_interval_empty")
    lo = min(float(r["low"]) for r in raw)
    hi = max(float(r["high"]) for r in raw)
    if not math.isfinite(lo) or not math.isfinite(hi) or lo > hi:
        raise ValueError("price_interval_invalid")
    return lo, hi


def _leg_metrics(macd, span):
    i, j = macd.position(span["t1"]), macd.position(span["t2"])
    if i >= j:
        raise ValueError("macd_interval_invalid")
    rows = macd.rows[i + 1 : j + 1]
    return {
        f"{k}_{n}": f(float(x[k]) for x in rows)
        for k in ("dif", "dea")
        for n, f in [("low", min), ("high", max)]
    }


def _area_interval_fact(macd, start, end):
    left, right = macd.position(start), macd.position(end)
    if right <= left:
        raise ValueError("macd_interval_invalid")
    return {
        "start_exclusive": str(start),
        "end_inclusive": str(end),
        "start_position": left,
        "end_position": right,
        "owned_bar_count": right - left,
        "first_owned_bar_time": str(macd.rows[left + 1]["time"]),
        "last_owned_bar_time": str(macd.rows[right]["time"]),
        "interval_semantics": "(legal_start, observed_end]",
    }


def _first_visible_momentum_evidence(
    macd,
    *,
    opportunity_id,
    code,
    side,
    c_start,
    latest,
    source_revision,
    macd_revision,
    periods,
    area_unit,
    period_seconds,
):
    """Bind the minimum closed MACD tail needed to classify the first visible bar.

    The observer may first learn that a structural opportunity exists after
    momentum has already started contracting.  This receipt preserves only
    the contiguous, same-wave tail needed to classify the current close.  It
    never creates a prior opportunity, prepared anchor, or historical event.
    """
    if code not in ("1B", "1S"):
        return None
    left, right = macd.position(c_start), macd.position(latest)
    if right <= left:
        return None
    sign = -1.0 if side == "buy" else 1.0
    if right - left < 2:
        return None

    def adjacent(left_position, right_position):
        try:
            return _time(macd.rows[right_position]["time"]) - _time(
                macd.rows[left_position]["time"]
            ) == timedelta(seconds=period_seconds)
        except (IndexError, KeyError, TypeError, ValueError):
            return False

    def directional(position):
        value = sign * float(macd.rows[position]["macd"])
        if not math.isfinite(value):
            raise ValueError("first_visible_momentum_nonfinite")
        return value

    # Read backwards only through the current same-wave phase.  The full C
    # remains bound by its legal positions/revision, without materializing
    # every historical MACD row on every close.
    if not adjacent(right - 1, right):
        return None
    current, previous = directional(right), directional(right - 1)
    if current <= 0 or previous <= 0:
        return None
    delta = current - previous
    if delta < 0:
        phase_start = right - 1
        while (
            phase_start - 1 > left
            and adjacent(phase_start - 1, phase_start)
            and directional(phase_start) < directional(phase_start - 1)
        ):
            phase_start -= 1
    elif (
        right - 2 > left
        and adjacent(right - 2, right - 1)
    ):
        phase_start = right - 2
    else:
        phase_start = right - 1
    tail = [
        {
            "time": str(macd.rows[position]["time"]),
            "directional_histogram": directional(position),
        }
        for position in range(phase_start, right + 1)
    ]
    if (
        len(tail) < 2
        or _time(tail[-1]["time"]) != _time(latest)
    ):
        raise ValueError("first_visible_momentum_tail_binding_invalid")
    return {
        "schema_version": _FIRST_VISIBLE_MOMENTUM_SCHEMA,
        "opportunity_id": opportunity_id,
        "bsp_code": code,
        "side": side,
        "source_revision": source_revision,
        "macd_revision": macd_revision,
        "macd_periods": periods,
        "area_unit": area_unit,
        "period_seconds": period_seconds,
        "c_start_exclusive": str(c_start),
        "current_open_time": str(latest),
        "phase_rows": tail,
        "complete_c_row_count": right - left,
        "c_start_position": left,
        "current_position": right,
        "phase_start_position": phase_start,
        "phase_digest": _canonical_digest("first-visible-momentum-phase", tail),
        "historical_event_allowed": False,
        "prepared_anchor_allowed": False,
    }


_FORMING_ONLY_ROLE_REASONS = {
    "insufficient_confirmed_structure",
    "no_legal_role_interpretation",
    "center_member_not_confirmed",
    "center_segment_count_gte_9",
}


def _legal_forming_suffix(upper, owner, atoms, audit):
    """Select the complete causal lower suffix owned by the fixed L1 C start.

    This proves source legality, not lower-walk completion.  A trailing
    tentative suffix is allowed because prediction observes a forming move.
    Confirmed atoms after a tentative atom, source gaps, hard owner failures,
    and a convenient later start remain forbidden.
    """
    ids = list(map(int, owner["segment_indices"]))
    source = [atoms[i] for i in ids]
    failed = []
    if ids != list(range(ids[0], ids[-1] + 1)):
        failed.append("lower_owner_indices_not_contiguous")
    if ids[-1] != max(atoms):
        failed.append("lower_owner_ends_before_latest_source")
    if any(
        not _contiguous_legs(left, right) or _direction(left) == _direction(right)
        for left, right in zip(source, source[1:])
    ):
        failed.append("lower_owner_geometry_not_contiguous_alternating")
    states = [row.get("is_sure") for row in source]
    if any(type(value) is not bool for value in states):
        failed.append("lower_source_confirmation_unknown")
    first_tentative = next((i for i, value in enumerate(states) if value is False), len(states))
    if any(value is True for value in states[first_tentative:]):
        failed.append("lower_confirmation_state_reversed")
    anchor = upper[-1]
    starts = [
        pos
        for pos, row in enumerate(source)
        if (
            _time(row["t1"]) == _time(anchor["t2"])
            and _same_price(row["p1"], anchor["p2"])
            and _direction(row) == _direction(owner)
        )
    ]
    if len(starts) != 1:
        failed.append("lower_c_start_binding_not_unique")
        selected = []
    else:
        selected = source[starts[0] :]
    if selected and (
        selected[-1] is not source[-1]
        or not _contiguous_legs(anchor, selected[0])
        or _direction(selected[0]) != _direction(owner)
    ):
        failed.append("lower_c_scope_not_complete_from_legal_start")
    roots = [root for row in selected for root in _roots(row)]
    upper_roots = _roots(anchor)
    if (
        selected
        and (
            not roots
            or roots != list(range(roots[0], roots[-1] + 1))
            or any(len(_roots(row)) != 1 for row in selected)
            or not upper_roots
            or upper_roots != list(range(upper_roots[0], upper_roots[-1] + 1))
            or roots[0] != upper_roots[-1] + 1
        )
    ):
        failed.append("lower_roots_not_exact")
    if failed:
        audit.update(
            evidence_class=(
                "source_binding_unproven"
                if set(failed) <= {"lower_c_start_binding_not_unique", "lower_source_confirmation_unknown"}
                else "hard_rule_blocked"
            ),
            hard_blockers=sorted(set(failed)),
            owner_indices=ids,
            c_start_binding_count=len(starts),
        )
        return [], sorted(set(failed))

    centers, role_reasons, proof = _parse(selected)
    protected = list(proof.get("protected_structure_violations") or [])
    selected_protection = (
        (proof.get("candidate_selection") or {}).get("selected_protection_facts")
        or {}
    )
    protected.extend(selected_protection.get("hard_structure_violations") or [])
    protected = sorted(set(map(str, protected)))
    hard_protected = [
        reason for reason in protected if reason != "center_segment_count_gte_9"
    ]
    hard_role_reasons = [
        reason for reason in role_reasons if reason not in _FORMING_ONLY_ROLE_REASONS
    ]
    hard_role_reasons.extend("protected:" + reason for reason in hard_protected)
    if proof and proof.get("valid") is not True:
        hard_role_reasons.append("lower_whole_role_proof_invalid")
    hard_role_reasons = sorted(set(hard_role_reasons))
    selected_ids = [int(row["idx"]) for row in selected]
    selected_states = [row["is_sure"] for row in selected]
    selection = proof.get("candidate_selection") or {}
    protection = selection.get("selected_protection_facts") or {}
    nine_observed = (
        int(protection.get("max_member_extension_count") or 0) >= 9
        or "center_segment_count_gte_9" in role_reasons
    )
    audit.update(
        evidence_class="hard_rule_blocked" if hard_role_reasons else "legal_forming_not_complete",
        all_source_atoms_confirmed=all(selected_states),
        independent_source_recovered=not hard_role_reasons and (
            bool(role_reasons) or len(selected) < 3 or False in selected_states[:-1]
        ),
        hard_blockers=hard_role_reasons,
        completion_only_blockers=[
            reason for reason in role_reasons if reason in _FORMING_ONLY_ROLE_REASONS
        ],
        owner_indices=ids,
        selected_c_source_indices=selected_ids,
        selected_c_root_indices=roots,
        upper_last_root_indices=upper_roots,
        confirmed_source_indices=[
            idx for idx, state in zip(selected_ids, selected_states) if state is True
        ],
        tentative_source_indices=[
            idx for idx, state in zip(selected_ids, selected_states) if state is False
        ],
        c_start_binding={
            "upper_idx": int(anchor["idx"]),
            "time": str(anchor["t2"]),
            "price": float(anchor["p2"]),
            "lower_idx": selected_ids[0],
        },
        whole_role_diagnostic={
            "valid": proof.get("valid") is True,
            "formal_eligible": proof.get("formal_eligible") is True,
            "official_completion_state": owner.get("completion_state"),
            "official_completion_certificate_present": any(
                owner.get(key)
                for key in (
                    "completion_certificate",
                    "completion_evidence",
                    "completion_witness",
                )
            ),
            "official_recursive_projection_blocked": owner.get(
                "recursive_projection_blocked"
            )
            is True,
            "reasons": list(role_reasons),
            "protected_structure_violations": protected,
            "center_member_indices": [
                list(center.get("segment_indices") or []) for center in centers
            ],
            "selected_relative_start": selection.get("selected_relative_start"),
            "max_member_extension_count": protection.get(
                "max_member_extension_count",
                proof.get("protected_max_member_extension_count"),
            ),
            "required_nine_member_upgrade_observed": bool(nine_observed),
            "nine_member_status": (
                "observation_only_not_completion_certificate"
                if nine_observed
                else "not_observed"
            ),
        },
    )
    if hard_role_reasons:
        return [], ["lower:" + reason for reason in hard_role_reasons]
    return selected, []


def _forming_leg(bundle, upper, terminal, bars, macd, cutoff, base_level, audit):
    """Bind the exact causal L0 suffix owned by the legal upper C start.

    This does not certify, project, split, or complete a lower walk.  It keeps
    the formal lower-walk blockers as audit facts while independently proving
    all source roots and prices used by the shadow area's full visible prefix.
    """
    owner, atoms = _healthy_owner(_l0_report(bundle))
    reasons = owner.get("_internal_owner_health_reasons") or []
    if reasons:
        return None, None, [], list(reasons)
    source, failed = _legal_forming_suffix(upper, owner, atoms, audit)
    if failed:
        return None, None, [], failed
    ids = [int(row["idx"]) for row in source]
    audit["last_available_index"] = max(atoms)
    if any(_time(r["t2"]) > _time(bars[-1]["time"]) for r in source):
        return None, None, [], ["future_lower_source"]
    natives = terminal.get("segments") or []
    matched = []
    for n in natives[-2:]:
        try:
            if int(_bind_watch_atom(n, atoms)["idx"]) == ids[-1]:
                matched.append(n)
        except (KeyError, TypeError, ValueError):
            pass
    if len(matched) != 1:
        return None, None, [], ["lower_terminal_not_unique"]
    native = matched[0]
    direction = _direction(owner)
    if _direction(native) != direction:
        return None, None, [], ["lower_terminal_direction_not_owner"]
    strokes = terminal.get("strokes") or []
    by_stroke = {int(x["idx"]): x for x in strokes}
    if len(by_stroke) != len(strokes):
        return None, None, [], ["native_stroke_idx_not_unique"]
    try:
        _, chain = _bound_native(native, strokes_by_idx=by_stroke, rows=bars, offset=0)
    except (KeyError, TypeError, ValueError) as exc:
        return None, None, [], [str(exc)]
    audit["native_stroke_count"] = len(chain)
    audit["native_timing_depth_at_least_three"] = len(chain) >= 3
    roots = [root for r in source for root in _roots(r)]
    if not roots or roots != list(range(roots[0], roots[-1] + 1)):
        return None, None, [], ["lower_roots_not_exact"]
    leg = {
        "idx": int(upper[-1]["idx"]) + 1,
        "t1": source[0]["t1"],
        "t2": native["t2"],
        "p1": float(source[0]["p1"]),
        "p2": float(native["p2"]),
        "direction": direction,
        "is_sure": False,
        "source_root_l0_segment_indices": roots,
        "source_level_local_indices": ids,
        "source_level": "L0",
        "source_role": "observation_only_not_projection",
    }
    leg["low"], leg["high"] = _physical_range(bars, macd, leg["t1"])
    if not _contiguous_legs(upper[-1], leg):
        return None, None, [], ["upper_lower_scope_not_adjacent"]
    # All visible bars after the structural endpoint have been included in
    # low/high. A stale or non-extreme endpoint must not locate a warning.
    extreme = leg["low"] if direction == "down" else leg["high"]
    if not _same_price(extreme, leg["p2"]):
        return None, None, [], ["lower_terminal_not_visible_extreme"]
    blockers = _extreme_path_blockers(native=native, closed_klines=bars, macd_prefix=macd)
    if blockers:
        return None, None, [], blockers
    fractal = _current_fractal(
        native=native,
        terminal_source=terminal,
        closed_klines=bars,
        market_cutoff=cutoff,
        base_level=base_level,
    )
    return leg, native, fractal, []


def _respect_return_owner(report, third):
    """Refuse a real hard witness on the same roots, even for an unfinished return."""
    obs = third.get("observation")
    units = report.get("final_units") or []
    if not obs or not units:
        return third
    owner = units[-1]
    conflicts = {
        key: owner[key]
        for key in (
            "hard_structure_violations", "forming_role_frontier_witness",
            "forming_unabsorbable_ddgg_witness", "reverse_origin_witness",
        )
        if owner.get(key)
    }
    if not conflicts:
        return third
    proof = obs["source_extraction"]
    indices = set(owner.get("segment_indices") or [])
    atoms = [r for r in report.get("segments", []) if r["idx"] in indices]
    roots = {i for row in atoms for i in _roots(row)}
    return_roots = proof["return_root_indices"]
    if return_roots:
        same_scope = not atoms or not roots or not roots.isdisjoint(return_roots)
    else:
        start, end = _time(proof["physical_bar_origin"]), _time(proof["physical_bar_through"])
        same_scope = not atoms or any(_time(r["t2"]) > start and _time(r["t1"]) <= end for r in atoms)
    if not same_scope:
        return third
    return {"evaluation": {
        "stage": "third_class", "status": "BLOCKED", "reasons": ["return_lower_owner_hard_witness"],
        "evidence_category": "hard_rule_violation", "checked_by": "predictive_observation_view._respect_return_owner",
        "owner_indices": sorted(indices), "witnesses": conflicts, "source_extraction": proof,
    }}


def build_observation_view(
    *,
    bundle,
    terminal_source,
    closed_klines,
    macd_prefix,
    market_cutoff,
    closed_bar_seq,
    source_revision,
    symbol,
    base_level,
    contract,
    legacy_observation=None,
    replay_received_at_utc=None,
):
    """Only inputs of this closed frame. Results are never written into bundle."""
    out = {
        "schema_version": RULES_REVISION,
        "status": "BLOCKED",
        "as_of_close_time": market_cutoff,
        "source_revision": source_revision,
        "geometry": [],
        "legal_centers": [],
        "evaluations": [],
        "observations": [],
        "third_observations": [],
        "execution_allowed": False,
        "formal_bsp": False,
    }

    def block(stage, *reasons):
        out["evaluations"].append({"stage": stage, "status": "BLOCKED", "reasons": list(reasons)})

    try:
        out["contract_evidence"] = {
            "passed": contract.get("passed") is True,
            "error_count": int(contract.get("error_count", 0) or 0),
            "errors": [str(value) for value in (contract.get("errors") or [])],
            "structural_validation_passed": bundle.get("manifest", {})
            .get("quality_gate", {})
            .get("structural_validation_passed"),
        }
        if contract.get("passed") is not True or contract.get("error_count", 0) or contract.get("errors"):
            raise ValueError("authoritative_contract_failed")
        if bundle.get("manifest", {}).get("quality_gate", {}).get("structural_validation_passed") is not True:
            raise ValueError("authoritative_quality_gate_blocked")
        cfg = rule_configuration()
        if cfg["ruleset"] != "ver9" or cfg["endpoint_policy"] != "legacy_compatible":
            raise ValueError("unsupported_local_rule_profile")
        rows, periods, rev, unit = _macd_contract(macd_prefix)
        if (
            not closed_klines
            or len(rows) != len(closed_klines)
            or rev != source_revision
            or not periods
            or not terminal_source
            or int(terminal_source.get("schema_version", 0)) != 1
            or str(bundle.get("symbol", "")).upper() != str(symbol).upper()
            or _normalized_level(bundle.get("base_level", "")) != _normalized_level(base_level)
        ):
            raise ValueError("closed_prefix_or_source_binding_invalid")
        last = closed_klines[-1]
        latest = str(last["time"])
        last_close = _bar_close_text(last, base_level)
        if (
            _time(last_close) != _time(market_cutoff)
            or _time(terminal_source["as_of_close_time"]) != _time(market_cutoff)
            or _time(terminal_source["as_of_bar_time"]) != _time(latest)
            or _time(rows[-1]["time"]) != _time(latest)
        ):
            raise ValueError("closed_prefix_clock_mismatch")
        report = _report(bundle, "L1")
        owner, scope, by = _scope(report, "L1")
        out["owner_scope"] = [int(r["idx"]) for r in scope]
        if any(_time(r["t2"]) > _time(latest) for r in scope):
            raise ValueError("future_upper_source")
        for c in owner.get("forming_center_observations") or []:
            out["geometry"].append(_center_fact(c, by, "GEOMETRY_CANDIDATE"))
        # Only confirmed upper atoms may establish the fixed center proof.
        known = [r for r in scope if r["is_sure"] is True]
        if not known or len(known) != len(scope):
            raise ValueError("upper_source_not_confirmed_prefix")
        # Compare against the actual L1 projection; do not mix watch indices.
        formal = {int(r["idx"]): r for r in bundle["levels"]["L1"]["segments"]}
        if any(
            int(r["idx"]) not in formal
            or formal[int(r["idx"])].get("is_sure") is not True
            or not _same_geometry(r, formal[int(r["idx"])])
            or _roots(r) != _roots(formal[int(r["idx"])])
            for r in known
        ):
            raise ValueError("upper_source_projection_binding_mismatch")
        centers, errors, proof = _parse(known)
        if errors:
            block("upper_roles", *errors)
            return annotate_view(out)
        out["legal_centers"] = [_center_fact(c, by, "LEGAL_OBSERVATION_ROLE") for c in centers]
        if centers:
            out["status"] = "OK"
        else:
            block("upper_roles", "no_legal_center")
        # Third-class prediction binds the fixed center, confirmed departure,
        # and the complete visible lower return directly.  It must survive a
        # separate failure to aggregate the same suffix into a same-direction
        # L1 C leg.
        from .third_class_watch_evidence import build_third_watch_from_source

        lower_level = bundle["levels"]["L0"]
        lower_report = _l0_report(bundle)
        third = build_third_watch_from_source(
            centers=centers,
            by=by,
            known=known,
            lower_rows=lower_level.get("watch_segments")
            or lower_level["segments"],
            lower_report=lower_report,
            formal_projections=next(
                (entry.get("formal_next_segments") for entry in bundle["analysis_report"]["levels"]
                 if entry["level"] == "L0"), None,
            ),
            closed_bars=closed_klines,
            terminal_source=terminal_source,
            fractal=None,
            symbol=symbol,
            base_level=base_level,
            market_cutoff=market_cutoff,
            closed_bar_seq=closed_bar_seq,
            source_revision=source_revision,
            last=last,
            histogram=float(rows[-1]["macd"]),
            period_seconds=int(
                (_time(market_cutoff) - _time(latest)).total_seconds()
            ),
        )
        if third.get("observation"):
            third = _respect_return_owner(lower_report, third)
        out["evaluations"].append(third["evaluation"])
        if third.get("observation"):
            out["third_observations"].append(third["observation"])
        if not centers:
            return annotate_view(out)
        out["lower_source"] = {}
        leg, native, fractal, errors = _forming_leg(
            bundle,
            known,
            terminal_source,
            closed_klines,
            macd_prefix,
            market_cutoff,
            base_level,
            out["lower_source"],
        )
        if errors:
            block("forming_L1_leg", *errors)
            return annotate_view(out)
        out["forming_leg"] = leg
        direction = _direction(leg)
        if direction != _direction(owner):
            block("divergence", "forming_leg_not_parent_direction")
            return annotate_view(out)
        augmented = known + [leg]
        cby = {int(r["idx"]): r for r in augmented}
        selected, errors, _ = _parse(augmented)
        if errors:
            block("full_visible_roles", *errors)
            return annotate_view(out)
        # Require the selected core identity to stay unchanged, not switch to
        # a convenient center on seeing favorable MACD.
        if [_center_key(c, cby) for c in selected] != [_center_key(c, by) for c in centers]:
            block("full_visible_roles", "selected_core_identity_changed")
            return annotate_view(out)
        current = selected[-1]
        if len(selected) >= 2:
            if _center_relation(selected[-2], current) != direction:
                block("divergence", "centers_not_separated_in_direction")
                return annotate_view(out)
            a, c = complete_outer_intervals(selected[-2], current, cby, direction=direction)
        else:
            a = [r for r in augmented if int(r["idx"]) < int(current["core_start_seg_idx"])]
            c = [r for r in augmented if int(r["idx"]) > int(current["end_seg_idx"])]
            if [int(r["idx"]) for r in c] != list(current["leave_global_indices"]) or any(
                int(r["idx"]) not in current["connector_global_indices"] for r in a
            ):
                block("divergence", "single_center_role_binding_invalid")
                return annotate_view(out)
        if (
            not a
            or not c
            or len(a) % 2 != 1
            or len(c) % 2 != 1
            or c[-1] is not leg
            or any(r.get("is_sure") is not True for r in a + c[:-1])
            or any(_direction(r) != direction for r in (a[0], a[-1], c[0], c[-1]))
        ):
            block("divergence", "complete_visible_A_C_binding_invalid")
            return annotate_view(out)
        a_span = interval_span(a, direction=direction)
        c_span = interval_span(c, direction=direction)
        lo, hi = _physical_range(closed_klines, macd_prefix, c_span["t1"])
        current_extreme = lo if direction == "down" else hi
        if not _same_price(current_extreme, leg["p2"]):
            block("divergence", "C_visible_extreme_not_terminal")
            return annotate_view(out)
        a_extreme = a_span["low"] if direction == "down" else a_span["high"]
        price_ok = current_extreme < a_extreme if direction == "down" else current_extreme > a_extreme
        if len(selected) >= 2:
            members = [cby[i] for i in current["segment_indices"]]
            envelope = (
                min(_low(r) for r in members) if direction == "down" else max(_high(r) for r in members)
            )
            price_ok = price_ok and (
                current_extreme < envelope if direction == "down" else current_extreme > envelope
            )
            zero = evaluate_center_zero_axis_pullback(
                _leg_metrics(macd_prefix, a_span),
                [_leg_metrics(macd_prefix, r) for r in members],
                direction=direction,
            )
            out["zero_axis"] = zero
            if zero.get("passed") is not True:
                block("divergence", "center_zero_axis_pullback_not_passed")
                return annotate_view(out)
        a_area = macd_prefix.directional_area(a_span["t1"], a_span["t2"], direction)
        struct_area = macd_prefix.directional_area(c_span["t1"], c_span["t2"], direction)
        visible_area = macd_prefix.directional_area(c_span["t1"], latest, direction)
        a_interval = _area_interval_fact(macd_prefix, a_span["t1"], a_span["t2"])
        c_interval = _area_interval_fact(macd_prefix, c_span["t1"], latest)
        out["area_evidence"] = {
            "unit": unit,
            "direction": direction,
            "A": {
                **a_interval,
                "component_indices": [int(row["idx"]) for row in a],
                "directional_area": a_area,
            },
            "C": {
                **c_interval,
                "component_indices": [int(row["idx"]) for row in c],
                "structural_endpoint_time": str(c_span["t2"]),
                "current_native_endpoint_time": str(native["t2"]),
                "current_native_endpoint_price": float(native["p2"]),
                "directional_area": visible_area,
                "structural_directional_area": struct_area,
                "all_available_closed_bars_included": True,
                "local_subinterval_selection_allowed": False,
            },
        }
        if a_area <= 0:
            block("divergence", "A_directional_area_nonpositive")
            return annotate_view(out)
        hist = float(rows[-1]["macd"])
        side = "buy" if direction == "down" else "sell"
        code = (
            ("1B" if side == "buy" else "1S")
            if len(selected) >= 2
            else ("PZBC_B" if side == "buy" else "PZBC_S")
        )
        cmp = _canonical_digest(
            "cmp",
            {
                "level": "L1",
                "A": [_identity(r) for r in a],
                "centers": [_center_key(c, cby) for c in selected],
                "direction": direction,
            },
        )
        origin = _canonical_digest(
            "origin", {"start": c_span["t1"], "price": c_span["p1"], "direction": direction}
        )
        oid = _canonical_digest(
            "l1watch",
            {
                "symbol": symbol.upper(),
                "base_level": base_level,
                "code": code,
                "comparison": cmp,
                "origin": origin,
            },
        )
        period_seconds = int(
            (_time(market_cutoff) - _time(latest)).total_seconds()
        )
        observation = {
            "schema_version": OBSERVATION_SCHEMA,
            "source_stage": "PREWATCH",
            "opportunity_id": oid,
            "symbol": symbol.upper(),
            "base_level": base_level.upper(),
            "structure_level": "L1",
            "operation_level": "L1",
            "bsp_code": code,
            "structure_type": "l1_visible_open_role",
            "side": side,
            "direction": direction,
            "comparison_fingerprint": cmp,
            "c_origin_fingerprint": origin,
            "closed_bar_seq": int(closed_bar_seq),
            "closed_bar_open_time": latest,
            "closed_bar_close_time": market_cutoff,
            "period_seconds": period_seconds,
            "high": float(last["high"]),
            "low": float(last["low"]),
            "close": float(last["close"]),
            "histogram": hist,
            "macd_revision": rev,
            "macd_periods": periods,
            "area_unit": unit,
            "a_directional_area": a_area,
            "c_struct_directional_area": struct_area,
            "c_visible_directional_area": visible_area,
            "c_area_start_exclusive": c_interval["start_exclusive"],
            "c_area_end_inclusive": c_interval["end_inclusive"],
            "c_area_owned_bar_count": c_interval["owned_bar_count"],
            "c_area_first_owned_bar_time": c_interval["first_owned_bar_time"],
            "c_area_last_owned_bar_time": c_interval["last_owned_bar_time"],
            "c_area_component_indices": [int(row["idx"]) for row in c],
            "c_source_evidence_class": out["lower_source"]["evidence_class"],
            "c_source_indices": list(out["lower_source"]["selected_c_source_indices"]),
            "c_source_root_indices": list(out["lower_source"]["selected_c_root_indices"]),
            "c_source_tentative_indices": list(
                out["lower_source"]["tentative_source_indices"]
            ),
            "c_required_nine_member_upgrade_observed": bool(
                out["lower_source"]["whole_role_diagnostic"][
                    "required_nine_member_upgrade_observed"
                ]
            ),
            "current_bar_directional_area": max(hist if direction == "up" else -hist, 0.0),
            "structure_ok": True,
            "structure_blockers": [],
            "price_position_ok": bool(price_ok),
            "price_position_blockers": [] if price_ok else ["C_not_beyond_A_or_envelope"],
            "current_extreme_time": str(native["t2"]),
            "current_extreme_price": float(native["p2"]),
            "fractal_valid": fractal.get("valid") is True,
            "fractal_extreme_time": fractal.get("extreme_time"),
            "fractal_extreme_price": fractal.get("extreme_price"),
            "fractal_confirmed_at": fractal.get("confirmed_at"),
            "fractal_reason": fractal.get("reason", ""),
            "full_context_ok": False,
            "context_blockers": [
                "independent_observation_not_formal_authority",
                "execution_cost_gate_unknown",
            ],
            "cost_gate_ok": None,
            "source_revision": source_revision,
            "received_at": replay_received_at_utc,
            "source_lane": "independent_L1_visible_role_shadow",
            "execution_allowed": False,
            "C_visible_complete": True,
            "C_visible_prefix_complete": True,
            "C_structure_completed": False,
        }
        momentum_evidence = _first_visible_momentum_evidence(
            macd_prefix,
            opportunity_id=oid,
            code=code,
            side=side,
            c_start=c_span["t1"],
            latest=latest,
            source_revision=source_revision,
            macd_revision=rev,
            periods=periods,
            area_unit=unit,
            period_seconds=period_seconds,
        )
        if momentum_evidence is not None:
            observation["_first_visible_momentum_evidence"] = momentum_evidence
        out["observations"].append(observation)
        out["evaluations"].append(
            {
                "stage": "divergence",
                "status": "ADMITTED" if price_ok else "BLOCKED",
                "opportunity_id": oid,
                "code": code,
                "A": a_span,
                "C": c_span,
                "C_visible_until": market_cutoff,
                "C_visible_complete": True,
                "C_visible_prefix_complete": True,
                "C_structure_completed": False,
                "C_source_evidence_class": out["lower_source"]["evidence_class"],
                "C_source_indices": list(out["lower_source"]["selected_c_source_indices"]),
                "C_source_tentative_indices": list(
                    out["lower_source"]["tentative_source_indices"]
                ),
                "C_required_nine_member_upgrade_observed": bool(
                    out["lower_source"]["whole_role_diagnostic"][
                        "required_nine_member_upgrade_observed"
                    ]
                ),
                "a_area": a_area,
                "c_visible_area": visible_area,
                "projected_area_ratio": 2 * visible_area / a_area,
                "area_evidence": out["area_evidence"],
                "price_position_ok": price_ok,
                "fractal": fractal,
            }
        )
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        block("evidence_contract", str(exc))
    return annotate_view(out)
