"""Independent source replay for the V70 earlier-extreme completion.

The production completion witness is never treated as proof.  It only names
the ranges and the original decision frontier.  This module rebuilds the
native pair, both proposed candidates, the later standalone completion,
anti-absorption and boundary protection from the same-level source prefix
that was visible at that frontier.

The caller supplies a native classifier callback because the ordinary
classifier must run with V70 injection disabled.  This keeps the audit module
independent of the production V70 candidate/witness builder while reusing the
existing V69 solver and source contracts.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from hashlib import sha256
import json
from math import isclose
from typing import Any


CHANNEL = "earlier_extreme_completed_pair"
SCHEMA = "v70_earlier_extreme_completion_v1"
EPSILON = 1e-10

# callback(rows, fixed_classification_head) -> {
#   "payload": classify_l0_whole_priority result,
#   "completed_edges": iterable[[start_seg_idx, end_seg_idx]],
# }
NativeClassifier = Callable[
    [Sequence[Mapping[str, Any]], bool], Mapping[str, Any]
]


def _stable_revision(value: Any) -> str:
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), default=str,
        ).encode("utf-8")
    ).hexdigest()


def verified_prior_anchor_from_audit(
    final_unit_id: int,
    audit: Mapping[str, Any],
    source: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build one classifier anchor only from a passed source-replay audit.

    The declared completion certificate is deliberately not read here.  A
    later V70 decision may inherit only the earlier audit's recomputed witness
    and a digest independently rebuilt over that earlier decision prefix.
    """
    if (
        audit.get("passed") is not True
        or audit.get("completion_evidence_matches") is not True
        or audit.get("completion_confirming_seg_idx_matches") is not True
    ):
        raise ValueError("prior_v70_anchor_audit_not_passed")
    witness = audit.get("recomputed_witness")
    if not isinstance(witness, Mapping):
        raise ValueError("prior_v70_anchor_recomputed_witness_missing")
    try:
        from .earlier_extreme_boundary import (
            VERIFIED_ANCHOR_SCHEMA,
            verified_anchor_source_digest,
        )

        decision_asof = int(witness["boundary_decision_asof_seg_idx"])
        source_frontier = witness["source_frontier"]
        anchor = {
            "schema": VERIFIED_ANCHOR_SCHEMA,
            "earlier_range": list(_closed_range(witness["earlier_range"]) or ()),
            "displaced_native_range": list(
                _closed_range(witness["displaced_native_range"]) or ()
            ),
            "later_range": list(_closed_range(witness["later_range"]) or ()),
            "native_pair_range": list(
                _closed_range(witness["native_pair_range"]) or ()
            ),
            "old_turn": int(witness["old_turn"]),
            "new_turn": int(witness["new_turn"]),
            "direction": str(witness["direction"]),
            "boundary_decision_asof_seg_idx": decision_asof,
            "source_frontier": deepcopy(dict(source_frontier)),
            "source_digest": verified_anchor_source_digest(
                source, decision_asof,
            ),
        }
    except (KeyError, TypeError, ValueError):
        raise ValueError("prior_v70_anchor_recomputed_witness_invalid") from None
    if (
        any(
            len(anchor[name]) != 2
            for name in (
                "earlier_range", "displaced_native_range", "later_range",
                "native_pair_range",
            )
        )
        or anchor["direction"] not in {"up", "down"}
        or not isinstance(anchor["source_digest"], str)
        or not anchor["source_digest"]
    ):
        raise ValueError("prior_v70_anchor_recomputed_witness_invalid")
    return {
        "final_unit_id": int(final_unit_id),
        "anchor": anchor,
        "anchor_revision": _stable_revision(anchor),
    }


def ranked_best_boundary(
    direction: str, options: Sequence[tuple[int, float]],
) -> tuple[int, float]:
    """Choose the best price and, on an exact tie, the earlier turn."""
    if direction not in {"up", "down"} or not options:
        raise ValueError("ranked earlier-extreme options are invalid")
    return max(
        ((int(turn), float(price)) for turn, price in options),
        key=lambda option: (
            option[1] if direction == "up" else -option[1],
            -option[0],
        ),
    )


