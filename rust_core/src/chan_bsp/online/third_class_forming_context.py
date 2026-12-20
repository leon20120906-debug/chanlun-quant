"""Causal observation-only third-class context from the unresolved L0 tail."""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any, Mapping, Sequence

from chan_recursive_engine.pipeline.l0_whole_priority import (
    L0ThirdBspContext,
    _v27_extreme_reverse_filtered_graph,
    _v30_three_seg_strict_successor_qualified_graph,
    build_candidates,
    normalize_source,
    resolve_endpoint_rule_profile,
    selected_endpoint_policy,
    selected_l0_ruleset,
)
from chan_recursive_engine.pipeline.provisional_extreme_observation import _legal_roles

from ..first_class import _contiguous_legs
from ..outer_intervals import center_range_violations, role_centers
from .l0_internal import _direction, _roots, _same_geometry, _same_price
from .predictive_window_evidence import _bar_close_text, _time


_bar_timestamp = lru_cache(maxsize=32768)(_time)


RIGHTS = {
    "observation_only": True,
    "formal_eligible": False,
    "projection_eligible": False,
    "completion_eligible": False,
    "freeze_eligible": False,
    "execution_allowed": False,
}

FORMING_MEMBERS_MODE = "legal_forming_members_endpoint_rank_observation_only"
FIXED_CENTER_DEPARTURE_MODE = "verified_center_directional_extreme_departure_observation_only"


def build_closed_bar_binding(*, closed_bars, last, base_level, market_cutoff):
    """Validate the causal bar clock once and return reusable coordinates."""
    if (not closed_bars or str(closed_bars[-1].get("time")) != str(last.get("time"))
        or _time(_bar_close_text(closed_bars[-1], base_level)) != _time(market_cutoff)):
        return {"status": "blocked", "reason": "closed_prefix_clock_invalid"}
    try:
        bar_times = [_bar_timestamp(row["time"]) for row in closed_bars]
    except (KeyError, TypeError, ValueError):
        return {"status": "blocked", "reason": "closed_prefix_bar_time_invalid"}
    if len(set(bar_times)) != len(bar_times) or any(
        right <= left for left, right in zip(bar_times, bar_times[1:])
    ):
        return {"status": "blocked", "reason": "closed_prefix_bar_time_not_unique_increasing"}
    return {
        "status": "verified", "as_of_bar_time": str(last["time"]),
        "as_of_close_time": str(market_cutoff), "_bar_times": bar_times,
        "_bar_positions": {value: index for index, value in enumerate(bar_times)},
    }


def _supported_declared_range(row, physical_bars, *, required):
    try:
        p1, p2 = float(row["p1"]), float(row["p2"])
        lows = [float(bar["low"]) for bar in physical_bars]
        highs = [float(bar["high"]) for bar in physical_bars]
        explicit = row.get("low") is not None and row.get("high") is not None
        if not explicit:
            if required:
                return None
            low, high = min(p1, p2), max(p1, p2)
        else:
            low, high = float(row["low"]), float(row["high"])
    except (KeyError, TypeError, ValueError):
        return None
    values = [p1, p2, low, high, *lows, *highs]
    if not physical_bars or any(not math.isfinite(value) for value in values):
        return None
    physical_low, physical_high = min(lows), max(highs)
    invalid = (
        low > high
        or (low > p1 and not _same_price(low, p1))
        or (low > p2 and not _same_price(low, p2))
        or (high < p1 and not _same_price(high, p1))
        or (high < p2 and not _same_price(high, p2))
        or (low < physical_low and not _same_price(low, physical_low))
        or (high > physical_high and not _same_price(high, physical_high))
    )
    if invalid:
        return None
    # A declared structural extreme must be an actually traded candle extreme,
    # not an arbitrary number merely lying inside the whole physical envelope.
    if explicit and (
        not any(_same_price(low, value) for value in lows)
        or not any(_same_price(high, value) for value in highs)
    ):
        return None
    return low, high


