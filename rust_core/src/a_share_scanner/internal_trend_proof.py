"""Strict first-buy proof inside one authoritative native L0 parent segment."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from chan_bsp.macd import strict_segment_macd_divergence
from chan_bsp.outer_intervals import (
    center_range_violations,
    complete_outer_intervals,
    interval_macd_metrics,
    interval_span,
    role_centers,
)
from chan_recursive_engine._release import EXPECTED_RULE_VERSION
from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION,
    build_candidates,
    normalize_source,
)
from chan_recursive_engine.production_api import canonical_revision
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx


PROOF_RULE = "parent_bound_native_internal_trend_v1"
PROOF_SCHEMA = "a_share_l0_internal_trend_proof_v1"
FRONT_PROOF_RULE = "parent_bound_native_internal_trend_current_front_v1"
FRONT_PROOF_SCHEMA = "a_share_l0_internal_trend_front_proof_v1"


def _stable_front_center(center: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: center.get(key) for key in (
            "center_id", "core_segment_indices", "segment_indices",
            "core_relative_offsets", "member_relative_offsets",
            "zd", "zg", "dd", "gg",
        )
    }


def _stable_front_interval(interval: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: interval.get(key) for key in (
            "direction", "t1", "t2", "p1", "p2", "low", "high",
            "source_atomic_segment_indices",
        )
    }


def _stable_front_role(role: Mapping[str, Any]) -> dict[str, Any]:
    selection = role.get("candidate_selection") or {}
    return {
        "valid": role.get("valid"),
        "direction": role.get("direction") or role.get("walk_direction"),
        "segment_count": role.get("segment_count"),
        "segment_roles": role.get("segment_roles"),
        "centers": [
            _stable_front_center(center) for center in role.get("centers") or []
        ],
        "connector_relative_offsets": role.get("connector_relative_offsets"),
        "leave_relative_offsets": role.get("leave_relative_offsets"),
        "protected_structure_violations": role.get("protected_structure_violations") or [],
        "hard_structure_violations": role.get("hard_structure_violations") or [],
        "candidate_selection": {
            key: selection.get(key) for key in (
                "selected_interpretation_hard_clean", "entry_relative_offsets",
                "selected_core_relative_offsets", "selected_center_count",
            )
        },
    }


def internal_front_stable_proof_payload(proof: Mapping[str, Any]) -> dict[str, Any]:
    """Return the complete integrity payload, excluding only its own digest."""
    return {key: value for key, value in proof.items() if key != "proof_revision"}


def internal_front_proof_revision(proof: Mapping[str, Any]) -> str:
    return canonical_revision(internal_front_stable_proof_payload(proof))


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").lower()
    if value in {"up", "down"}:
        return value
    return "up" if float(row["p2"]) > float(row["p1"]) else "down"


def _same_price(left: Any, right: Any) -> bool:
    try:
        return math.isfinite(float(left)) and math.isfinite(float(right)) and math.isclose(
            float(left), float(right), rel_tol=0, abs_tol=1e-8)
    except (TypeError, ValueError):
        return False


def _same_geometry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return (
        all(parse_datetime(left.get(key)) == parse_datetime(right.get(key)) is not None
            for key in ("t1", "t2"))
        and all(_same_price(left.get(key), right.get(key)) for key in ("p1", "p2"))
        and _direction(left) == _direction(right)
    )


def _front_interval_verified(
    interval: Mapping[str, Any], *, direction: str,
) -> bool:
    try:
        t1 = parse_datetime(interval.get("t1"))
        t2 = parse_datetime(interval.get("t2"))
        p1 = float(interval["p1"])
        p2 = float(interval["p2"])
        low = float(interval["low"])
        high = float(interval["high"])
        sources = [int(value) for value in interval.get(
            "source_atomic_segment_indices") or []]
        return (
            interval.get("direction") == direction
            and t1 is not None and t2 is not None and t1 < t2
            and math.isfinite(p1) and math.isfinite(p2)
            and math.isfinite(low) and math.isfinite(high) and low <= high
            and ((direction == "down" and p2 < p1)
                 or (direction == "up" and p2 > p1))
            and bool(sources) and sources == sorted(set(sources))
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _internal_front_structure_verified(
    proof: Mapping[str, Any], *, expected_direction: str | None,
    allow_single_center: bool, pending_fractal: bool,
) -> bool:
    """Recheck every structural field shared by confirmed and pending fronts."""
    try:
        direction = str(proof.get("direction") or "").lower()
        if expected_direction is not None and direction != expected_direction:
            return False
        if direction not in {"up", "down"}:
            return False
        positions = [int(value) for value in proof.get(
            "local_native_stroke_positions") or []]
        members = [int(value) for value in proof.get(
            "native_constituent_stroke_indices") or []]
        if (len(positions) < 5 or len(positions) % 2 == 0
                or positions != list(range(1, len(positions) + 1))
                or len(members) != len(positions)
                or members != sorted(set(members))):
            return False
        centers = list(proof.get("centers") or [])
        single_center = proof.get("comparison_mode") == "single_center_consolidation"
        if single_center and (not allow_single_center or len(centers) != 1):
            return False
        if not single_center:
            if len(centers) < 2:
                return False
            previous, current = centers[-2:]
            separated = (
                float(current["zd"]) < float(previous["zd"])
                and float(current["zg"]) < float(previous["zg"])
                if direction == "down"
                else float(current["zd"]) > float(previous["zd"])
                and float(current["zg"]) > float(previous["zg"])
            )
            if not separated:
                return False
        complete_a = proof.get("complete_A") or {}
        complete_c = proof.get("complete_C") or {}
        endpoint = proof.get("endpoint") or {}
        if (not _front_interval_verified(complete_a, direction=direction)
                or not _front_interval_verified(complete_c, direction=direction)
                or parse_datetime(complete_a.get("t2")) >= parse_datetime(complete_c.get("t1"))
                or parse_datetime(complete_c.get("t2")) != parse_datetime(endpoint.get("time"))
                or not _same_price(complete_c.get("p2"), endpoint.get("price"))):
            return False
        macd = proof.get("complete_A_C_macd") or {}
        if (macd.get("available") is not True
                or macd.get("strict_macd_divergence") is not True
                or proof.get("macd_method") != "strict_segment_macd_divergence"
                or not proof.get("macd_revision")):
            return False
        role = proof.get("role_evidence") or {}
        selection = role.get("candidate_selection") or {}
        if single_center:
            member_ids = [int(value) for value in centers[0].get("segment_indices") or []]
            a_ids = [int(value) for value in complete_a.get("source_atomic_segment_indices") or []]
            c_ids = [int(value) for value in complete_c.get("source_atomic_segment_indices") or []]
            roles = list(role.get("segment_roles") or [])
            if (not member_ids or len(member_ids) < 3 or len(member_ids) >= 9
                    or member_ids != list(range(member_ids[0], member_ids[-1] + 1))
                    or a_ids != list(range(1, member_ids[0]))
                    or c_ids != list(range(member_ids[-1] + 1, len(positions) + 1))
                    or len(a_ids) % 2 != 1 or len(c_ids) % 2 != 1
                    or len(roles) != len(positions)
                    or list(selection.get("entry_relative_offsets") or [])
                       != [idx - 1 for idx in a_ids]
                    or any(roles[idx - 1].get("role") != "connector" for idx in a_ids)
                    or any(roles[idx - 1].get("role") != "leave" for idx in c_ids)
                    or any(roles[idx - 1].get("role") not in {"center_member", "center_extension"}
                           for idx in member_ids)):
                return False
        reasons_invalid = (
            proof.get("reasons") != ["internal_front_terminal_fractal_missing"]
            if pending_fractal else bool(proof.get("reasons"))
        )
        if (reasons_invalid
                or proof.get("center_range_violations")
                or proof.get("hard_structure_violations")
                or proof.get("protected_structure_violations")
                or role.get("valid") is not True
                or role.get("protected_structure_violations")
                or role.get("hard_structure_violations")
                or selection.get("selected_interpretation_hard_clean") is not True):
            return False
        candidate = proof.get("full_front_candidate") or {}
        if (list(candidate.get("segment_indices") or []) != positions
                or candidate.get("hard_structure_violations")
                or candidate.get("protected_structure_violations")
                or candidate.get("third_bsp_boundary_violations")
                or candidate.get("third_bsp_return_violations")
                or candidate.get("third_bsp_return_events")):
            return False
        fractal = proof.get("endpoint_fractal") or {}
        expected_fractal = "bottom" if direction == "down" else "top"
        if pending_fractal:
            if (fractal.get("confirmed") is not False
                    or fractal.get("type") != expected_fractal
                    or fractal.get("fractal_idx") is not None
                    or fractal.get("formed_at_bar_idx") is not None
                    or fractal.get("right_raw_end_bar_idx") is not None
                    or fractal.get("formed_at_time") is not None
                    or fractal.get("evidence_time") is not None
                    or int(fractal["middle_raw_end_bar_idx"])
                       != int(proof["native_parent_end_bar_idx"])):
                return False
        elif (fractal.get("confirmed") is not True
              or fractal.get("type") != expected_fractal
              or int(fractal["formed_at_bar_idx"]) != int(
                  fractal["right_raw_end_bar_idx"])
              or parse_datetime(fractal.get("evidence_time")) is None):
            return False
        return (
            proof.get("schema_version") == FRONT_PROOF_SCHEMA
            and proof.get("rule") == FRONT_PROOF_RULE
            and proof.get("proof_revision") == internal_front_proof_revision(proof)
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def internal_front_proof_verified(
    proof: Mapping[str, Any], *, expected_direction: str | None = None,
    allow_single_center: bool = False,
) -> bool:
    """Recheck a formal-ready front with its confirmed endpoint fractal."""
    return (
        proof.get("verified") is True
        and proof.get("qualified") is True
        and proof.get("preconfirmation_verified") is not True
        and _internal_front_structure_verified(
            proof,
            expected_direction=expected_direction,
            allow_single_center=allow_single_center,
            pending_fractal=False,
        )
    )


def internal_front_preconfirmation_verified(
    proof: Mapping[str, Any], *, expected_direction: str | None = None,
    allow_single_center: bool = False,
) -> bool:
    """Verify a watch-only front whose sole missing fact is its endpoint fractal."""
    return (
        proof.get("verified") is False
        and proof.get("qualified") is False
        and proof.get("preconfirmation_verified") is True
        and proof.get("status") == "PENDING_ENDPOINT_FRACTAL"
        and _internal_front_structure_verified(
            proof,
            expected_direction=expected_direction,
            allow_single_center=allow_single_center,
            pending_fractal=True,
        )
    )


def _without_local_root_aliases(value: Any) -> Any:
    """Do not serialize local stroke positions as external L0 root identities."""
    if isinstance(value, Mapping):
        return {
            key: _without_local_root_aliases(item)
            for key, item in value.items()
            if key != "source_root_l0_segment_indices"
        }
    if isinstance(value, list):
        return [_without_local_root_aliases(item) for item in value]
    return value


def _report_payload(bundle: Mapping[str, Any]) -> Mapping[str, Any]:
    return next(
        (
            row.get("payload") or {}
            for row in (bundle.get("analysis_report") or {}).get("levels") or []
            if row.get("level") == "L0"
        ),
        {},
    )


def _reject(proof: dict[str, Any], reason: str, *, divergent: bool = False) -> dict[str, Any]:
    proof["qualified"] = False
    proof["status"] = "NOT_DIVERGENT" if divergent else "INSUFFICIENT_EVIDENCE"
    proof["reasons"] = [reason]
    proof["proof_revision"] = canonical_revision(
        {key: proof.get(key) for key in (
            "schema_version", "rule", "qualified", "status", "reasons",
            "coordinate_system", "external_critical_root_l0_segment_indices",
        )}
    )
    return proof


def verify_parent_bound_internal_trend(
    *,
    event: Mapping[str, Any],
    source_atoms: Sequence[Mapping[str, Any]],
    rust_payload: Mapping[str, Any] | None,
    klines: Sequence[Mapping[str, Any]],
    authoritative_bundle: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Prove a complete down trend and A/C divergence inside one native parent.

    The existing native strokes are interpreted only inside their already-bound
    parent.  Their local positions satisfy shared V40 structural contracts, but
    are never projected as external root-L0 identities.
    """
    proof: dict[str, Any] = {
        "schema_version": PROOF_SCHEMA,
        "rule": PROOF_RULE,
        "qualified": False,
        "status": "INSUFFICIENT_EVIDENCE",
        "reasons": [],
        "basis": "one_authoritative_native_parent_complete_internal_A_C_divergence",
        "coordinate_system": "parent_bound_native_stroke_positions",
        "external_critical_root_l0_segment_indices": [],
        "strict_lower_level_trend_claimed": False,
        "strict_internal_structure_verified": False,
        "first_discovered_at": None,
        "knowledge_time_basis": "current_closed_prefix_not_historical_first_discovery",
    }
    if not isinstance(authoritative_bundle, Mapping) or not authoritative_bundle:
        return _reject(proof, "internal_authoritative_bundle_missing")
    payload = rust_payload or {}
    terminal = payload.get("terminal_source") or {}
    try:
        report = _report_payload(authoritative_bundle)
        if (
            report.get("rule_version") != RULE_VERSION
            or RULE_VERSION != EXPECTED_RULE_VERSION
        ):
            return _reject(proof, "internal_authoritative_bundle_rule_mismatch")
        if not klines or parse_datetime(terminal.get("as_of_bar_time")) != parse_datetime(klines[-1].get("time")):
            return _reject(proof, "internal_source_snapshot_mismatch")
        roots = [int(value) for value in (event.get("critical_leg") or {}).get(
            "root_l0_segment_indices") or []]
        proof["external_critical_root_l0_segment_indices"] = roots
        if len(roots) != 1 or roots != sorted(set(roots)):
            return _reject(proof, "internal_critical_root_mapping_invalid")
        root = roots[0]
        raw_segments = payload.get("segments") or []
        if root < 1 or root > len(raw_segments):
            return _reject(proof, "internal_critical_root_mapping_missing")
        raw = raw_segments[root - 1]
        supplied_atoms = [
            atom for atom in source_atoms
            if list(atom.get("source_root_l0_segment_indices") or []) == [root]
        ]
        report_atoms = [
            atom for atom in report.get("segments") or []
            if list(atom.get("source_root_l0_segment_indices") or []) == [root]
        ]
        if (
            len(supplied_atoms) != 1
            or len(report_atoms) != 1
            or not _same_geometry(raw, supplied_atoms[0])
            or not _same_geometry(raw, report_atoms[0])
            or int(supplied_atoms[0].get("idx", -1)) != int(report_atoms[0].get("idx", -2))
        ):
            return _reject(proof, "internal_authoritative_root_identity_mismatch")
        native_matches = [
            row for row in terminal.get("segments") or []
            if _same_geometry(row, raw)
            and row.get("begin_bar_idx") == raw.get("begin_idx")
            and row.get("end_bar_idx") == raw.get("end_idx")
        ]
        if len(native_matches) != 1:
            return _reject(proof, "internal_native_segment_binding_not_unique")
        native = native_matches[0]
        if (
            _direction(native) != "down"
            or parse_datetime(native.get("t2")) != parse_datetime(event.get("event_time"))
            or not _same_price(native.get("p2"), event.get("event_price"))
        ):
            return _reject(proof, "internal_event_terminal_endpoint_mismatch")
        if (
            raw.get("is_sure") is not True
            or native.get("is_sure") is not True
            or (native.get("termination") or {}).get("all_constituent_strokes_sure") is not True
        ):
            return _reject(proof, "internal_native_segment_unconfirmed")
        member_ids = [int(value) for value in native.get("constituent_stroke_indices") or []]
        if len(member_ids) < 3 or member_ids != list(range(member_ids[0], member_ids[-1] + 1)):
            return _reject(proof, "internal_stroke_members_not_contiguous")
        strokes = terminal.get("strokes") or []
        by_native_id = {int(row["idx"]): row for row in strokes}
        if len(by_native_id) != len(strokes) or any(idx not in by_native_id for idx in member_ids):
            return _reject(proof, "internal_stroke_identity_missing_or_duplicate")
        chain = [by_native_id[idx] for idx in member_ids]
        local_rows = []
        for position, stroke in enumerate(chain, 1):
            if stroke.get("is_sure") is not True or stroke.get("is_virtual") is not False:
                return _reject(proof, "internal_stroke_unconfirmed_or_virtual")
            start, end = int(stroke["begin_bar_idx"]), int(stroke["end_bar_idx"])
            if not 0 <= start < end < len(klines):
                return _reject(proof, "internal_stroke_bar_range_invalid")
            if (
                parse_datetime(stroke.get("t1")) != parse_datetime(klines[start].get("time"))
                or parse_datetime(stroke.get("t2")) != parse_datetime(klines[end].get("time"))
            ):
                return _reject(proof, "internal_stroke_bar_time_mismatch")
            expected_p1 = klines[start]["high" if _direction(stroke) == "down" else "low"]
            expected_p2 = klines[end]["low" if _direction(stroke) == "down" else "high"]
            if not (_same_price(stroke.get("p1"), expected_p1) and _same_price(stroke.get("p2"), expected_p2)):
                return _reject(proof, "internal_stroke_bar_price_mismatch")
            local_rows.append({
                **dict(stroke),
                "idx": position,
                "native_stroke_idx": int(stroke["idx"]),
                "low": min(float(stroke["p1"]), float(stroke["p2"])),
                "high": max(float(stroke["p1"]), float(stroke["p2"])),
                # Required only by shared exact-once interval helpers. These
                # are local positions and are removed from serialized proof.
                "source_root_l0_segment_indices": [position],
            })
        for left, right in zip(chain, chain[1:]):
            if (
                left["end_bar_idx"] != right["begin_bar_idx"]
                or parse_datetime(left.get("t2")) != parse_datetime(right.get("t1"))
                or not _same_price(left.get("p2"), right.get("p1"))
                or _direction(left) == _direction(right)
            ):
                return _reject(proof, "internal_stroke_chain_gap")
        if (
            chain[0]["begin_bar_idx"] != native["begin_bar_idx"]
            or chain[-1]["end_bar_idx"] != native["end_bar_idx"]
            or not _same_geometry(
                {"t1": chain[0]["t1"], "t2": chain[-1]["t2"],
                 "p1": chain[0]["p1"], "p2": chain[-1]["p2"], "direction": "down"},
                native,
            )
        ):
            return _reject(proof, "internal_stroke_segment_endpoint_mismatch")
        fractals = [
            row for row in terminal.get("fractals") or []
            if row.get("idx") == chain[-1].get("end_klc_idx")
            and row.get("type") == "bottom"
            and row.get("confirmed") is True
        ]
        if len(fractals) != 1:
            return _reject(proof, "internal_terminal_bottom_fractal_missing")
        fractal = fractals[0]
        formed_idx = int(fractal["formed_at_bar_idx"])
        if (
            not int(chain[-1]["end_bar_idx"]) < formed_idx < len(klines)
            or formed_idx != (fractal.get("right") or {}).get("raw_end_bar_idx")
            or not _same_price((fractal.get("middle") or {}).get("low"), chain[-1]["p2"])
        ):
            return _reject(proof, "internal_terminal_fractal_bar_binding_invalid")
        prior_down_endpoints = [
            float(row["p2"]) for row in chain[:-1] if _direction(row) == "down"
        ]
        if not prior_down_endpoints or float(chain[-1]["p2"]) >= min(prior_down_endpoints):
            return _reject(proof, "internal_terminal_stroke_not_new_low", divergent=True)

        normalized = normalize_source(local_rows)
        context = L0ThirdBspContext(normalized)
        candidates, diagnostics = build_candidates(
            normalized,
            endpoint_policy="legacy_compatible",
            use_nine_shortcut=True,
            third_bsp_context=context,
            apply_third_bsp_gate=True,
            _start_offsets=[0],
            _end_limits={0: len(normalized) - 1},
            _apply_reverse_origin_gate=True,
        )
        expected_positions = list(range(1, len(normalized) + 1))
        full = [
            candidate for candidate in candidates.get(0, [])
            if list(candidate.get("segment_indices") or []) == expected_positions
        ]
        proof["v40_candidate_diagnostics"] = _without_local_root_aliases(diagnostics)
        if len(full) != 1:
            return _reject(proof, "internal_full_parent_v40_candidate_rejected", divergent=True)
        role_payload = context.select_role_interpretation(
            normalized,
            apply_bsp_gate=True,
            preserve_non_extreme_front_members=True,
        )
        if role_payload.get("valid") is not True or role_payload.get("protected_structure_violations"):
            return _reject(proof, "internal_full_parent_role_not_hard_clean", divergent=True)
        unit = {
            "segment_indices": expected_positions,
            "l0_whole_priority_role_facts": role_payload,
        }
        atoms = {int(row["idx"]): row for row in normalized}
        centers = role_centers(unit)
        violations = center_range_violations(centers, atoms)
        if violations:
            proof["center_range_violations"] = violations
            return _reject(proof, "internal_center_dd_gg_overlap", divergent=True)
        if len(centers) < 2:
            return _reject(proof, "internal_two_separated_centers_missing", divergent=True)
        previous, current = centers[-2:]
        if not (
            float(current["zd"]) < float(previous["zd"])
            and float(current["zg"]) < float(previous["zg"])
        ):
            return _reject(proof, "internal_centers_not_down_direction_separated", divergent=True)
        entry_rows, exit_rows = complete_outer_intervals(
            previous, current, atoms, direction="down")
        entry_span = interval_span(entry_rows, direction="down")
        exit_span = interval_span(exit_rows, direction="down")
        if (
            any(row.get("is_sure") is not True for row in (*entry_rows, *exit_rows))
            or int(exit_rows[-1]["idx"]) != len(normalized)
            or parse_datetime(exit_span.get("t2")) != parse_datetime(native.get("t2"))
            or not _same_price(exit_span.get("p2"), native.get("p2"))
        ):
            return _reject(proof, "internal_complete_A_C_terminal_binding_invalid")
        if float(exit_span["low"]) >= float(entry_span["low"]):
            return _reject(proof, "internal_complete_C_not_new_low_vs_A", divergent=True)
        metrics = build_segment_macd_metrics_by_idx(segments=normalized, klines=klines)
        revisions = {str(value.get("macd_revision") or "") for value in metrics.values()}
        if len(revisions) != 1 or not next(iter(revisions), ""):
            return _reject(proof, "internal_complete_A_C_macd_binding_invalid")
        macd_revision = next(iter(revisions))
        entry_metric = interval_macd_metrics(
            entry_rows, metrics, direction="down", revision=macd_revision)
        exit_metric = interval_macd_metrics(
            exit_rows, metrics, direction="down", revision=macd_revision)
        macd = strict_segment_macd_divergence(entry_metric, exit_metric, direction="down")
        if macd.get("available") is not True:
            return _reject(proof, "internal_complete_A_C_macd_unavailable")
        if macd.get("strict_macd_divergence") is not True:
            proof["complete_A_C_macd"] = macd
            return _reject(proof, "internal_complete_A_C_not_divergent", divergent=True)

        proof.update(
            strict_lower_level_trend_claimed=True,
            strict_internal_structure_verified=True,
            external_critical_root_l0_segment_indices=[root],
            native_parent_segment_idx=int(native["idx"]),
            native_constituent_stroke_indices=member_ids,
            local_native_stroke_positions=expected_positions,
            local_position_to_native_stroke_idx={
                str(position): native_id
                for position, native_id in enumerate(member_ids, 1)
            },
            centers=_without_local_root_aliases(centers),
            complete_A=_without_local_root_aliases(entry_span),
            complete_C=_without_local_root_aliases(exit_span),
            complete_A_local_positions=[int(row["idx"]) for row in entry_rows],
            complete_C_local_positions=[int(row["idx"]) for row in exit_rows],
            complete_A_C_macd=macd,
            macd_revision=macd_revision,
            role_evidence=_without_local_root_aliases(role_payload),
            full_parent_candidate=_without_local_root_aliases(full[0]),
            endpoint_fractal_evidence_time=str(
                klines[formed_idx].get("closed_at") or klines[formed_idx].get("time")),
            observed_at=str(klines[-1].get("closed_at") or klines[-1].get("time")),
        )

        # Lazy import: native_end imports internal_divergence for geometry helpers.
        from .native_end import verify_native_segment_end
        native_end = verify_native_segment_end(
            endpoint=event,
            bundle=authoritative_bundle,
            rust_payload=payload,
            rows=klines,
        )
        if native_end.get("confirmed") is not True:
            proof["native_end"] = native_end
            return _reject(proof, "internal_native_feature_end_not_confirmed")
        proof.update(
            qualified=True,
            status="VERIFIED_INTERNAL_TREND_DIVERGENCE",
            reasons=[],
            native_end=native_end,
        )
        proof["proof_revision"] = canonical_revision({
            key: proof.get(key) for key in (
                "schema_version", "rule", "qualified", "status",
                "external_critical_root_l0_segment_indices",
                "native_parent_segment_idx", "native_constituent_stroke_indices",
                "complete_A_local_positions", "complete_C_local_positions",
                "complete_A_C_macd", "native_end",
            )
        })
        return proof
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return _reject(proof, "internal_source_contract_invalid")


