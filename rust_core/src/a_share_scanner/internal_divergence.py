"""Audit the terminal native strokes; never classify a second movement chain."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from chan_bsp.macd import strict_segment_macd_divergence
from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.production_api import canonical_revision
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx
from .stroke_profile import analyze_whole_stroke_profile

RULE = "l0_internal_parent_bound_trend_divergence_v3"
PROOF_SCHEMA = "a_share_l0_internal_divergence_v3"


def _direction(row: Mapping[str, Any]) -> str:
    return str(row.get("direction") or row.get("dir") or "").lower()


def _same_price(left: Any, right: Any) -> bool:
    try:
        return math.isfinite(float(left)) and math.isfinite(float(right)) and math.isclose(
            float(left), float(right), rel_tol=0, abs_tol=1e-8)
    except (TypeError, ValueError):
        return False


def _same_geometry(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return (all(parse_datetime(left.get(key)) == parse_datetime(right.get(key)) is not None
                for key in ("t1", "t2"))
            and all(_same_price(left.get(key), right.get(key)) for key in ("p1", "p2"))
            and _direction(left) == _direction(right))


def _verify_terminal_stroke_exhaustion(
    *, event: Mapping[str, Any], source_atoms: Sequence[Mapping[str, Any]],
    rust_payload: Mapping[str, Any] | None, klines: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    proof: dict[str, Any] = {
        "rule": RULE, "qualified": False, "status": "INSUFFICIENT_EVIDENCE", "reasons": [],
        "basis": "fixed_last_three_native_strokes_of_authoritative_terminal_root",
        "semantic_mapping": "5M_native_stroke_engineering_evidence_not_strict_lower_level_trend",
        "strict_lower_level_trend_claimed": False, "first_discovered_at": None,
        "confirmation_scope": "verified_at_current_snapshot_not_historical_first_discovery",
        "native_end_known_at": None, "observed_at": str(klines[-1].get("closed_at") or klines[-1].get("time")) if klines else None,
    }

    def reject(reason: str, *, unavailable: bool = True) -> dict[str, Any]:
        proof["reasons"] = [reason]
        proof["status"] = "INSUFFICIENT_EVIDENCE" if unavailable else "NOT_DIVERGENT"
        return proof

    try:
        payload = rust_payload or {}
        terminal = payload.get("terminal_source") or {}
        native_segments = terminal.get("segments") or []
        strokes = terminal.get("strokes") or []
        raw_segments = payload.get("segments") or []
        if not terminal or not native_segments or not strokes or not raw_segments:
            return reject("internal_native_source_missing")
        if not klines or parse_datetime(terminal.get("as_of_bar_time")) != parse_datetime(klines[-1].get("time")):
            return reject("internal_source_snapshot_mismatch")
        roots = [int(value) for value in (event.get("critical_leg") or {}).get("root_l0_segment_indices") or []]
        if not roots or roots != sorted(set(roots)):
            return reject("internal_critical_root_mapping_invalid")
        # Canonical root IDs are one-based positions in the Rust input list,
        # not either the displayed L0 idx or the zero-based native segment ID.
        atoms = {int(root): atom for atom in source_atoms
                 for root in atom.get("source_root_l0_segment_indices") or []}
        bound = []
        for root in roots:
            if root < 1 or root > len(raw_segments) or root not in atoms:
                return reject("internal_critical_root_mapping_missing")
            raw = raw_segments[root - 1]
            atom = atoms[root]
            if atom.get("source_root_l0_segment_indices") != [root] or not _same_geometry(raw, atom):
                return reject("internal_canonical_root_identity_mismatch")
            matches = [row for row in native_segments if _same_geometry(row, raw)
                       and row.get("begin_bar_idx") == raw.get("begin_idx")
                       and row.get("end_bar_idx") == raw.get("end_idx")]
            if len(matches) != 1:
                return reject("internal_native_segment_binding_not_unique")
            segment = matches[0]
            if raw.get("is_sure") is not True or segment.get("is_sure") is not True:
                return reject("internal_native_segment_unconfirmed")
            if (segment.get("termination") or {}).get("all_constituent_strokes_sure") is not True:
                return reject("internal_constituent_strokes_unconfirmed")
            bound.append(segment)
        segment = bound[-1]
        if (_direction(segment) != "down" or parse_datetime(segment.get("t2")) != parse_datetime(event.get("event_time"))
                or not _same_price(segment.get("p2"), event.get("event_price"))):
            return reject("internal_event_terminal_endpoint_mismatch")
        members = [int(value) for value in segment.get("constituent_stroke_indices") or []]
        if len(members) < 3 or members != list(range(members[0], members[-1] + 1)):
            return reject("internal_stroke_members_not_contiguous")
        by_id = {int(row["idx"]): row for row in strokes}
        if len(by_id) != len(strokes) or any(idx not in by_id for idx in members):
            return reject("internal_stroke_identity_missing_or_duplicate")
        chain = [by_id[idx] for idx in members]
        for stroke in chain:
            if stroke.get("is_sure") is not True or stroke.get("is_virtual") is not False:
                return reject("internal_stroke_unconfirmed_or_virtual")
            start, end = int(stroke["begin_bar_idx"]), int(stroke["end_bar_idx"])
            if not 0 <= start < end < len(klines):
                return reject("internal_stroke_bar_range_invalid")
            for key, idx in (("t1", start), ("t2", end)):
                if parse_datetime(stroke[key]) != parse_datetime(klines[idx].get("time")):
                    return reject("internal_stroke_bar_time_mismatch")
            if not (_same_price(stroke["p1"], klines[start]["high" if _direction(stroke) == "down" else "low"])
                    and _same_price(stroke["p2"], klines[end]["low" if _direction(stroke) == "down" else "high"])):
                return reject("internal_stroke_bar_price_mismatch")
        for left, right in zip(chain, chain[1:]):
            if (left["end_bar_idx"] != right["begin_bar_idx"] or left["t2"] != right["t1"]
                    or not _same_price(left["p2"], right["p1"]) or _direction(left) == _direction(right)):
                return reject("internal_stroke_chain_gap")
        if (chain[0]["begin_bar_idx"] != segment["begin_bar_idx"]
                or chain[-1]["end_bar_idx"] != segment["end_bar_idx"]
                or chain[0]["t1"] != segment["t1"] or chain[-1]["t2"] != segment["t2"]
                or not _same_price(chain[0]["p1"], segment["p1"])
                or not _same_price(chain[-1]["p2"], segment["p2"])):
            return reject("internal_stroke_segment_endpoint_mismatch")
        proof["whole_segment_stroke_analysis"] = analyze_whole_stroke_profile(strokes=chain, rows=klines)
        a, b, c = chain[-3:]
        if [_direction(row) for row in (a, b, c)] != ["down", "up", "down"]:
            return reject("internal_terminal_abc_direction_mismatch")
        fractals = [row for row in terminal.get("fractals") or []
                    if row.get("idx") == c.get("end_klc_idx") and row.get("type") == "bottom"
                    and row.get("confirmed") is True]
        if len(fractals) != 1:
            return reject("internal_terminal_bottom_fractal_missing")
        fractal = fractals[0]
        formed_idx = int(fractal["formed_at_bar_idx"])
        if (not c["end_bar_idx"] < formed_idx < len(klines)
                or formed_idx != (fractal.get("right") or {}).get("raw_end_bar_idx")
                or not _same_price((fractal.get("middle") or {}).get("low"), c["p2"])):
            return reject("internal_terminal_fractal_bar_binding_invalid")
        # Rust assumes open timestamps when exporting formed_at_time. A-share
        # input is close-labelled: bind the existing bar index to closed_at.
        proof.update(critical_root_l0_segment_indices=roots, native_segment_idx=segment["idx"],
                     constituent_stroke_indices=members, comparison_stroke_indices=[a["idx"], c["idx"]],
                     abc_stroke_indices=[a["idx"], b["idx"], c["idx"]],
                     native_segment_evidence=dict(segment), abc_stroke_evidence=[dict(row) for row in (a, b, c)],
                     endpoint_fractal_evidence_time=str(klines[formed_idx].get("closed_at") or klines[formed_idx]["time"]),
                     endpoint_fractal_time_basis="rust_right_raw_bar_idx_bound_to_input_close_label",
                     source_revision=canonical_revision({"segment": segment, "strokes": chain, "fractal": fractal}))
        if float(c["p2"]) >= min(float(row["p2"]) for row in chain[:-1] if _direction(row) == "down"):
            return reject("internal_terminal_stroke_not_new_low", unavailable=False)
        metrics = build_segment_macd_metrics_by_idx(
            segments=[{**a, "idx": 1}, {**c, "idx": 2}], klines=klines)
        previous, current = metrics.get(1) or {}, metrics.get(2) or {}
        if not previous.get("macd_revision") or previous.get("macd_revision") != current.get("macd_revision"):
            return reject("internal_macd_source_revision_mismatch")
        macd = strict_segment_macd_divergence(previous, current, direction="down")
        proof.update(macd=macd, macd_revision=previous["macd_revision"],
                     comparison_intervals=[{"t1": row["t1"], "t2": row["t2"], "p2": row["p2"]} for row in (a, c)],
                     macd_interval_basis="whole_input_macd_with_each_stroke_interval_(t1,t2]")
        if macd.get("available") is not True:
            return reject("internal_macd_evidence_missing")
        if macd.get("strict_macd_divergence") is not True:
            return reject("internal_terminal_stroke_not_divergent", unavailable=False)
        proof.update(qualified=True, status="VERIFIED_STROKE_EXHAUSTION")
        return proof
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return reject("internal_source_contract_invalid")


def verify_terminal_internal_divergence(
    *, event: Mapping[str, Any], source_atoms: Sequence[Mapping[str, Any]],
    rust_payload: Mapping[str, Any] | None, klines: Sequence[Mapping[str, Any]],
    authoritative_bundle: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify one parent-bound internal trend; retain last-three pens as diagnostics."""
    exhaustion = _verify_terminal_stroke_exhaustion(
        event=event, source_atoms=source_atoms, rust_payload=rust_payload, klines=klines)
    if authoritative_bundle is None:
        trend = {
            "qualified": False, "status": "INSUFFICIENT_EVIDENCE",
            "strict_lower_level_trend_claimed": False,
            "strict_internal_structure_verified": False,
            "reasons": ["strict_internal_trend_structure_missing"],
        }
    else:
        from .internal_trend_proof import verify_parent_bound_internal_trend
        trend = verify_parent_bound_internal_trend(
            event=event, source_atoms=source_atoms, rust_payload=rust_payload,
            klines=klines, authoritative_bundle=authoritative_bundle)
    qualified = trend.get("qualified") is True
    result = {
        "schema_version": PROOF_SCHEMA,
        "rule": RULE, "qualified": qualified,
        "status": ("VERIFIED_INTERNAL_TREND_DIVERGENCE" if qualified
                   else trend.get("status") or "INSUFFICIENT_EVIDENCE"),
        "basis": "authoritative_parent_bound_internal_complete_A_C_divergence",
        "strict_lower_level_trend_claimed": trend.get("strict_lower_level_trend_claimed") is True,
        "strict_internal_structure_verified": trend.get("strict_internal_structure_verified") is True,
        "reasons": list(trend.get("reasons") or []),
        "diagnostic_reasons": list(exhaustion.get("reasons") or []),
        "first_discovered_at": None, "observed_at": exhaustion.get("observed_at"),
        "internal_trend_proof": trend,
        "stroke_exhaustion": exhaustion,
        "whole_segment_stroke_analysis": exhaustion.get("whole_segment_stroke_analysis") or {
            "strength_evidence_available": False, "reason": "native_membership_binding_not_verified"},
    }
    material = {
        "schema_version": result["schema_version"], "rule": result["rule"],
        "qualified": result["qualified"], "status": result["status"],
        "internal_trend_proof_revision": trend.get("proof_revision"),
        "native_end_confirmed": (trend.get("native_end") or {}).get("confirmed") is True,
    }
    result["verification_material"] = material
    result["proof_revision"] = canonical_revision(material)
    return result


def strict_internal_proof_verified(proof: Mapping[str, Any]) -> bool:
    """Reject legacy metric-only qualified flags at the public projection gate."""
    trend = proof.get("internal_trend_proof") or {}
    material = proof.get("verification_material") or {}
    return (
        proof.get("schema_version") == PROOF_SCHEMA
        and proof.get("rule") == RULE
        and proof.get("qualified") is True
        and proof.get("status") == "VERIFIED_INTERNAL_TREND_DIVERGENCE"
        and proof.get("strict_internal_structure_verified") is True
        and proof.get("strict_lower_level_trend_claimed") is True
        and trend.get("rule") == "parent_bound_native_internal_trend_v1"
        and trend.get("schema_version") == "a_share_l0_internal_trend_proof_v1"
        and trend.get("qualified") is True
        and (trend.get("native_end") or {}).get("confirmed") is True
        and material.get("internal_trend_proof_revision") == trend.get("proof_revision")
        and material.get("native_end_confirmed") is True
        and proof.get("proof_revision") == canonical_revision(material)
    )