def _physical_source_binding(raw_rows, rows, closed_bars, binding, required_roots):
    if binding.get("status") != "verified" or len(raw_rows) != len(rows):
        return False, "independent_context_closed_prefix_binding_invalid", "causal_evidence_missing"
    positions = binding["_bar_positions"]
    required = {"idx", "t1", "t2", "p1", "p2", "low", "high", "is_sure"}
    for raw, row in zip(raw_rows, rows):
        if not set(_roots(row)).intersection(required_roots):
            continue
        if (not isinstance(raw, Mapping) or not required.issubset(raw)
            or row.get("_v65_failed_breakout_missing_source_fields")
            or type(raw.get("is_sure")) is not bool):
            return False, "independent_context_original_source_fields_missing", "causal_evidence_missing"
        try:
            begin_time, finish_time = _bar_timestamp(raw["t1"]), _bar_timestamp(raw["t2"])
        except (KeyError, TypeError, ValueError):
            return False, "independent_context_source_time_invalid", "hard_rule_violation"
        if begin_time not in positions or finish_time not in positions:
            last_time = binding["_bar_times"][-1]
            if begin_time > last_time or finish_time > last_time:
                return False, "independent_context_future_source_time", "hard_rule_violation"
            return False, "independent_context_source_bar_coverage_missing", "causal_evidence_missing"
        try:
            begin, finish = positions[begin_time], positions[finish_time]
            direction = _direction(row)
            begin_key, finish_key = (("high", "low") if direction == "down" else ("low", "high"))
            valid = (
                direction in {"up", "down"} and begin < finish
                and _same_price(raw["p1"], closed_bars[begin][begin_key])
                and _same_price(raw["p2"], closed_bars[finish][finish_key])
                and _same_geometry(raw, row)
                and _same_price(raw["low"], row["low"])
                and _same_price(raw["high"], row["high"])
                and raw["is_sure"] is row["is_sure"]
                and _supported_declared_range(
                    raw, closed_bars[begin : finish + 1], required=True
                ) is not None
            )
        except (KeyError, TypeError, ValueError):
            valid = False
        if not valid:
            return False, "independent_context_source_bar_binding_invalid", "hard_rule_violation"
    return True, "", ""


def _blocked(reason: str, category: str = "causal_evidence_missing", **facts: Any):
    return {
        "status": "BLOCKED", "reason": reason, "evidence_category": category,
        "rights": dict(RIGHTS), **facts,
    }


def _candidate_row(candidate, source, *, idx: int, role: str):
    start, finish = int(candidate["start_offset"]), int(candidate["end_offset"])
    members = list(source[start : finish + 1])
    return {
        "idx": idx, "name": f"L1.shadow.{idx}",
        "t1": str(members[0]["t1"]), "t2": str(members[-1]["t2"]),
        "p1": float(members[0]["p1"]), "p2": float(members[-1]["p2"]),
        "low": min(float(row["low"]) for row in members),
        "high": max(float(row["high"]) for row in members),
        "direction": str(candidate["direction"]), "is_sure": False,
        "source_root_l0_segment_indices": [root for row in members for root in _roots(row)],
        "source_level_local_indices": [int(row["idx"]) for row in members],
        "source_level": "L0", "source_role": role,
        "observation_role_completed": False,
        "observation_completion_witness": None, **RIGHTS,
    }


def _penalty(candidate):
    status = str(candidate.get("partition_endpoint_status") or "")
    return 0 if status == "strict_both_endpoints" else (1 if status.startswith("allowed_") else 2)


def _summary(candidate, source):
    start, finish = int(candidate["start_offset"]), int(candidate["end_offset"])
    members = source[start : finish + 1]
    return {
        "root_range": [_roots(source[start])[0], _roots(source[finish])[-1]],
        "source_local_range": [int(source[start]["idx"]), int(source[finish]["idx"])],
        "direction": str(candidate["direction"]),
        "t1": str(members[0]["t1"]), "t2": str(members[-1]["t2"]),
        "p1": float(members[0]["p1"]), "p2": float(members[-1]["p2"]),
        "low": min(float(row["low"]) for row in members),
        "high": max(float(row["high"]) for row in members),
        "partition_endpoint_status": candidate.get("partition_endpoint_status"),
        "endpoint_admission_channel": candidate.get("endpoint_admission_channel"),
        "strict_endpoint_extreme_score": int(candidate.get("strict_endpoint_extreme_score") or 0),
    }


def _same_vertex(left, right):
    return str(left.get("t2")) == str(right.get("t1")) and _same_price(left.get("p2"), right.get("p1"))