def source_domain_contract_issue(
    unit: Mapping[str, Any], source: Sequence[Mapping[str, Any]],
) -> str | None:
    """Reject a malformed V70 decision domain before candidate-graph work.

    Historical excluded rows before the native pair and physical rows after the
    original decision are deliberately outside this check.  Every same-level
    atom from the native-pair start through the recorded decision must remain
    present, confirmed and explicit.
    """
    from .fixed_core_member_continuity import (
        bridge_source_fields_were_explicit,
    )

    witness = unit.get("completion_confirmation_witness")
    if not isinstance(witness, Mapping):
        return "v70_completion_witness_missing"
    native_pair = _closed_range(witness.get("native_pair_range"))
    frontier = witness.get("source_frontier")
    if native_pair is None or not isinstance(frontier, Mapping):
        return "v70_decision_source_domain_invalid"
    try:
        decision_asof = int(frontier["decision_asof_seg_idx"])
    except (KeyError, TypeError, ValueError):
        return "v70_decision_source_domain_invalid"
    if decision_asof < native_pair[1]:
        return "v70_decision_source_domain_invalid"
    relevant: dict[int, Mapping[str, Any]] = {}
    for row in source:
        if not isinstance(row, Mapping) or row.get("idx") is None:
            continue
        try:
            idx = int(row["idx"])
        except (TypeError, ValueError):
            return "v70_decision_source_domain_invalid"
        if native_pair[0] <= idx <= decision_asof:
            if idx in relevant:
                return "v70_decision_source_domain_not_contiguous"
            relevant[idx] = row
    expected = list(range(native_pair[0], decision_asof + 1))
    if sorted(relevant) != expected:
        return "v70_decision_source_domain_not_contiguous"
    for idx in expected:
        row = relevant[idx]
        if row.get("is_sure") is not True:
            return "v70_decision_source_domain_contains_unconfirmed"
        if not bridge_source_fields_were_explicit(row):
            return "v70_decision_source_domain_not_explicit"
    return None


def _closed_range(value: Any) -> tuple[int, int] | None:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or type(value[0]) is not int
        or type(value[1]) is not int
        or value[0] > value[1]
    ):
        return None
    return int(value[0]), int(value[1])


def _range_overlaps(
    target: tuple[int, int], protected: Sequence[Sequence[int]],
) -> bool:
    start, end = target
    for raw in protected:
        current = _closed_range(raw)
        if current is not None and start <= current[1] and current[0] <= end:
            return True
    return False


def _walk_range(unit: Mapping[str, Any]) -> tuple[int, int] | None:
    try:
        return int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
    except (KeyError, TypeError, ValueError):
        return None