def verify_parent_bound_internal_front(
    *,
    direction: str,
    root_l0_segment_index: int,
    source_atom: Mapping[str, Any],
    rust_payload: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]],
    allow_single_center: bool = False,
    allow_pending_fractal: bool = False,
) -> dict[str, Any]:
    """Prove a complete internal trend at the current closed-bar frontier.

    This is the prospective counterpart of :func:`verify_parent_bound_internal_trend`.
    It consumes the same V40 candidate/role gates and the full A/C intervals,
    while allowing only the terminal C stroke and its native parent segment to
    remain active.  No ``is_sure`` field is rewritten.
    """
    normalized_direction = str(direction).lower()
    proof: dict[str, Any] = {
        "schema_version": FRONT_PROOF_SCHEMA,
        "rule": FRONT_PROOF_RULE,
        "verified": False,
        "qualified": False,
        "direction": normalized_direction,
        "status": "INSUFFICIENT_EVIDENCE",
        "reasons": [],
        "movement_complete_required": False,
        "formal_completion": False,
        "active_terminal_allowed": True,
        "source_is_sure_rewritten": False,
        "root_l0_segment_index": int(root_l0_segment_index),
    }

    def reject(reason: str, *, divergent: bool = False) -> dict[str, Any]:
        proof["status"] = "NOT_DIVERGENT" if divergent else "INSUFFICIENT_EVIDENCE"
        proof["reasons"] = [reason]
        proof["proof_revision"] = canonical_revision({
            key: proof.get(key) for key in (
                "schema_version", "rule", "verified", "qualified", "direction",
                "status", "reasons", "root_l0_segment_index",
            )
        })
        return proof

    try:
        if normalized_direction not in {"up", "down"}:
            return reject("internal_front_direction_invalid")
        if not klines:
            return reject("internal_front_klines_missing")
        terminal = rust_payload.get("terminal_source") or {}
        if parse_datetime(terminal.get("as_of_bar_time")) != parse_datetime(klines[-1].get("time")):
            return reject("internal_front_source_snapshot_mismatch")
        raw_segments = rust_payload.get("segments") or []
        root = int(root_l0_segment_index)
        if not 0 < root <= len(raw_segments):
            return reject("internal_front_root_mapping_missing")
        raw = raw_segments[root - 1]
        if (list(source_atom.get("source_root_l0_segment_indices") or []) != [root]
                or not _same_geometry(source_atom, raw)):
            return reject("internal_front_authoritative_root_identity_mismatch")
        native_matches = [
            row for row in terminal.get("segments") or []
            if _same_geometry(row, raw)
            and row.get("begin_bar_idx") == raw.get("begin_idx")
            and row.get("end_bar_idx") == raw.get("end_idx")
        ]
        if len(native_matches) != 1:
            return reject("internal_front_native_segment_binding_not_unique")
        native = native_matches[0]
        if _direction(native) != normalized_direction:
            return reject("internal_front_native_direction_mismatch")

        member_ids = [int(value) for value in native.get("constituent_stroke_indices") or []]
        if len(member_ids) < 5 or member_ids != list(range(member_ids[0], member_ids[-1] + 1)):
            return reject("internal_front_stroke_members_not_contiguous")
        strokes = terminal.get("strokes") or []
        by_native_id = {int(row["idx"]): row for row in strokes}
        if len(by_native_id) != len(strokes) or any(idx not in by_native_id for idx in member_ids):
            return reject("internal_front_stroke_identity_missing_or_duplicate")
        chain = [by_native_id[idx] for idx in member_ids]
        local_rows: list[dict[str, Any]] = []
        for position, stroke in enumerate(chain, 1):
            if stroke.get("is_virtual") is not False:
                return reject("internal_front_virtual_stroke")
            if position < len(chain) and stroke.get("is_sure") is not True:
                return reject("internal_front_upstream_stroke_unconfirmed")
            if position == len(chain) and stroke.get("is_sure") not in {True, False}:
                return reject("internal_front_terminal_stroke_state_invalid")
            start, end = int(stroke["begin_bar_idx"]), int(stroke["end_bar_idx"])
            if not 0 <= start < end < len(klines):
                return reject("internal_front_stroke_bar_range_invalid")
            if (parse_datetime(stroke.get("t1")) != parse_datetime(klines[start].get("time"))
                    or parse_datetime(stroke.get("t2")) != parse_datetime(klines[end].get("time"))):
                return reject("internal_front_stroke_bar_time_mismatch")
            expected_p1 = klines[start]["high" if _direction(stroke) == "down" else "low"]
            expected_p2 = klines[end]["low" if _direction(stroke) == "down" else "high"]
            if not (_same_price(stroke.get("p1"), expected_p1)
                    and _same_price(stroke.get("p2"), expected_p2)):
                return reject("internal_front_stroke_bar_price_mismatch")
            local_rows.append({
                **dict(stroke),
                "idx": position,
                "native_stroke_idx": int(stroke["idx"]),
                "low": min(float(stroke["p1"]), float(stroke["p2"])),
                "high": max(float(stroke["p1"]), float(stroke["p2"])),
                "source_root_l0_segment_indices": [position],
            })
        for left, right in zip(chain, chain[1:]):
            if (left["end_bar_idx"] != right["begin_bar_idx"]
                    or parse_datetime(left.get("t2")) != parse_datetime(right.get("t1"))
                    or not _same_price(left.get("p2"), right.get("p1"))
                    or _direction(left) == _direction(right)):
                return reject("internal_front_stroke_chain_gap")
        if (chain[0]["begin_bar_idx"] != native["begin_bar_idx"]
                or chain[-1]["end_bar_idx"] != native["end_bar_idx"]
                or not _same_geometry({
                    "t1": chain[0]["t1"], "t2": chain[-1]["t2"],
                    "p1": chain[0]["p1"], "p2": chain[-1]["p2"],
                    "direction": normalized_direction,
                }, native)):
            return reject("internal_front_stroke_segment_endpoint_mismatch")

        expected_fractal_type = "bottom" if normalized_direction == "down" else "top"
        endpoint_key = "low" if normalized_direction == "down" else "high"
        fractals = [
            row for row in terminal.get("fractals") or []
            if row.get("idx") == chain[-1].get("end_klc_idx")
            and str(row.get("type") or "").lower() == expected_fractal_type
            and row.get("confirmed") is True
        ]
        pending_fractal = len(fractals) == 0
        if len(fractals) != 1 and not (pending_fractal and allow_pending_fractal):
            return reject("internal_front_terminal_fractal_missing")
        fractal: Mapping[str, Any] | None = None
        formed_idx: int | None = None
        right_idx: int | None = None
        if not pending_fractal:
            fractal = fractals[0]
            formed_idx = int(fractal["formed_at_bar_idx"])
            right_idx = int((fractal.get("right") or {})["raw_end_bar_idx"])
            middle = fractal.get("middle") or {}
            if (not int(chain[-1]["end_bar_idx"]) < formed_idx < len(klines)
                    or formed_idx != right_idx
                    or not _same_price(middle.get(endpoint_key), chain[-1]["p2"])):
                return reject("internal_front_terminal_fractal_bar_binding_invalid")
        same_direction_endpoints = [
            float(row["p2"]) for row in chain[:-1]
            if _direction(row) == normalized_direction
        ]
        if not same_direction_endpoints:
            return reject("internal_front_prior_directional_endpoint_missing")
        terminal_price = float(chain[-1]["p2"])
        if ((normalized_direction == "down" and terminal_price >= min(same_direction_endpoints))
                or (normalized_direction == "up" and terminal_price <= max(same_direction_endpoints))):
            return reject("internal_front_terminal_stroke_not_new_extreme", divergent=True)

        normalized = normalize_source(local_rows)
        context = L0ThirdBspContext(normalized)
        candidates, diagnostics = build_candidates(
            normalized,
            endpoint_policy="legacy_compatible",
            use_nine_shortcut=True,
            third_bsp_context=context,
            apply_third_bsp_gate=True,
            _start_offsets=[0],
            _end_limits={0: len(normalized) - 1},
            _apply_reverse_origin_gate=True,
        )
        expected_positions = list(range(1, len(normalized) + 1))
        full = [
            candidate for candidate in candidates.get(0, [])
            if list(candidate.get("segment_indices") or []) == expected_positions
        ]
        proof["v40_candidate_diagnostics"] = _without_local_root_aliases(diagnostics)
        if len(full) != 1:
            return reject("internal_front_full_v40_candidate_rejected", divergent=True)
        if (full[0].get("hard_structure_violations")
                or full[0].get("protected_structure_violations")
                or full[0].get("third_bsp_boundary_violations")
                or full[0].get("third_bsp_return_violations")
                or full[0].get("third_bsp_return_events")):
            return reject("internal_front_full_v40_candidate_conflicted", divergent=True)
        role_payload = context.select_role_interpretation(
            normalized,
            apply_bsp_gate=True,
            preserve_non_extreme_front_members=True,
        )
        role_selection = role_payload.get("candidate_selection") or {}
        if (role_payload.get("valid") is not True
                or role_payload.get("protected_structure_violations")
                or role_payload.get("hard_structure_violations")
                or role_selection.get("selected_interpretation_hard_clean") is not True):
            return reject("internal_front_role_not_hard_clean", divergent=True)
        unit = {"segment_indices": expected_positions,
                "l0_whole_priority_role_facts": role_payload}
        atoms = {int(row["idx"]): row for row in normalized}
        centers = role_centers(unit)
        violations = center_range_violations(centers, atoms)
        if violations:
            proof["center_range_violations"] = violations
            return reject("internal_front_center_dd_gg_overlap", divergent=True)
        single_center = len(centers) == 1 and allow_single_center
        if len(centers) < 2 and not single_center:
            return reject("internal_front_two_separated_centers_missing", divergent=True)
        if single_center:
            current = centers[0]
            # A return can be a complete consolidation.  Use every declared
            # entry/leave pen around its sole V40 center, never a last-three
            # strength proxy or an alternative center partition.
            entry_ids = list(range(1, int(current["start_seg_idx"])))
            exit_ids = list(range(int(current["end_seg_idx"]) + 1, len(normalized) + 1))
            roles = list(role_payload.get("segment_roles") or [])
            if (not entry_ids or not exit_ids
                    or len(entry_ids) % 2 != 1 or len(exit_ids) % 2 != 1
                    or list(role_selection.get("entry_relative_offsets") or [])
                       != [idx - 1 for idx in entry_ids]
                    or any(roles[idx - 1].get("role") != "connector" for idx in entry_ids)
                    or any(roles[idx - 1].get("role") != "leave" for idx in exit_ids)):
                return reject("internal_front_complete_consolidation_A_C_missing")
            entry_rows = [atoms[idx] for idx in entry_ids]
            exit_rows = [atoms[idx] for idx in exit_ids]
            if any(_direction(rows[0]) != normalized_direction
                   or _direction(rows[-1]) != normalized_direction
                   for rows in (entry_rows, exit_rows)):
                return reject("internal_front_complete_consolidation_A_C_direction_invalid")
        else:
            previous, current = centers[-2:]
            separated = (
                float(current["zd"]) < float(previous["zd"])
                and float(current["zg"]) < float(previous["zg"])
                if normalized_direction == "down"
                else float(current["zd"]) > float(previous["zd"])
                and float(current["zg"]) > float(previous["zg"])
            )
            if not separated:
                return reject("internal_front_centers_not_directionally_separated", divergent=True)
            entry_rows, exit_rows = complete_outer_intervals(
                previous, current, atoms, direction=normalized_direction)
        entry_span = interval_span(entry_rows, direction=normalized_direction)
        exit_span = interval_span(exit_rows, direction=normalized_direction)
        if (any(row.get("is_sure") is not True for row in entry_rows)
                or any(row.get("is_sure") is not True for row in exit_rows[:-1])
                or int(exit_rows[-1]["idx"]) != len(normalized)
                or parse_datetime(exit_span.get("t2")) != parse_datetime(native.get("t2"))
                or not _same_price(exit_span.get("p2"), native.get("p2"))):
            return reject("internal_front_complete_A_C_terminal_binding_invalid")
        price_extension = (
            float(exit_span["low"]) < float(entry_span["low"])
            if normalized_direction == "down"
            else float(exit_span["high"]) > float(entry_span["high"])
        )
        if not price_extension:
            return reject("internal_front_complete_C_not_new_extreme_vs_A", divergent=True)
        metrics = build_segment_macd_metrics_by_idx(segments=normalized, klines=klines)
        revisions = {str(value.get("macd_revision") or "") for value in metrics.values()}
        if len(revisions) != 1 or not next(iter(revisions), ""):
            return reject("internal_front_complete_A_C_macd_binding_invalid")
        macd_revision = next(iter(revisions))
        entry_metric = interval_macd_metrics(
            entry_rows, metrics, direction=normalized_direction, revision=macd_revision)
        exit_metric = interval_macd_metrics(
            exit_rows, metrics, direction=normalized_direction, revision=macd_revision)
        macd = strict_segment_macd_divergence(
            entry_metric, exit_metric, direction=normalized_direction)
        if macd.get("available") is not True:
            return reject("internal_front_complete_A_C_macd_unavailable")
        if macd.get("strict_macd_divergence") is not True:
            proof["complete_A_C_macd"] = macd
            return reject("internal_front_complete_A_C_not_divergent", divergent=True)

        proof.update(
            verified=not pending_fractal,
            qualified=not pending_fractal,
            status=("PENDING_ENDPOINT_FRACTAL" if pending_fractal
                    else "VERIFIED_INTERNAL_TREND_FRONT_DIVERGENCE"),
            comparison_mode=("single_center_consolidation" if single_center else "multi_center_trend"),
            reasons=(["internal_front_terminal_fractal_missing"] if pending_fractal else []),
            native_parent_segment_idx=int(native["idx"]),
            native_origin={
                "begin_bar_idx": int(native["begin_bar_idx"]),
                "t1": str(native["t1"]),
                "p1": float(native["p1"]),
                "direction": normalized_direction,
            },
            native_parent_is_sure=native.get("is_sure") is True,
            terminal_stroke_is_sure=chain[-1].get("is_sure") is True,
            native_constituent_stroke_indices=member_ids,
            local_native_stroke_positions=expected_positions,
            centers=_without_local_root_aliases(centers),
            complete_A=_without_local_root_aliases(entry_span),
            complete_C=_without_local_root_aliases(exit_span),
            complete_A_local_positions=[int(row["idx"]) for row in entry_rows],
            complete_C_local_positions=[int(row["idx"]) for row in exit_rows],
            complete_A_C_macd=macd,
            macd_revision=macd_revision,
            macd_method="strict_segment_macd_divergence",
            role_evidence=_without_local_root_aliases(role_payload),
            full_front_candidate=_without_local_root_aliases(full[0]),
            endpoint={"time": str(native["t2"]), "price": float(native["p2"])},
            endpoint_fractal=(
                {
                    "type": expected_fractal_type,
                    "confirmed": False,
                    "fractal_idx": None,
                    "middle_raw_end_bar_idx": int(chain[-1]["end_bar_idx"]),
                    "formed_at_bar_idx": None,
                    "right_raw_end_bar_idx": None,
                    "formed_at_time": None,
                    "evidence_time": None,
                }
                if pending_fractal else
                {
                    "type": expected_fractal_type,
                    "confirmed": True,
                    "fractal_idx": fractal.get("idx"),
                    "middle_raw_end_bar_idx": int(chain[-1]["end_bar_idx"]),
                    "formed_at_bar_idx": formed_idx,
                    "right_raw_end_bar_idx": right_idx,
                    "formed_at_time": str(
                        klines[formed_idx].get("closed_at") or klines[formed_idx]["time"]
                    ),
                    "evidence_time": str(
                        klines[formed_idx].get("closed_at") or klines[formed_idx]["time"]
                    ),
                }
            ),
        )
        if pending_fractal:
            proof.update(
                preconfirmation_verified=True,
                native_parent_end_bar_idx=int(native["end_bar_idx"]),
            )
        proof["proof_revision"] = internal_front_proof_revision(proof)
        return proof
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return reject("internal_front_source_contract_invalid")


__all__ = [
    "PROOF_RULE",
    "PROOF_SCHEMA",
    "FRONT_PROOF_RULE",
    "FRONT_PROOF_SCHEMA",
    "internal_front_stable_proof_payload",
    "internal_front_proof_revision",
    "internal_front_proof_verified",
    "internal_front_preconfirmation_verified",
    "verify_parent_bound_internal_trend",
    "verify_parent_bound_internal_front",
]
