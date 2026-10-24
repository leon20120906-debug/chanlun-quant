"""Read complete comparison intervals from existing V33 role facts.

No classifier, role search, or new partition is performed in this module.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


def _ids(values: Any) -> list[int]:
    if not isinstance(values, (list, tuple)):
        raise ValueError("outer_role_indices_missing")
    result = [int(value) for value in values]
    if len(result) != len(set(result)):
        raise ValueError("outer_role_indices_duplicate")
    return result


def center_range_violations(
    centers: Sequence[Mapping[str, Any]], atoms: Mapping[int, Mapping[str, Any]],
) -> list[str]:
    """Use V33's exact all-member DD/GG and overlap-or-touch predicate."""
    from chan_recursive_engine.pipeline.l0_movement_classifier import (
        _center_dd_gg, _price_ranges_overlap,
    )
    envelopes = []
    try:
        for center in centers:
            members = _ids(center.get("segment_indices"))
            if not members or any(idx not in atoms for idx in members):
                return ["outer_center_member_source_missing"]
            # Explicit members prevent a connector/leave field from silently
            # dropping a declared extension member from the price envelope.
            envelope = _center_dd_gg({"segment_indices": members}, atoms)
            if envelope is None or not all(math.isfinite(x) for x in envelope):
                return ["outer_center_member_envelope_invalid"]
            envelopes.append(envelope)
    except (KeyError, TypeError, ValueError):
        return ["outer_center_member_envelope_invalid"]
    for pos, (low, high) in enumerate(envelopes):
        for other_low, other_high in envelopes[pos + 1:]:
            if _price_ranges_overlap(left_low=low, left_high=high,
                                     right_low=other_low, right_high=other_high):
                return ["center_dd_gg_overlap"]
    return []


