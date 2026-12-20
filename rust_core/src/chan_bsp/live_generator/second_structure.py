"""Use the selected V70 partition for the two legs after a live L1 first."""
from __future__ import annotations

from typing import Any, Mapping

from chan_recursive_engine._release import EXPECTED_RULE_VERSION

from .common import as_float, parse_dt, segment_direction, segment_high, segment_low


Row = Mapping[str, Any]


def projection_window(level: Row) -> dict[str, Any]:
    """Keep only the current L0 suffix and its two immediately preceding projections."""
    chain = level.get("authoritative_chain_evidence") or {}
    entry = chain.get("entry") or {}
    payload = entry.get("payload") or {}
    validation = entry.get("validation") or {}
    if (chain.get("schema_version") != "same_level_authoritative_chain_evidence_v1"
            or chain.get("analysis_chain") != "single_authoritative_chain_v1"
            or chain.get("level") != "L0" or entry.get("level") != "L0" or entry.get("next_level") != "L1"
            or payload.get("rule_version") != EXPECTED_RULE_VERSION
            or validation.get("confirmed_plus_pending_exactly_covers_input") is not True
            or validation.get("no_internal_pending_gap") is not True):
        return {}
    units = (payload.get("final_units") or [])[-3:]
    projections = (entry.get("formal_next_segments") or [])[-2:]
    if len(units) != 3 or len(projections) != 2:
        return {}
    ids = [i for unit in units for i in (unit.get("segment_indices") or [])]
    if not _continuous(ids):
        return {}
    watch = (level.get("watch_segments") or [])[-len(ids):]
    if [r.get("idx") for r in watch] != ids:
        return {}
    # The final units are in watch coordinates. Bind them to the original
    # root identities now, before the display adapter trims its local lanes.
    roots = [i for r in watch for i in (r.get("source_root_l0_segment_indices") or [])]
    if len(roots) != len(watch) or not _continuous(roots):
        return {}
    fields = ("unit_type", "completion_state", "is_sure", "direction", "segment_indices",
              "final_unit_id", "boundary_pending_side", "recursive_projection_blocked")
    return {
        "units": [{k: u.get(k) for k in fields} for u in units],
        "projections": projections, "roots": roots,
        "revision": chain.get("revision"),
    }


def _end(row: Row, at: int):
    return parse_dt(row.get(f"t{at}")), as_float(row.get(f"p{at}"))


def _continuous(ids):
    return (isinstance(ids, (list, tuple)) and bool(ids) and all(type(i) is int for i in ids)
            and all(a + 1 == b for a, b in zip(ids, ids[1:])))


def _projected(leg, proof, unit, by_idx):
    ids = leg.get("source_level_local_indices") or []
    if (leg.get("is_sure") is not True or proof.get("is_sure") is not True
            or proof.get("confirmation_status") != "confirmed"
            or unit.get("unit_type") != "walk" or unit.get("is_sure") is not True
            or unit.get("completion_state") != "complete"
            or unit.get("recursive_projection_blocked") is True
            or proof.get("source_level") != "L0" or leg.get("source_level") != "L0"
            or not _continuous(ids) or len(ids) != leg.get("segment_count")
            or proof.get("source_level_local_indices") != unit["segment_indices"]
            or len(ids) != len(unit["segment_indices"])
            or not (unit["direction"] == segment_direction(leg) == segment_direction(proof))
            or type(unit.get("final_unit_id")) is not int
            or unit["final_unit_id"] != leg.get("source_final_unit_id")
            or unit["final_unit_id"] != proof.get("source_final_unit_id")
            or _end(proof, 1) != _end(leg, 1) or _end(proof, 2) != _end(leg, 2)):
        return False
    # Published local indices may be offset from watch indices. Compare the
    # canonical roots as well as the actual geometry, not the two ordinals.
    rows = [by_idx.get(i) for i in ids]
    if any(not r or r.get("is_sure") is not True for r in rows):
        return False
    roots = [i for r in rows for i in r.get("source_root_l0_segment_indices") or ()]
    return bool(
        _continuous(roots) and len(roots) == len(rows)
        and roots == leg.get("source_root_l0_segment_indices") == proof.get("source_root_l0_segment_indices")
        and _end(rows[0], 1) == _end(leg, 1) and _end(rows[-1], 2) == _end(leg, 2)
        and segment_low(leg) == segment_low(proof) == min(map(segment_low, rows))
        and segment_high(leg) == segment_high(proof) == max(map(segment_high, rows))
        and all(_end(a, 2) == _end(b, 1) and segment_direction(a) != segment_direction(b)
                for a, b in zip(rows, rows[1:]))
    )


