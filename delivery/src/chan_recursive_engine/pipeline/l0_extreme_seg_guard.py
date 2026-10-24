"""V9: an initial directional-extreme atom cannot bridge later centers.

This is a relationship check, not a redefinition of any center membership.
The anchor is the candidate's FIRST atom, with its p1 at the candidate's
origin-side extreme (up: minimum; down: maximum). It need not span the candidate.
Only the SECOND and later centers of ONE selected complete role interpretation
are compared with that atom. Every price is recomputed from this layer's p1/p2.
Legacy/ver8 callers do not invoke this policy.
"""
from __future__ import annotations

from math import isfinite
from typing import Any, Mapping, Sequence

INITIAL_EXTREME_OVERLAP_FAILURE = "later_center_overlaps_initial_extreme_segment"
INITIAL_EXTREME_OVERLAP_POLICY = "later_member_ddgg_disjoint_from_initial_directional_extreme_atom"
_ENDPOINT_EPSILON = 1e-10  # Existing endpoint equality only, not DD/GG tolerance.


def initial_extreme_segment_witnesses(
    rows: Sequence[Mapping[str, Any]],
    centers: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return overlaps in this role chain; never inherit another chain's facts.

    Relative offsets refer to sorted current-layer input rows. Invalid members
    raise rather than supplying a false clean witness. Center dd/gg, member_count,
    cached passed flags, and lower-layer high/low envelopes are NOT trusted.
    DD/GG contact counts as intersection, with no extra price tolerance.
    """
    if len(rows) < 3 or len(centers) < 2:
        return []
    ordered = sorted(rows, key=lambda r: int(r["idx"]))
    prices = [(float(r["p1"]), float(r["p2"])) for r in ordered]
    if not all(isfinite(p) for pair in prices for p in pair):
        raise ValueError("non-finite same-level price")
    s, first_end = prices[0]
    if s == first_end:
        return []
    direction = "up" if first_end > s else "down"
    low = min(min(pair) for pair in prices)
    high = max(max(pair) for pair in prices)
    required = low if direction == "up" else high
    if abs(s - required) > _ENDPOINT_EPSILON:
        return []
    s_low, s_high = min(s, first_end), max(s, first_end)
    members: list[tuple[list[int], Mapping[str, Any]]] = []
    for center in centers:
        offsets = [int(i) for i in center.get("member_relative_offsets") or []]
        if not offsets or len(set(offsets)) != len(offsets):
            raise ValueError("missing or duplicate center members")
        if any(i < 0 or i >= len(ordered) for i in offsets):
            raise ValueError("center member outside candidate")
        members.append((sorted(offsets), center))
    members.sort(key=lambda item: item[0][0])
    result: list[dict[str, Any]] = []
    for ordinal, (offsets, center) in enumerate(members[1:], 2):
        dd = min(min(prices[i]) for i in offsets)
        gg = max(max(prices[i]) for i in offsets)
        intersection_low, intersection_high = max(s_low, dd), min(s_high, gg)
        if intersection_low > intersection_high:
            continue
        relation = ("touch" if intersection_low == intersection_high else
                    "contained_by_segment" if s_low <= dd and gg <= s_high else
                    "segment_contained_by_center" if dd <= s_low and s_high <= gg else
                    "partial_overlap")
        result.append({
            "rule": INITIAL_EXTREME_OVERLAP_FAILURE,
            "policy": INITIAL_EXTREME_OVERLAP_POLICY,
            "walk_direction": direction,
            "initial_segment_idx": int(ordered[0]["idx"]),
            "initial_segment_prices": [s, first_end],
            "initial_segment_range": [s_low, s_high],
            "initial_origin_is_directional_extreme": True,
            "initial_segment_fullspan": abs(s_low-low) <= _ENDPOINT_EPSILON and abs(s_high-high) <= _ENDPOINT_EPSILON,
            "center_ordinal": ordinal,
            "center_member_indices": [int(ordered[i]["idx"]) for i in offsets],
            "center_member_relative_offsets": offsets,
            "center_member_dd_gg": [dd, gg],
            "intersection": [intersection_low, intersection_high],
            "relation": relation,
            "price_source": "current_layer_p1_p2_not_descendant_envelope",
        })
    return result