def _identity(center, by):
    core = [int(value) for value in center.get("core_segment_indices") or ()]
    members = [int(value) for value in center.get("segment_indices") or ()]
    roots = [_roots(by[idx]) for idx in core]
    return {
        "core_root_ranges": [[values[0], values[-1]] for values in roots],
        "member_root_ranges": [
            [_roots(by[idx])[0], _roots(by[idx])[-1]] for idx in members
        ],
        "zd": float(center["zd"]), "zg": float(center["zg"]),
    }


def _admit_departure(*, known, role_rows, center, center_evidence, candidate,
                     tail, departure_end, mode, fixed_centers=()):
    departure = _candidate_row(candidate, tail, idx=int(role_rows[-1]["idx"]) + 1,
                               role="independent_shadow_forming_departure")
    if ((_direction(departure) == "down" and not float(departure["p2"]) < float(center["zd"]))
        or (_direction(departure) == "up" and not float(departure["p2"]) > float(center["zg"]))):
        return _blocked("independent_context_departure_not_outside_center", "hard_rule_violation", center_evidence=center_evidence)
    role_rows = [*role_rows, departure]
    by = {int(row["idx"]): row for row in role_rows}
    proof, failures = _legal_roles(role_rows, open_roles=True)
    if failures or proof.get("valid") is not True:
        return _blocked("independent_context_departure_role_invalid", "hard_rule_violation",
            center_evidence=center_evidence, role_failures=list(failures or (proof.get("reason"),)))
    resolved_centers = role_centers({
        "segment_indices": list(by),
        "forming_complete_role_diagnostic": proof,
    })
    departure_idx = int(departure["idx"])
    resolved = [item for item in resolved_centers
        if int(item.get("end_seg_idx", -1)) + 1 == departure_idx
        and int(item.get("leave_seg_idx") or -1) == departure_idx
        and (not fixed_centers or departure_idx in item["leave_global_indices"])]
    blockers = center_range_violations(resolved_centers, by)
    if blockers or len(resolved) != 1:
        return _blocked("independent_context_departure_center_role_invalid", "hard_rule_violation",
            center_evidence=center_evidence, role_blockers=sorted(set(blockers)),
            matching_center_count=len(resolved))
    center = dict(resolved[0])
    center_identity = center_evidence["center_identity"]
    resolved_identity = _identity(center, by)
    resolved_identity["departure_start_root"] = _roots(departure)[0]
    if resolved_identity != center_identity or (fixed_centers and
        [_identity(item, by) for item in resolved_centers]
        != [_identity(item, by) for item in fixed_centers]):
        return _blocked("independent_context_center_identity_changed", "hard_rule_violation",
            center_evidence=center_evidence)

    last_roots = _roots(known[-1])
    return {
        "status": "ADMITTED", "reason": "", "evidence_category": "legal_forming_independent_context",
        "center": center, "by": by, "known": role_rows, "departure": departure,
        "proof": {
            "mode": mode,
            "formal_anchor_idx": int(known[-1]["idx"]),
            "formal_anchor_root_range": [last_roots[0], last_roots[-1]],
            "center_evidence": center_evidence, "center_identity": center_identity,
            "center_member_indices": list(center["segment_indices"]),
            "center_core_indices": list(center["core_segment_indices"]),
            "center_boundary": [float(center["zd"]), float(center["zg"])],
            "departure_idx": departure_idx,
            "departure_root_range": [_roots(departure)[0], _roots(departure)[-1]],
            "departure_state": "legal_forming_observation",
            "return_root_range": [_roots(tail[departure_end + 1])[0], _roots(tail[-1])[-1]],
            "first_return_already_observed": True, "rights": dict(RIGHTS),
        },
        "rights": dict(RIGHTS),
    }