def role_centers(unit: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Map the authority's selected joint role proof into its source lane."""
    proof = unit.get("forming_complete_role_diagnostic") or unit.get("l0_whole_priority_role_facts")
    if not isinstance(proof, Mapping) or proof.get("valid") is not True:
        raise ValueError("outer_complete_role_evidence_missing")
    indices = _ids(unit.get("segment_indices"))
    if (proof.get("segment_count") != len(indices)
            or _ids(proof.get("relative_offsets")) != list(range(len(indices)))
            or proof.get("protected_structure_violations")):
        raise ValueError("outer_complete_role_evidence_invalid")
    roles = list(proof.get("segment_roles") or [])
    if [r.get("relative_offset") for r in roles] != list(range(len(indices))):
        raise ValueError("outer_complete_role_coverage_invalid")
    connectors = [indices[i] for i,r in enumerate(roles) if r.get("role") == "connector"]
    leaves = [indices[i] for i,r in enumerate(roles) if r.get("role") == "leave"]
    result = []
    for center in proof.get("centers") or []:
        offsets = _ids(center.get("member_relative_offsets"))
        core = _ids(center.get("core_relative_offsets"))
        extension = _ids(center.get("extension_relative_offsets"))
        if (not offsets or len(core) != 3 or offsets != sorted(core + extension)
                or offsets != list(range(offsets[0], offsets[-1]+1))
                or offsets[0] < 0 or offsets[-1] >= len(indices)
                or any(roles[i].get("center_id") != center.get("center_id")
                       or roles[i].get("role") not in {"center_member", "center_extension"}
                       for i in offsets)):
            raise ValueError("outer_center_role_binding_invalid")
        members = [indices[i] for i in offsets]
        cores = [indices[i] for i in core]
        result.append({**dict(center), "segment_indices": members,
                       "core_segment_indices": cores,
                       "extension_segment_indices": [indices[i] for i in extension],
                       "core_start_seg_idx": cores[0], "core_end_seg_idx": cores[-1],
                       "start_seg_idx": members[0], "end_seg_idx": members[-1],
                       "connector_global_indices": connectors, "leave_global_indices": leaves,
                       "leave_seg_idx": (indices[offsets[-1]+1]
                                         if offsets[-1]+1 < len(indices) else None),
                       "center_fact_source": "authoritative_joint_role_evidence"})
    return result


def complete_outer_intervals(
    previous: Mapping[str, Any], current: Mapping[str, Any],
    atoms: Mapping[int, Mapping[str, Any]], *, direction: str,
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """Take the full inter-center connector A and first full leaving run C."""
    connector_ids = _ids(current.get("connector_global_indices"))
    leave_ids = _ids(current.get("leave_global_indices"))
    previous_end = int(previous["end_seg_idx"])
    current_start = int(current["core_start_seg_idx"])
    current_end = int(current["end_seg_idx"])
    a_ids = [idx for idx in connector_ids if previous_end < idx < current_start]
    if a_ids != list(range(previous_end+1, current_start)) or not a_ids:
        raise ValueError("outer_complete_A_or_C_missing")
    # Between nonterminal centers C is itself a declared connector; after
    # the last center it is the declared terminal leave. Stop at the next
    # center member; never trim an interval to its last same-direction atom.
    allowed = set(connector_ids + leave_ids)
    c_ids = []
    cursor = current_end + 1
    while cursor in allowed:
        c_ids.append(cursor)
        cursor += 1
    if not c_ids or (current.get("leave_seg_idx") is not None
                     and int(current["leave_seg_idx"]) != c_ids[0]):
        raise ValueError("outer_complete_A_or_C_missing")
    if any(idx not in atoms for idx in a_ids+c_ids):
        raise ValueError("outer_interval_source_missing")
    a, c = [atoms[i] for i in a_ids], [atoms[i] for i in c_ids]
    if current_start not in atoms or current_end not in atoms:
        raise ValueError("outer_center_member_source_missing")
    boundaries = [(a[-1], atoms[current_start]), (atoms[current_end], c[0])]
    for rows in (a,c):
        if (len(rows)%2 != 1 or rows[0].get("direction") != direction
                or rows[-1].get("direction") != direction):
            raise ValueError("outer_complete_A_C_direction_mismatch")
        boundaries.extend(zip(rows, rows[1:]))
    for left,right in boundaries:
        left_roots = _ids(left.get("source_root_l0_segment_indices"))
        right_roots = _ids(right.get("source_root_l0_segment_indices"))
        if (not left_roots or not right_roots or left_roots[-1] + 1 != right_roots[0]
                or str(left.get("t2")) != str(right.get("t1"))
                or float(left["p2"]) != float(right["p1"])
                or left.get("direction") == right.get("direction")):
            raise ValueError("outer_interval_source_not_contiguous")
    return a,c


def interval_span(rows: Sequence[Mapping[str, Any]], *, direction: str) -> dict[str, Any]:
    if not rows or direction not in {"up", "down"}:
        raise ValueError("outer_interval_source_missing")
    for row in rows:
        prices = [row.get(key) for key in ("p1", "p2")]
        prices.extend(row[key] for key in ("low", "high") if key in row)
        if any(value is None or not math.isfinite(float(value)) for value in prices):
            raise ValueError("outer_interval_price_invalid")
    roots = [int(root) for row in rows for root in row.get("source_root_l0_segment_indices") or []]
    if (not roots or roots != list(range(roots[0], roots[-1]+1))):
        raise ValueError("outer_interval_roots_not_contiguous_exact_once")
    lows = [min(float(r["p1"]),float(r["p2"]),float(r.get("low",min(r["p1"],r["p2"])))) for r in rows]
    highs = [max(float(r["p1"]),float(r["p2"]),float(r.get("high",max(r["p1"],r["p2"])))) for r in rows]
    return {"idx": int(rows[-1]["idx"]), "direction": direction,
            "t1": rows[0]["t1"], "t2": rows[-1]["t2"],
            "p1": rows[0]["p1"], "p2": rows[-1]["p2"],
            "low": min(lows), "high": max(highs),
            "is_sure": all(row.get("is_sure") is True for row in rows),
            "source_root_l0_segment_indices": roots,
            "source_atomic_segment_indices": [int(r["idx"]) for r in rows],
            "source_policy": "existing_V33_roles_no_repartition"}


def interval_macd_metrics(
    rows: Sequence[Mapping[str, Any]], metrics: Mapping[int, Mapping[str, Any]],
    *, direction: str, revision: str,
) -> dict[str, Any]:
    """Sum bound (t1,t2] atoms: contiguous intervals have no double counting."""
    span = interval_span(rows,direction=direction)
    selected = []
    required_area = "positive_area" if direction == "up" else "negative_area"
    for row in rows:
        metric = metrics.get(int(row["idx"])) or {}
        if (not revision or metric.get("macd_revision") != revision
                or metric.get("segment_idx") != row["idx"]
                or metric.get("segment_t1") != row["t1"] or metric.get("segment_t2") != row["t2"]
                or list(metric.get("source_root_l0_segment_indices") or [])
                != list(row.get("source_root_l0_segment_indices") or [])):
            raise ValueError("outer_complete_A_C_macd_binding_invalid")
        for key in (required_area,"bar_count"):
            if key not in metric or not math.isfinite(float(metric[key])) or float(metric[key]) < 0:
                raise ValueError("outer_complete_A_C_macd_unavailable")
        if float(metric["bar_count"]) <= 0:
            raise ValueError("outer_complete_A_C_macd_unavailable")
        selected.append(metric)
    result = {"segment_idx":span["idx"],"segment_t1":span["t1"],"segment_t2":span["t2"],
              "source_root_l0_segment_indices":span["source_root_l0_segment_indices"],
              "source_atomic_segment_indices":span["source_atomic_segment_indices"],
              "macd_revision":revision,"interval_basis":"complete_contiguous_atom_union_(t1,t2]"}
    for key in ("positive_area","negative_area","bar_count"):
        if all(key in metric for metric in selected):
            result[key] = sum(float(metric[key]) for metric in selected)
    for key in ("macd_positive_peak","macd_negative_peak_abs","dif_high","dea_high","dif_low","dea_low"):
        if all(key in metric and math.isfinite(float(metric[key])) for metric in selected):
            result[key] = (min if key.endswith("_low") else max)(float(metric[key]) for metric in selected)
    return result
