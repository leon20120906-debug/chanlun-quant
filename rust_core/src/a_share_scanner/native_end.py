"""Audit actual Rust feature-sequence decisions against the V33 source map."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .internal_divergence import _direction, _same_geometry, _same_price
from .l0_end_observer import _validate_stroke
from chan_recursive_engine.a_share.kline_cache import parse_datetime


def _feature_element_binding_reason(
    element: Mapping[str, Any], *, lane_direction: str,
    stroke_ids: Sequence[int], last_evidence_stroke_idx: int,
    by_id: Mapping[int, Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
) -> str | None:
    """Bind an exported CEigen element to its retained closed-bar prefix.

    Rust snapshots ``time_end`` when the feature decision is made.  Its final
    evidence stroke may later extend in the same direction, so that retained
    endpoint can precede the current stroke endpoint.  The retained OHLC
    endpoint and the exact CEigen combine result must still match, and the
    current extension must be directionally favorable.
    """
    try:
        start = int(element["start_index"])
        end = int(element["end_index"])
        begin_bar = int(element["time_begin"])
        end_bar = int(element["time_end"])
        ids = [int(value) for value in stroke_ids]
        if (
            lane_direction not in {"up", "down"}
            or start not in ids or end not in ids
            or ids.index(start) > ids.index(end)
        ):
            return "native_end_feature_element_index_binding_invalid"
        members = ids[ids.index(start):ids.index(end) + 1]
        if not members or any(right != left + 2 for left, right in zip(members, members[1:])):
            return "native_end_feature_element_index_binding_invalid"
        if any(value not in by_id for value in members):
            return "native_end_feature_element_index_binding_invalid"
        first, last = by_id[members[0]], by_id[members[-1]]
        if (
            begin_bar != int(first["begin_bar_idx"])
            or not 0 <= begin_bar <= end_bar < len(rows)
            or not int(last["begin_bar_idx"]) <= end_bar <= int(last["end_bar_idx"])
        ):
            return "native_end_feature_element_time_range_invalid"
        partial = end_bar < int(last["end_bar_idx"])
        if partial and int(last["idx"]) != int(last_evidence_stroke_idx):
            return "native_end_feature_retained_prefix_not_last_evidence"
        source_direction = _direction(first)
        if (
            source_direction not in {"up", "down"}
            or source_direction == lane_direction
            or any(_direction(by_id[value]) != source_direction for value in members)
        ):
            return "native_end_feature_element_direction_binding_invalid"

        bounds: list[tuple[float, float]] = []
        retained_endpoint = None
        for value in members:
            stroke = by_id[value]
            p1, p2 = float(stroke["p1"]), float(stroke["p2"])
            if value == members[-1] and partial:
                retained_endpoint = float(rows[end_bar]["low" if source_direction == "down" else "high"])
                p2 = retained_endpoint
            bounds.append((min(p1, p2), max(p1, p2)))
        low, high = bounds[0]
        for item_low, item_high in bounds[1:]:
            if lane_direction == "up":
                low, high = max(low, item_low), max(high, item_high)
            else:
                low, high = min(low, item_low), min(high, item_high)
        if not (_same_price(element.get("low"), low) and _same_price(element.get("high"), high)):
            return "native_end_feature_element_price_binding_invalid"
        if partial:
            current_endpoint = float(last["p2"])
            favorable = (
                current_endpoint <= float(retained_endpoint)
                if source_direction == "down"
                else current_endpoint >= float(retained_endpoint)
            )
            if not favorable:
                return "native_end_feature_retained_extension_not_favorable"
        return None
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return "native_end_feature_element_source_invalid"


def verify_native_segment_end(*, endpoint: Mapping[str, Any], bundle: Mapping[str, Any],
                              rust_payload: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    proof: dict[str, Any] = {
        "status": "INSUFFICIENT_EVIDENCE", "confirmed": False, "reasons": [],
        "basis": "existing_rust_feature_sequence_decision_bound_to_V33_source",
        "scope": "native_segment_current_snapshot_not_V33_whole_completion",
        "historical_first_confirmation_claimed": False, "formal_bsp_claimed": False,
        "knowledge_time": None,
    }

    def reject(reason: str) -> dict[str, Any]:
        proof["reasons"] = [reason]
        return proof

    try:
        terminal = rust_payload.get("terminal_source") or {}
        if not rows or parse_datetime(terminal.get("as_of_bar_time")) != parse_datetime(rows[-1].get("time")):
            return reject("native_end_source_snapshot_mismatch")
        matches = [s for s in terminal.get("segments") or [] if
                   parse_datetime(s.get("t2")) == parse_datetime(endpoint.get("event_time"))
                   and float(s["p2"]) == float(endpoint["event_price"])
                   and _direction(s) == "down"]
        if len(matches) != 1:
            return reject("native_end_endpoint_binding_missing_or_duplicate")
        native = matches[0]
        stored = endpoint.get("native_origin")
        if stored and any(native.get(k) != stored.get(k) for k in ("begin_bar_idx", "t1", "p1")):
            return reject("native_end_origin_changed")
        roots = [(i, s) for i, s in enumerate(rust_payload.get("segments") or [], 1)
                 if _same_geometry(s, native) and s.get("begin_idx") == native.get("begin_bar_idx")
                 and s.get("end_idx") == native.get("end_bar_idx")]
        if len(roots) != 1:
            return reject("native_end_raw_root_binding_invalid")
        root, raw = roots[0]
        report = next((r.get("payload") or {} for r in (bundle.get("analysis_report") or {}).get("levels") or []
                       if r.get("level") == "L0"), {})
        atoms = [a for a in report.get("segments") or []
                 if a.get("source_root_l0_segment_indices") == [root] and _same_geometry(a, raw)]
        if len(atoms) != 1:
            return reject("native_end_V33_source_binding_invalid")
        proof.update(native_segment_idx=native["idx"], canonical_root_l0_segment_index=root,
                     rust_current_is_sure=native.get("is_sure") is True,
                     event_time=native["t2"], event_price=native["p2"],
                     native_origin={k: native[k] for k in ("begin_bar_idx", "t1", "p1")})
        owner = next((u for u in report.get("final_units") or [] if atoms[0]["idx"] in (u.get("segment_indices") or [])), {})
        proof["v33_completion_state"] = owner.get("completion_state")
        termination = native.get("termination") or {}
        feature = termination.get("feature_sequence_evidence")
        proof["feature_sequence_evidence"] = feature
        if not isinstance(feature, dict):
            return reject("native_end_feature_sequence_evidence_missing")
        strokes = terminal.get("strokes") or []
        by_id = {int(s["idx"]): s for s in strokes}
        if len(by_id) != len(strokes):
            return reject("native_end_stroke_identity_duplicate")
        reversals = feature.get("reversal_evidence") or []
        if not isinstance(reversals, list):
            return reject("native_end_reversal_evidence_invalid")
        lanes = [feature, *reversals]
        retained_prefixes: list[dict[str, int]] = []
        for depth, lane in enumerate(lanes):
            if depth > 64 or not isinstance(lane, dict) or lane.get("evidence_truncated"):
                return reject("native_end_reversal_evidence_truncated")
            elements = lane.get("elements") or []
            ids = lane.get("stroke_indices") or []
            if len(elements) != 3 or any(not isinstance(e, dict) for e in elements) or not ids:
                return reject("native_end_feature_sequence_incomplete")
            direction = str(lane.get("direction") or "").lower()
            if direction not in {"up", "down"}:
                return reject("native_end_feature_direction_invalid")
            if depth == 0 and direction != _direction(native):
                return reject("native_end_feature_direction_binding_mismatch")
            expected_fx = "bottom" if direction == "down" else "top"
            if str(elements[1].get("fx") or "").lower() != expected_fx:
                return reject("native_end_feature_fractal_type_invalid")
            references = set(int(i) for i in ids)
            if lane.get("third_stroke_idx") != elements[2].get("end_index"):
                return reject("native_end_feature_third_stroke_binding_invalid")
            last = lane.get("last_evidence_stroke_idx")
            if last is None:
                return reject("native_end_last_evidence_stroke_missing")
            references.add(int(last))
            for element in elements:
                start, end = int(element["start_index"]), int(element["end_index"])
                if start > end or start not in by_id or end not in by_id:
                    return reject("native_end_feature_element_range_invalid")
                references.update(range(start, end + 1, 2))
                if (not all(math.isfinite(float(element[k])) for k in ("high", "low"))
                        or float(element["low"]) > float(element["high"])):
                    return reject("native_end_feature_bar_binding_invalid")
                binding_reason = _feature_element_binding_reason(
                    element,
                    lane_direction=direction,
                    stroke_ids=[int(value) for value in ids],
                    last_evidence_stroke_idx=int(last),
                    by_id=by_id,
                    rows=rows,
                )
                if binding_reason:
                    return reject(binding_reason)
                if int(element["time_end"]) < int(by_id[end]["end_bar_idx"]):
                    retained_prefixes.append({
                        "lane_depth": depth,
                        "stroke_idx": end,
                        "retained_end_bar_idx": int(element["time_end"]),
                        "current_end_bar_idx": int(by_id[end]["end_bar_idx"]),
                    })
            if any(i not in by_id or not _validate_stroke(by_id[i], rows) for i in references):
                return reject("native_end_feature_stroke_binding_invalid")
            if depth == 0:
                proof["feature_sequence_case"] = "gap_reversal" if elements[1].get("gap") else "no_gap"
            if (lane.get("can_be_end") is not True or lane.get("all_strokes_sure") is not True
                    or lane.get("third_stroke_sure") is not True
                    or lane.get("actual_break_satisfied") is not True
                    or any(by_id[i].get("is_sure") is not True or by_id[i].get("is_virtual") is not False for i in references)):
                proof["status"] = "RUST_CONFIRMED_REVERSAL_EVIDENCE_INCOMPLETE" if depth > 0 and proof["rust_current_is_sure"] else "PENDING_FEATURE_SEQUENCE"
                return reject("native_end_feature_sequence_not_confirmed")
            if elements[1].get("gap") is True:
                if depth + 1 >= len(lanes):
                    return reject("native_end_gap_reversal_evidence_missing")
            elif depth + 1 < len(lanes):
                return reject("native_end_unexpected_reversal_evidence")
        if native.get("is_sure") is not True or raw.get("is_sure") is not True:
            proof["status"] = "PENDING_FEATURE_SEQUENCE"
            return reject("native_end_segment_not_confirmed")
        # Current processed prefix only. A-share input already uses close labels.
        proof.update(status="CURRENT_NATIVE_END_CONFIRMED", confirmed=True, reasons=[],
                     knowledge_time=str(rows[-1].get("closed_at") or rows[-1]["time"]),
                     knowledge_bar_idx=len(rows) - 1,
                     time_basis="processed_prefix_last_closed_input_bar_not_endpoint",
                     retained_feature_prefixes=retained_prefixes,
                     retained_feature_prefix_policy=(
                         "rust_decision_prefix_exact_OHLC_and_favorable_current_stroke_extension"
                     ))
        return proof
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return reject("native_end_source_contract_invalid")


def build_native_end_evidence(*, bundle: Mapping[str, Any], rust_payload: Mapping[str, Any],
                             rows: Sequence[Mapping[str, Any]], observed_at: str) -> list[dict[str, Any]]:
    results = []
    for native in (rust_payload.get("terminal_source") or {}).get("segments", [])[-2:]:
        if _direction(native) != "down" or len(rows) - 1 - int(native["end_bar_idx"]) > 48:
            continue
        proof = verify_native_segment_end(endpoint={"event_time": native["t2"], "event_price": native["p2"]},
            bundle=bundle, rust_payload=rust_payload, rows=rows)
        results.append({**proof, "observed_at": observed_at})
    return results