def _fixed_center_departure(*, centers, known, owner, tail, graph, closed_bars, binding):
    """Keep the verified center unchanged; only fill the missing shadow departure."""
    anchor = known[-1]
    matches = [center for center in centers if center.get("end_seg_idx") == int(anchor["idx"])]
    if not matches:
        return None
    if len(matches) != 1:
        return _blocked("independent_context_fixed_center_ambiguous", "hard_rule_violation")
    center = matches[0]
    if (
        center is not centers[-1]
        or center.get("leave_seg_idx") is not None
        or len(center["segment_indices"]) >= 9
    ):
        return None

    direction = _direction(owner)
    if (direction not in {"up", "down"} or direction != _direction(known[0])
        or direction != _direction(tail[0]) or _direction(anchor) not in {"up", "down"}
        or direction == _direction(anchor) or not _contiguous_legs(anchor, tail[0])):
        return _blocked("independent_context_fixed_departure_origin_invalid", "hard_rule_violation")

    by = {int(row["idx"]): row for row in known}
    member_roots = [_roots(row) for row in known]
    if (
        any(not roots or roots != list(range(roots[0], roots[-1] + 1)) for roots in member_roots)
        or any(row.get("is_sure") is not True for row in known)
        or any(not _contiguous_legs(left, right) for left, right in zip(known, known[1:]))
    ):
        return _blocked("independent_context_fixed_center_roots_invalid", "hard_rule_violation")
    identity = _identity(center, by)
    identity["departure_start_root"] = _roots(tail[0])[0]
    evidence = {
        "stage": "fixed_center_established",
        "center_source": "verified_same_level_role",
        "center_identity": identity,
        "center_member_indices": list(center["segment_indices"]),
        "center_core_indices": list(center["core_segment_indices"]),
        "center_boundary": [identity["zd"], identity["zg"]],
        "forming_members": [],
        "rights": dict(RIGHTS),
    }
    confirmed = {}
    for candidate in graph.get(0, ()):
        end = int(candidate["end_offset"])
        if (int(candidate["start_offset"]) != 0 or str(candidate["direction"]) != direction
            or candidate.get("third_bsp_boundary_violations")
            or candidate.get("third_bsp_return_violations")
            or any(row.get("is_sure") is not True for row in tail[: end + 1])):
            continue
        confirmed[end] = candidate
    if not confirmed:
        return _blocked("independent_context_fixed_confirmed_departure_missing", center_evidence=evidence)

    # Read the entire closed scope from the pending owner's origin, including
    # wicks between L0 endpoints and after the candidate's first reverse source.
    field, extreme_of = ("high", max) if direction == "up" else ("low", min)
    start = binding["_bar_positions"][_bar_timestamp(tail[0]["t1"])]
    try:
        prices = [float(row[field]) for row in closed_bars[start:]]
        prices.extend(float(row[field]) for row in tail)
    except (KeyError, TypeError, ValueError):
        return _blocked("independent_context_fixed_departure_range_invalid", "hard_rule_violation")
    if not prices or any(not math.isfinite(price) for price in prices):
        return _blocked("independent_context_fixed_departure_range_invalid", "hard_rule_violation")
    extreme = extreme_of(prices)
    evidence["departure_directional_extreme"] = {
        "price": extreme, "field": field, "from": tail[0]["t1"],
        "through": binding["as_of_bar_time"], "source": "full_closed_ohlc_and_lower_ranges",
    }
    eligible = [end for end in confirmed if float(tail[end]["p2"]) == extreme]
    if not eligible:
        return _blocked("independent_context_fixed_departure_not_current_extreme", center_evidence=evidence)
    if len(eligible) != 1:
        return _blocked("independent_context_fixed_departure_ambiguous", "hard_rule_violation",
                        center_evidence=evidence)
    end = eligible[0]
    if (end + 1 >= len(tail) or _direction(tail[end + 1]) == direction
        or not _contiguous_legs(tail[end], tail[end + 1])):
        return _blocked("independent_context_fixed_first_return_missing", center_evidence=evidence)
    evidence["departure_source"] = {
        **_summary(confirmed[end], tail), "mode": "exact_next_q0_v30_legal_graph",
        "indices": [int(row["idx"]) for row in tail[: end + 1]],
        "all_confirmed": True,
    }
    return _admit_departure(
        known=known, role_rows=known, center=center, center_evidence=evidence,
        candidate=confirmed[end], tail=tail, departure_end=end,
        mode=FIXED_CENTER_DEPARTURE_MODE, fixed_centers=centers,
    )