def first_return_proof(window: Row | None, first: Row, departure: Row, target: Row, trend: Row):
    """The return may still be forming. An internal L0 turn cannot restart the count."""
    if (not window or not window.get("revision") or len(window.get("units") or ()) != 3
            or len(window.get("projections") or ()) != 2 or not window.get("roots")):
        return None
    units = window["units"]
    left, right, pending = units
    if (pending.get("unit_type") != "boundary_pending" or pending.get("is_sure") is not False
            or pending.get("boundary_pending_side") not in ("suffix", "both")
            or pending.get("completion_state") != "forming"
            or pending.get("direction") != segment_direction(target)
            or target.get("is_sure") is not False or target.get("source_level") != "L0"
            or target.get("preview_role") or target.get("observation_break_origin_side")
            or type(pending.get("final_unit_id")) is not int
            or target.get("source_final_unit_id") != pending["final_unit_id"]
            or _end(first, 2) != _end(departure, 1)
            or _end(departure, 2) != _end(target, 1)
            or not all(_continuous(u.get("segment_indices")) for u in units)
            or left["segment_indices"][-1] + 1 != right["segment_indices"][0]
            or right["segment_indices"][-1] + 1 != pending["segment_indices"][0]):
        return None
    lower = trend["_l0_source"]["segments"]
    by_idx = {r["idx"]: r for r in lower}
    if len(by_idx) != len(lower):
        return None
    for leg, projected, unit in zip((first, departure), window["projections"], (left, right)):
        if not _projected(leg, projected, unit, by_idx):
            return None
    start = departure["source_level_local_indices"][-1] + 1
    if (first["source_level_local_indices"][-1] + 1 != departure["source_level_local_indices"][0]
            or target.get("source_lane") not in ("formal", "watch")
            or target.get("source_start_segment_idx") != (
                start if target["source_lane"] == "formal" else pending["segment_indices"][0])):
        return None
    l0 = trend["l0"]
    inside = l0["l0_segments_inside_current_l1"]
    following = l0["post_target_l0_segments"]
    children = inside + following
    if (not inside or not l0.get("target_endpoint_bound")
            or not l0.get("post_target_source_contiguous")
            or _end(inside[-1], 2) != _end(target, 2)
            or len(children) != len(pending["segment_indices"])):
        return None
    roots = [i for r in children for i in r.get("source_root_l0_segment_indices") or ()]
    if (len(roots) != len(children) or not _continuous(roots)
            or window["roots"] != (first["source_root_l0_segment_indices"]
                                    + departure["source_root_l0_segment_indices"] + roots)
            or departure["source_root_l0_segment_indices"][-1] + 1 != roots[0]):
        return None
    return {
        "level": "L1", "ordinal": 1, "source": "v70_selected_l0_partition",
        "first_unit": left["final_unit_id"], "departure_unit": right["final_unit_id"],
        "return_unit": pending["final_unit_id"],
        "departure_end": str(_end(departure, 2)[0]), "departure_price": departure["p2"],
        "endpoint_time": str(_end(target, 2)[0]), "endpoint_price": target["p2"],
        "first_root": roots[0], "endpoint_root": roots[len(inside)-1],
    }