def _walks(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [
        unit for unit in payload.get("final_walks") or []
        if isinstance(unit, Mapping)
    ]


def _verified_anchor_ranges(payload: Mapping[str, Any]) -> list[list[int]]:
    diagnostics = payload.get("whole_priority_diagnostics")
    if not isinstance(diagnostics, Mapping):
        return []
    tail = diagnostics.get("tail_window_optimization")
    earlier = (
        tail.get("earlier_extreme_boundary")
        if isinstance(tail, Mapping) else None
    )
    raw = (
        earlier.get("verified_anchor_ranges")
        if isinstance(earlier, Mapping) else None
    )
    result = []
    for value in raw or []:
        current = _closed_range(value)
        if current is None:
            raise ValueError("verified_prior_anchor_diagnostic_invalid")
        result.append(list(current))
    return result


def _validate_prior_anchor_bindings(
    bindings: Sequence[Mapping[str, Any]],
    *,
    current_native_pair: tuple[int, int],
    current_decision_asof: int,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Validate a strictly earlier, non-overlapping source-rebuilt chain."""
    from .earlier_extreme_boundary import VERIFIED_ANCHOR_SCHEMA

    result: list[dict[str, Any]] = []
    last_pair_end: int | None = None
    seen_unit_ids: set[int] = set()
    for raw in bindings:
        if not isinstance(raw, Mapping):
            return None, "verified_prior_anchor_binding_invalid"
        anchor = raw.get("anchor")
        if not isinstance(anchor, Mapping):
            return None, "verified_prior_anchor_binding_invalid"
        try:
            unit_id = int(raw["final_unit_id"])
            decision = int(anchor["boundary_decision_asof_seg_idx"])
            native_pair = _closed_range(anchor["native_pair_range"])
            earlier = _closed_range(anchor["earlier_range"])
            displaced = _closed_range(anchor["displaced_native_range"])
            later = _closed_range(anchor["later_range"])
            old_turn = int(anchor["old_turn"])
            new_turn = int(anchor["new_turn"])
            source_frontier = anchor["source_frontier"]
            anchor_revision = str(raw["anchor_revision"])
        except (KeyError, TypeError, ValueError):
            return None, "verified_prior_anchor_binding_invalid"
        if (
            native_pair is None or earlier is None or displaced is None
            or later is None or not isinstance(source_frontier, Mapping)
            or unit_id in seen_unit_ids
            or anchor.get("schema") != VERIFIED_ANCHOR_SCHEMA
            or anchor_revision != _stable_revision(dict(anchor))
            or not isinstance(anchor.get("source_digest"), str)
            or not anchor.get("source_digest")
            or str(anchor.get("direction") or "") not in {"up", "down"}
            or earlier != (native_pair[0], new_turn)
            or displaced != (native_pair[0], old_turn)
            or later != (new_turn + 1, native_pair[1])
            or decision >= current_decision_asof
            or native_pair[1] >= current_native_pair[0]
            or (last_pair_end is not None and native_pair[0] <= last_pair_end)
        ):
            return None, "verified_prior_anchor_chain_invalid"
        try:
            if any(
                int(source_frontier[name]) != decision
                for name in (
                    "last_confirmed_seg_idx", "decision_asof_seg_idx",
                    "evidence_confirmation_asof_seg_idx",
                )
            ):
                return None, "verified_prior_anchor_chain_invalid"
        except (KeyError, TypeError, ValueError):
            return None, "verified_prior_anchor_chain_invalid"
        seen_unit_ids.add(unit_id)
        last_pair_end = native_pair[1]
        result.append({
            "final_unit_id": unit_id,
            "anchor": deepcopy(dict(anchor)),
            "anchor_revision": anchor_revision,
        })
    return result, None


def _matching_walk(
    payload: Mapping[str, Any], wanted: tuple[int, int],
) -> Mapping[str, Any] | None:
    matches = [unit for unit in _walks(payload) if _walk_range(unit) == wanted]
    return matches[0] if len(matches) == 1 else None


def _source_rows_at_frontier(
    source: Sequence[Mapping[str, Any]], frontier: int, *,
    required_explicit_from: int,
) -> list[dict[str, Any]] | None:
    from .fixed_core_member_continuity import (
        bridge_source_fields_were_explicit,
    )

    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    reached = False
    required = {
        "idx", "is_sure", "p1", "p2", "low", "high", "direction",
        "t1", "t2",
    }
    for raw in source:
        try:
            idx = int(raw["idx"])
        except (KeyError, TypeError, ValueError):
            return None
        if idx > frontier:
            break
        if (
            not isinstance(raw, Mapping)
            or not required.issubset(raw)
            or raw.get("is_sure") is not True
            or (
                idx >= int(required_explicit_from)
                and not bridge_source_fields_were_explicit(raw)
            )
            or str(raw.get("direction") or "") not in {"up", "down"}
            or any(
                type(raw.get(field)) not in (int, float)
                for field in ("p1", "p2", "low", "high")
            )
            or any(
                type(raw.get(field)) is not str for field in ("t1", "t2")
            )
        ):
            return None
        if idx in seen:
            return None
        if rows and idx != int(rows[-1]["idx"]) + 1:
            return None
        seen.add(idx)
        rows.append(dict(raw))
        if idx == frontier:
            reached = True
            break
    return rows if reached else None


def _candidate_map(
    rows: Sequence[Mapping[str, Any]],
    *,
    min_start_idx: int | None = None,
) -> dict[tuple[int, int], dict[str, Any]]:
    from . import l0_whole_priority as core
    from .v70_incremental_prefix import active_v70_prefix_context

    physical = core.normalize_source(rows)
    confirmed = [row for row in physical if row.get("is_sure") is True]
    v70_ctx = active_v70_prefix_context()
    if (
        v70_ctx is not None
        and len(confirmed) == len(physical)
        and v70_ctx.protect_origin_prefix
        and v70_ctx.policy == "legacy_compatible"
    ):
        span = v70_ctx.match_sub_domain(confirmed)
        if span is not None:
            if (
                span[0] > 0
                or not v70_ctx.head_start_filtered
                or (
                    min_start_idx is not None
                    and confirmed
                    and int(min_start_idx) > int(confirmed[0]["idx"])
                )
            ):
                eligible, _qual, _w = v70_ctx.slice_qualification(
                    span[0], span[1]
                )
            else:
                context = core.L0ThirdBspContext(
                    physical, protect_origin_prefix=True
                )
                raw, _diagnostics = v70_ctx.slice_raw_graph(span[0], span[1])
                eligible, _rejections = core._v27_extreme_reverse_filtered_graph(
                    confirmed, raw, third_bsp_context=context,
                )
            return {
                (
                    int(confirmed[start]["idx"]),
                    int(confirmed[int(candidate["end_offset"])]["idx"]),
                ): dict(candidate)
                for start, options in eligible.items()
                for candidate in options
            }
    context = core.L0ThirdBspContext(physical, protect_origin_prefix=True)
    raw, _diagnostics = core.build_candidates(
        confirmed,
        third_bsp_context=context,
        _apply_reverse_origin_gate=False,
    )
    eligible, _rejections = core._v27_extreme_reverse_filtered_graph(
        confirmed, raw, third_bsp_context=context,
    )
    return {
        (
            int(confirmed[start]["idx"]),
            int(confirmed[int(candidate["end_offset"])]["idx"]),
        ): dict(candidate)
        for start, options in eligible.items()
        for candidate in options
    }


def _completed_edges(value: Mapping[str, Any]) -> set[tuple[int, int]]:
    result: set[tuple[int, int]] = set()
    for raw in value.get("completed_edges") or []:
        current = (
            (
                int(raw["start_seg_idx"]), int(raw["end_seg_idx"]),
            )
            if isinstance(raw, Mapping)
            and raw.get("start_seg_idx") is not None
            and raw.get("end_seg_idx") is not None
            else _closed_range(raw)
        )
        if current is not None:
            result.add(current)
    return result


def _protected_ranges(payload: Mapping[str, Any]) -> list[list[int]]:
    diagnostics = payload.get("whole_priority_diagnostics") or {}
    tail = (
        diagnostics.get("tail_window_optimization")
        or diagnostics.get("tail3_window_completion")
        or {}
    )
    return [
        [int(raw[0]), int(raw[1])]
        for raw in tail.get("confirmed_reverse_bsp_cut_ranges") or []
        if _closed_range(raw) is not None
    ]


def _standalone_later_facts(
    payload: Mapping[str, Any], later_range: tuple[int, int],
) -> tuple[dict[str, Any], Mapping[str, Any]] | None:
    later = _matching_walk(payload, later_range)
    if later is None:
        return None
    witness = later.get("completion_confirmation_witness")
    if not isinstance(witness, Mapping):
        return None
    reverse_range = _closed_range(witness.get("reverse_structure_range"))
    if (
        witness.get("confirmation_channel") != "immediate_strict_reverse"
        or witness.get("confirmation_root_natural_q0") is not True
        or witness.get("reverse_structure_requires_own_completion") is not False
        or reverse_range is None
        or reverse_range[0] != later_range[1] + 1
    ):
        return None
    try:
        confirmation_effective = int(witness["confirmation_effective_seg_idx"])
        evidence_asof = int(witness["evidence_confirmation_asof_seg_idx"])
    except (KeyError, TypeError, ValueError):
        return None
    return dict(witness), later


def _expected_witness(
    unit: Mapping[str, Any],
    source: Sequence[Mapping[str, Any]],
    declared: Mapping[str, Any],
    *,
    classify_native: NativeClassifier,
    external_protected_ranges: Sequence[Sequence[int]],
    frozen_through: int,
    verified_prior_anchors: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    ranges = {
        name: _closed_range(declared.get(name))
        for name in (
            "earlier_range", "displaced_native_range", "later_range",
            "native_pair_range",
        )
    }
    if any(value is None for value in ranges.values()):
        return None, "declared_ranges_invalid", {}
    earlier = ranges["earlier_range"]
    displaced = ranges["displaced_native_range"]
    later = ranges["later_range"]
    native_pair = ranges["native_pair_range"]
    assert earlier and displaced and later and native_pair
    try:
        new_turn = int(declared["new_turn"])
        old_turn = int(declared["old_turn"])
        source_frontier = declared["source_frontier"]
        decision_asof = int(source_frontier["decision_asof_seg_idx"])
        last_confirmed = int(source_frontier["last_confirmed_seg_idx"])
        evidence_asof = int(source_frontier["evidence_confirmation_asof_seg_idx"])
    except (KeyError, TypeError, ValueError):
        return None, "declared_frontier_invalid", {}
    unit_range = _walk_range(unit)
    if (
        unit_range != earlier
        or earlier != (native_pair[0], new_turn)
        or displaced != (native_pair[0], old_turn)
        or later != (new_turn + 1, native_pair[1])
        or displaced[1] + 1 > native_pair[1]
        or new_turn == old_turn
        or last_confirmed != decision_asof
        or evidence_asof != decision_asof
        or declared.get("confirmation_channel") != CHANNEL
        or declared.get("schema") != SCHEMA
    ):
        return None, "declared_boundary_contract_invalid", {}
    prior_anchor_bindings, prior_anchor_issue = (
        _validate_prior_anchor_bindings(
            verified_prior_anchors,
            current_native_pair=native_pair,
            current_decision_asof=decision_asof,
        )
    )
    if prior_anchor_issue is not None:
        return None, prior_anchor_issue, {}
    assert prior_anchor_bindings is not None
    prefix = _source_rows_at_frontier(
        source, decision_asof,
        required_explicit_from=native_pair[0],
    )
    if prefix is None:
        return None, "decision_prefix_unavailable", {}
    by_idx = {int(row["idx"]): position for position, row in enumerate(prefix)}
    required = {
        native_pair[0], old_turn, new_turn, new_turn + 1, native_pair[1]
    }
    if not required.issubset(by_idx):
        return None, "boundary_source_missing", {}
    if (
        by_idx[new_turn] + 1 != by_idx[new_turn + 1]
        or by_idx[native_pair[0]] > by_idx[new_turn]
        or by_idx[new_turn + 1] > by_idx[native_pair[1]]
    ):
        return None, "boundary_source_not_exact_once", {}

    baseline_bundle = classify_native(prefix, False)
    baseline = baseline_bundle.get("payload")
    if not isinstance(baseline, Mapping):
        return None, "native_baseline_unavailable", {}
    expected_anchor_ranges = [
        list(binding["anchor"]["native_pair_range"])
        for binding in prior_anchor_bindings
    ]
    actual_anchor_ranges = _verified_anchor_ranges(baseline)
    if actual_anchor_ranges != expected_anchor_ranges:
        return None, "verified_prior_anchors_not_applied", {
            "expected_verified_anchor_ranges": expected_anchor_ranges,
            "actual_verified_anchor_ranges": actual_anchor_ranges,
        }
    baseline_walks = _walks(baseline)
    native_pair_position = None
    for position, (left, right) in enumerate(zip(baseline_walks, baseline_walks[1:])):
        if _walk_range(left) == displaced and _walk_range(right) == (old_turn + 1, native_pair[1]):
            native_pair_position = position
            break
    if native_pair_position is None:
        return None, "native_pair_not_selected", {}
    native_left = baseline_walks[native_pair_position]
    native_right = baseline_walks[native_pair_position + 1]
    direction = str(native_left.get("direction") or "")
    if direction not in {"up", "down"} or str(native_right.get("direction") or "") == direction:
        return None, "native_pair_direction_invalid", {}

    candidates = _candidate_map(prefix, min_start_idx=native_pair[0])
    if earlier not in candidates or later not in candidates:
        return None, "proposed_candidate_missing", {}
    if (
        str(candidates[earlier].get("direction") or "") != direction
        or str(candidates[later].get("direction") or "") == direction
    ):
        return None, "proposed_candidate_direction_invalid", {}
    if later not in _completed_edges(baseline_bundle):
        return None, "later_not_completed_in_full_prefix", {}

    left_rows = prefix[by_idx[earlier[0]] : by_idx[earlier[1]] + 1]
    full_low = min(float(row["low"]) for row in left_rows)
    full_high = max(float(row["high"]) for row in left_rows)
    old_price = float(prefix[by_idx[old_turn]]["p2"])
    new_price = float(prefix[by_idx[new_turn]]["p2"])
    start_price = float(left_rows[0]["p1"])
    start_extreme = isclose(
        start_price, full_low if direction == "up" else full_high,
        abs_tol=EPSILON,
    )
    end_extreme = isclose(
        new_price, full_high if direction == "up" else full_low,
        abs_tol=EPSILON,
    )
    better = (
        new_price > old_price + EPSILON
        if direction == "up"
        else new_price < old_price - EPSILON
    )
    if not (start_extreme and end_extreme and better):
        return None, "earlier_full_envelope_extreme_invalid", {}

    standalone_rows = [
        row for row in prefix if int(row["idx"]) >= later[0]
    ]
    standalone_bundle = classify_native(standalone_rows, True)
    standalone = standalone_bundle.get("payload")
    if not isinstance(standalone, Mapping):
        return None, "standalone_replay_unavailable", {}
    standalone_facts = _standalone_later_facts(standalone, later)
    if standalone_facts is None:
        return None, "later_not_independently_completed", {}
    standalone_witness, standalone_unit = standalone_facts
    confirmation_witnesses = baseline_bundle.get("confirmation_witnesses")
    full_later_witness = (
        confirmation_witnesses.get(later)
        if isinstance(confirmation_witnesses, Mapping) else None
    )
    if not isinstance(full_later_witness, Mapping):
        return None, "later_full_prefix_witness_missing", {}
    later_confirmation_effective = max(
        int(full_later_witness.get("confirmation_effective_seg_idx") or 0),
        int(standalone_witness.get("confirmation_effective_seg_idx") or 0),
        later[1],
    )
    later_evidence_asof = max(
        int(full_later_witness.get("evidence_confirmation_asof_seg_idx") or 0),
        int(standalone_witness.get("evidence_confirmation_asof_seg_idx") or 0),
        later[1],
    )

    from . import l0_whole_priority as core
    from .internal_rebound_boundary import InternalReboundBoundaryGuard

    physical = core.normalize_source(prefix)
    confirmed = [row for row in physical if row.get("is_sure") is True]
    positions = {int(row["idx"]): position for position, row in enumerate(confirmed)}
    absorbed = InternalReboundBoundaryGuard(
        confirmed, physical_rows=physical,
    )._rebuild(
        positions[native_pair[0]], positions[new_turn], positions[native_pair[1]],
    )
    if absorbed is not None:
        return None, "boundary_still_absorbable", {"absorption": dict(absorbed)}

    # The certificate must name the same best option that the formal selector
    # would choose, not merely another legal cut.  Equal prices prefer the
    # earlier global turn, matching the user's "as early as possible" rule.
    ranked_options: list[tuple[tuple[float, int], int, float]] = []
    completed_edge_set = _completed_edges(baseline_bundle)
    for candidate_range, candidate in candidates.items():
        candidate_start, candidate_turn = candidate_range
        candidate_later = (candidate_turn + 1, native_pair[1])
        later_candidate = candidates.get(candidate_later)
        if (
            candidate_start != native_pair[0]
            or candidate_turn == old_turn
            or candidate_turn not in positions
            or candidate_later[0] not in positions
            or candidate_later[1] not in positions
            or later_candidate is None
            or str(candidate.get("direction") or "") != direction
            or str(later_candidate.get("direction") or "") == direction
            or str(candidate.get("strict_endpoint_extreme_level") or "")
            != "both_strict"
            or candidate_later not in completed_edge_set
            or not isinstance(confirmation_witnesses, Mapping)
            or not isinstance(
                confirmation_witnesses.get(candidate_later), Mapping
            )
        ):
            continue
        option_rows = prefix[
            positions[native_pair[0]] : positions[candidate_turn] + 1
        ]
        option_low = min(float(row["low"]) for row in option_rows)
        option_high = max(float(row["high"]) for row in option_rows)
        option_price = float(option_rows[-1]["p2"])
        option_start = float(option_rows[0]["p1"])
        if not (
            isclose(
                option_start,
                option_low if direction == "up" else option_high,
                abs_tol=EPSILON,
            )
            and isclose(
                option_price,
                option_high if direction == "up" else option_low,
                abs_tol=EPSILON,
            )
            and (
                option_price > old_price + EPSILON
                if direction == "up"
                else option_price < old_price - EPSILON
            )
        ):
            continue
        option_absorbed = InternalReboundBoundaryGuard(
            confirmed, physical_rows=physical,
        )._rebuild(
            positions[native_pair[0]],
            positions[candidate_turn],
            positions[native_pair[1]],
        )
        if option_absorbed is not None:
            continue
        if candidate_later == later:
            option_standalone = standalone
        else:
            option_standalone_rows = [
                row for row in prefix
                if int(row["idx"]) >= candidate_later[0]
            ]
            option_standalone_bundle = classify_native(
                option_standalone_rows, True
            )
            option_standalone = option_standalone_bundle.get("payload")
        if (
            not isinstance(option_standalone, Mapping)
            or _standalone_later_facts(
                option_standalone, candidate_later
            ) is None
        ):
            continue
        ranked_options.append((
            (
                option_price if direction == "up" else -option_price,
                -candidate_turn,
            ),
            candidate_turn,
            option_price,
        ))
    if not ranked_options:
        return None, "no_independently_qualified_ranked_boundary", {}
    selected_turn, selected_price = ranked_best_boundary(
        direction,
        [(turn, price) for _score, turn, price in ranked_options],
    )
    if selected_turn != new_turn or not isclose(
        selected_price, new_price, abs_tol=EPSILON
    ):
        return None, "declared_boundary_is_not_ranked_best", {
            "selected_turn": selected_turn,
            "selected_price": selected_price,
            "eligible_turns": [
                {"turn": turn, "price": price}
                for _score, turn, price in sorted(
                    ranked_options, key=lambda option: option[0], reverse=True
                )
            ],
        }

    confirmed_bsp_ranges = _protected_ranges(baseline)
    confirmed_bsp_overlap = _range_overlaps(native_pair, confirmed_bsp_ranges)
    external_overlap = (
        native_pair[0] <= int(frozen_through)
        or _range_overlaps(native_pair, external_protected_ranges)
    )
    if confirmed_bsp_overlap or external_overlap:
        return None, "boundary_overlaps_protection", {
            "confirmed_reverse_bsp_ranges": confirmed_bsp_ranges,
        }

    expected = {
        "schema": SCHEMA,
        "confirmation_channel": CHANNEL,
        "confirmation_effective_seg_idx": decision_asof,
        "boundary_decision_asof_seg_idx": decision_asof,
        "evidence_confirmation_asof_seg_idx": decision_asof,
        "decision_asof_seg_idx": decision_asof,
        "earlier_range": list(earlier),
        "displaced_native_range": list(displaced),
        "later_range": list(later),
        "native_pair_range": list(native_pair),
        "new_turn": new_turn,
        "old_turn": old_turn,
        "direction": direction,
        "old_price": old_price,
        "new_price": new_price,
        "full_envelope": {
            "low": full_low,
            "high": full_high,
            "start_is_directional_extreme": True,
            "end_is_directional_extreme": True,
        },
        "reverse_structure_range": list(later),
        "source_frontier": {
            "last_confirmed_seg_idx": decision_asof,
            "decision_asof_seg_idx": decision_asof,
            "evidence_confirmation_asof_seg_idx": decision_asof,
        },
        "later_completion": {
            "full_prefix_completed_edge": True,
            "standalone_selected": True,
            "full_prefix_witness": deepcopy(dict(full_later_witness)),
            "standalone_witness": deepcopy(dict(standalone_witness)),
            "completion_evidence": standalone_unit.get("completion_evidence"),
            "later_confirmation_effective_seg_idx": (
                later_confirmation_effective
            ),
            "later_evidence_confirmation_asof_seg_idx": later_evidence_asof,
        },
        "anti_absorption": {"rebuilt": True, "absorbable": False},
        "protection": {
            "frozen_or_protected_overlap": False,
            "confirmed_reverse_bsp_overlap": False,
        },
        "source_ranges_exact_once": True,
    }
    evidence = {
        "decision_prefix_range": [
            int(prefix[0]["idx"]), int(prefix[-1]["idx"]),
        ],
        "native_pair_selected": True,
        "proposed_candidates_present": True,
        "later_full_prefix_completed_edge": True,
        "later_standalone_selected": True,
        "anti_absorption_rebuilt": True,
        "ranked_best_boundary_rebuilt": True,
        "eligible_ranked_boundary_count": len(ranked_options),
        "confirmed_reverse_bsp_ranges": confirmed_bsp_ranges,
        "verified_prior_anchors": deepcopy(prior_anchor_bindings),
        "verified_prior_anchor_ranges": expected_anchor_ranges,
    }
    return expected, "pass", evidence


def audit_earlier_extreme_completion(
    unit: Mapping[str, Any],
    source: Sequence[Mapping[str, Any]],
    *,
    classify_native: NativeClassifier,
    external_protected_ranges: Sequence[Sequence[int]] = (),
    frozen_through: int = 0,
    verified_prior_anchors: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Return an exact independent audit record for one completed V70 unit."""
    declared = unit.get("completion_confirmation_witness")
    if not isinstance(declared, Mapping):
        return {
            "required": True,
            "passed": False,
            "reason": "completion_witness_missing",
            "declared_witness": None,
            "recomputed_witness": None,
            "evidence": {},
        }
    try:
        recomputed, reason, evidence = _expected_witness(
            unit, source, declared,
            classify_native=classify_native,
            external_protected_ranges=external_protected_ranges,
            frozen_through=frozen_through,
            verified_prior_anchors=verified_prior_anchors,
        )
    except (KeyError, TypeError, ValueError, IndexError, RuntimeError):
        recomputed, reason, evidence = None, "source_replay_failed", {}
    declared_dict = deepcopy(dict(declared))
    exact = recomputed is not None and declared_dict == recomputed
    completion_matches = str(unit.get("completion_evidence") or "") == CHANNEL
    confirming_matches = bool(
        recomputed is not None
        and int(unit.get("completion_confirming_seg_idx") or -1)
        == int(recomputed["confirmation_effective_seg_idx"])
    )
    return {
        "required": True,
        "passed": bool(exact and completion_matches and confirming_matches),
        "reason": (
            "pass" if exact and completion_matches and confirming_matches
            else "declared_witness_differs_from_source_replay"
            if recomputed is not None
            else reason
        ),
        "declared_witness": declared_dict,
        "recomputed_witness": recomputed,
        "completion_evidence_matches": completion_matches,
        "completion_confirming_seg_idx_matches": confirming_matches,
        "evidence": evidence,
    }


def witness_dependency_ranges(witness: Mapping[str, Any]) -> list[list[int]]:
    """Return the V70 current-level ranges that a frozen cut depends on."""
    ranges = []
    for name in (
        "earlier_range", "displaced_native_range", "later_range",
        "native_pair_range",
    ):
        value = _closed_range(witness.get(name))
        if value is None:
            raise RuntimeError("pending_only_frozen_dependency_range_invalid")
        ranges.append(list(value))
    frontier = witness.get("source_frontier")
    if not isinstance(frontier, Mapping):
        raise RuntimeError("pending_only_frozen_dependency_frontier_missing")
    try:
        asof = int(frontier["decision_asof_seg_idx"])
        evidence_asof = int(frontier["evidence_confirmation_asof_seg_idx"])
        confirmed = int(frontier["last_confirmed_seg_idx"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("pending_only_frozen_dependency_frontier_missing") from None
    if asof != evidence_asof or asof != confirmed:
        raise RuntimeError("pending_only_frozen_dependency_frontier_invalid")
    pair = _closed_range(witness.get("native_pair_range"))
    assert pair is not None
    ranges.append([pair[0], asof])
    return ranges