def extract_independent_third_context(
    *, known: Sequence[Mapping[str, Any]], lower_rows: Sequence[Mapping[str, Any]],
    lower_report: Mapping[str, Any] | None, projection: Mapping[str, Any],
    symbol: str = "",
    closed_bars: Sequence[Mapping[str, Any]] = (),
    closed_binding: Mapping[str, Any] | None = None,
    verified_centers: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Select a causal center before independently assessing departure/return."""
    del symbol
    if selected_l0_ruleset() != "ver9" or selected_endpoint_policy() != "legacy_compatible":
        return _blocked("independent_context_rule_profile_unsupported")
    if not known or not isinstance(lower_report, Mapping):
        return _blocked("independent_context_source_missing")
    if projection.get("status") != "verified":
        return _blocked("independent_context_projection_anchor_unverified", projection_reason=projection.get("reason"))
    last_roots = _roots(known[-1])
    if not last_roots:
        return _blocked("independent_context_upper_anchor_root_missing")

    try:
        raw_rows = list(lower_report.get("segments") or ())
        if any(not isinstance(row, Mapping) or row.get("p1") is None or row.get("p2") is None
               for row in raw_rows):
            return _blocked("independent_context_original_source_fields_missing")
        rows = normalize_source(raw_rows)
        visible = {int(row["idx"]): row for row in (lower_rows or ())}
        indices = [int(row["idx"]) for row in rows]
    except KeyError as exc:
        return _blocked("independent_context_original_source_fields_missing", missing_field=str(exc))
    except (TypeError, ValueError, OverflowError) as exc:
        return _blocked("independent_context_lower_source_invalid", "hard_rule_violation",
                        source_validation_error=str(exc))
    required_roots = {
        root for upper in known for root in _roots(upper)
    }
    anchor_root = last_roots[-1]
    required_roots.update(
        root for row in rows for root in _roots(row) if root > anchor_root
    )
    physically_bound, binding_reason, binding_category = _physical_source_binding(
        raw_rows, rows, closed_bars, closed_binding or {}, required_roots
    )
    if not physically_bound:
        return _blocked(binding_reason, binding_category)
    if (not rows or len(indices) != len(set(indices))
        or indices != list(range(indices[0], indices[-1] + 1))
        or any(int(row["idx"]) not in visible
            or not _same_geometry(row, visible[int(row["idx"])])
            or not _same_price(row.get("low"), visible[int(row["idx"])].get("low"))
            or not _same_price(row.get("high"), visible[int(row["idx"])].get("high"))
            or _roots(row) != _roots(visible[int(row["idx"])])
            or row.get("is_sure") is not visible[int(row["idx"])].get("is_sure")
            for row in rows)):
        return _blocked("independent_context_lower_source_binding_invalid", "hard_rule_violation")

    root_positions = {root: pos for pos, row in enumerate(rows) for root in _roots(row)}
    anchor = root_positions.get(last_roots[-1])
    if anchor is None or anchor + 1 >= len(rows):
        return _blocked("independent_context_no_lower_tail")
    tail = rows[anchor + 1 :]
    tail_roots = [root for row in tail for root in _roots(row)]
    if (not tail_roots
        or tail_roots != list(range(last_roots[-1] + 1, tail_roots[-1] + 1))
        or any(len(_roots(row)) != 1 for row in tail)
        or any(not _contiguous_legs(a, b) for a, b in zip(tail, tail[1:]))
        or any(_direction(a) == _direction(b) for a, b in zip(tail, tail[1:]))
        or any(type(row.get("is_sure")) is not bool for row in tail)
        or any(
            row.get("is_sure") is True
            for first_false, row in enumerate(tail)
            if any(value.get("is_sure") is False for value in tail[:first_false])
        )):
        return _blocked("independent_context_tail_contract_invalid", "hard_rule_violation")

    units = list(lower_report.get("final_units") or ())
    owner = units[-1] if units else {}
    owner_indices = [int(value) for value in owner.get("segment_indices") or ()]
    owner_conflicts = {
        key: owner[key]
        for key in (
            "hard_structure_violations", "forming_role_frontier_witness",
            "forming_unabsorbable_ddgg_witness", "reverse_origin_witness",
        )
        if owner.get(key)
    }
    if (owner.get("unit_type") != "boundary_pending"
        or owner.get("completion_state") != "forming"
        or owner.get("is_sure") is not False
        or owner_indices != [int(row["idx"]) for row in tail]):
        return _blocked("independent_context_pending_owner_invalid", "hard_rule_violation")
    if owner_conflicts:
        return _blocked(
            "independent_context_pending_owner_hard_witness",
            "hard_rule_violation",
            owner_indices=owner_indices,
            witnesses=owner_conflicts,
        )

    profile = resolve_endpoint_rule_profile("legacy_compatible")
    bsp_context = L0ThirdBspContext(
        rows, protect_origin_prefix=profile.protect_origin_prefix
    )
    segment_by_idx = {int(row["idx"]): row for row in rows}
    structural_graph, diagnostics = build_candidates(
        tail, endpoint_policy="legacy_compatible",
        third_bsp_context=bsp_context,
        _apply_reverse_origin_gate=False,
    )
    q0_graph, _ = _v27_extreme_reverse_filtered_graph(
        tail, structural_graph, third_bsp_context=bsp_context,
        segment_by_idx=segment_by_idx,
    )
    graph, _, _ = _v30_three_seg_strict_successor_qualified_graph(
        tail, structural_graph, q0_graph, third_bsp_context=bsp_context,
        segment_by_idx=segment_by_idx,
    )

    # Rank the center before looking at departure or return. This prevents a
    # later profitable price from selecting an earlier structural explanation.
    alternatives = []
    anchor_direction = _direction(known[-1])
    for first in graph.get(0, ()):
        first_end = int(first["end_offset"])
        second_start = first_end + 1
        if (str(first["direction"]) == anchor_direction
            or any(row.get("is_sure") is not True for row in tail[: first_end + 1])
            or first.get("third_bsp_boundary_violations")
            or first.get("third_bsp_return_violations")):
            continue
        for second in graph.get(second_start, ()):
            second_end = int(second["end_offset"])
            if (str(second["direction"]) != anchor_direction
                or any(row.get("is_sure") is not True for row in tail[second_start : second_end + 1])
                or second.get("third_bsp_boundary_violations")
                or second.get("third_bsp_return_violations")
                or not _same_vertex(tail[first_end], tail[second_start])):
                continue
            base = int(known[-1]["idx"])
            first_row = _candidate_row(first, tail, idx=base + 1, role="independent_shadow_legal_unfinished_center_member")
            second_row = _candidate_row(second, tail, idx=base + 2, role="independent_shadow_legal_unfinished_center_member")
            role_rows = [dict(row) for row in known] + [first_row, second_row]
            role_proof, failures = _legal_roles(role_rows, open_roles=True)
            if failures or role_proof.get("valid") is not True:
                continue
            by = {int(row["idx"]): row for row in role_rows}
            centers = role_centers({"segment_indices": list(by), "forming_complete_role_diagnostic": role_proof})
            blockers = center_range_violations(centers, by)
            selected = [center for center in centers if int(center.get("end_seg_idx", -1)) == base + 2]
            if blockers or len(selected) != 1 or len(selected[0].get("segment_indices") or ()) >= 9:
                continue
            alternatives.append({
                "rank": (_penalty(first) + _penalty(second), _penalty(second)),
                "first": first, "second": second, "second_end": second_end,
                "rows": role_rows, "by": by, "role_proof": role_proof,
                "center": dict(selected[0]),
            })

    if not alternatives:
        rejections = dict(diagnostics.get("candidate_rejection_counts") or {})
        if verified_centers:
            fixed = _fixed_center_departure(
                centers=verified_centers, known=known, owner=owner,
                tail=tail, graph=graph, closed_bars=closed_bars, binding=closed_binding,
            )
            if fixed is not None:
                if fixed["status"] == "BLOCKED":
                    fixed.update(proof_mode=FIXED_CENTER_DEPARTURE_MODE, candidate_rejection_counts=rejections)
                return fixed
        return _blocked("independent_context_legal_center_missing",
            stage="waiting_legal_forming_center_members",
            candidate_rejection_counts=rejections)
    alternatives.sort(key=lambda value: value["rank"])
    best = alternatives[0]
    peers = [item for item in alternatives if item["rank"] == best["rank"]]
    identities = {(
        tuple(tuple(v) for v in _identity(item["center"], item["by"])["core_root_ranges"]),
        tuple(tuple(v) for v in _identity(item["center"], item["by"])["member_root_ranges"]),
        tuple(_summary(item["first"], tail)["root_range"]),
        tuple(_summary(item["second"], tail)["root_range"]),
        int(item["second_end"]),
        float(item["center"]["zd"]), float(item["center"]["zg"]),
    ) for item in peers}
    if len(identities) != 1:
        return _blocked("independent_context_center_ambiguous",
            stage="multiple_equally_qualified_legal_centers", best_rank=list(best["rank"]),
            alternatives=[{"rank": list(item["rank"]), "first": _summary(item["first"], tail),
                "second": _summary(item["second"], tail),
                "center_boundary": [float(item["center"]["zd"]), float(item["center"]["zg"])]} for item in peers])

    center, by = best["center"], best["by"]
    center_identity = _identity(center, by)
    center_identity["departure_start_root"] = (
        _roots(tail[int(best["second_end"]) + 1])[0]
        if int(best["second_end"]) + 1 < len(tail)
        else _roots(tail[int(best["second_end"])])[-1] + 1
    )
    center_evidence = {
        "stage": "center_established", "center_identity": center_identity,
        "center_member_indices": list(center["segment_indices"]),
        "center_core_indices": list(center["core_segment_indices"]),
        "center_boundary": [float(center["zd"]), float(center["zg"])],
        "forming_members": [
            {**_summary(best["first"], tail), "completion_state": "legal_unfinished_observation"},
            {**_summary(best["second"], tail), "completion_state": "legal_unfinished_observation"},
        ],
        "alternatives": [{"rank": list(item["rank"]), "selected": item is best,
            "first": _summary(item["first"], tail), "second": _summary(item["second"], tail),
            "center_boundary": [float(item["center"]["zd"]), float(item["center"]["zg"])],
            "selection_reason": (
                "best_existing_endpoint_quality" if item is best
                else "equally_ranked_same_explanation" if item["rank"] == best["rank"]
                else "lower_existing_endpoint_quality"
            )}
            for item in alternatives],
        "rights": dict(RIGHTS),
    }

    departure_start = int(best["second_end"]) + 1
    departures = [candidate for candidate in graph.get(departure_start, ())
        if str(candidate["direction"]) != str(best["second"]["direction"])
        and not candidate.get("third_bsp_boundary_violations")
        and not candidate.get("third_bsp_return_violations")]
    if not departures:
        return _blocked("independent_context_legal_departure_missing",
            stage="center_established_waiting_legal_departure_shape", center_evidence=center_evidence)
    departures.sort(key=lambda candidate: (_penalty(candidate), -int(candidate["end_offset"])))
    departure_candidate = departures[0]
    if (len(departures) > 1 and _penalty(departures[1]) == _penalty(departure_candidate)
        and int(departures[1]["end_offset"]) != int(departure_candidate["end_offset"])):
        return _blocked("independent_context_departure_ambiguous",
            stage="center_established_multiple_legal_departures", center_evidence=center_evidence)
    departure_end = int(departure_candidate["end_offset"])
    if any(row.get("is_sure") is not True for row in tail[departure_start : departure_end + 1]):
        return _blocked("independent_context_departure_source_unconfirmed",
            stage="center_established_departure_source_unconfirmed", center_evidence=center_evidence,
            departure_root_range=[_roots(tail[departure_start])[0], _roots(tail[departure_end])[-1]])
    if departure_end + 1 >= len(tail):
        return _blocked("independent_context_first_return_missing",
            stage="legal_departure_waiting_first_return", center_evidence=center_evidence,
            departure_root_range=[_roots(tail[departure_start])[0], _roots(tail[departure_end])[-1]])
    if _direction(tail[departure_end + 1]) == str(departure_candidate["direction"]):
        return _blocked("independent_context_first_return_direction_invalid", "hard_rule_violation", center_evidence=center_evidence)

    return _admit_departure(
        known=known, role_rows=best["rows"], center=center, center_evidence=center_evidence,
        candidate=departure_candidate, tail=tail, departure_end=departure_end,
        mode=FORMING_MEMBERS_MODE,
    )


__all__ = [
    "RIGHTS", "_supported_declared_range", "build_closed_bar_binding",
    "extract_independent_third_context",
]
