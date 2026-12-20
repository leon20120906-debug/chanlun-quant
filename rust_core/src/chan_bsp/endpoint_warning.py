"""Revocable L1/L0 segment-divergence warnings at a native stroke endpoint.

The classifier remains the sole owner of L1 direction and scope. This
observation neither promotes a pending segment nor creates a formal BSP.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from math import isclose, isfinite
from typing import Any, Mapping, Sequence

from chan_bsp.macd import completed_leg_directional_macd_area_proxy, strict_segment_macd_divergence
from chan_bsp.outer_intervals import center_range_violations, complete_outer_intervals, interval_span
from chan_bsp.first_class import _center_relation
from chan_recursive_engine.pipeline.final_walk_audit import _v2_complete_walk_centers
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.pending_segment_preview import pending_segment_preview
from chan_recursive_engine.pipeline.same_level_delivery import _parent_role_center
from chan_recursive_engine.production_api import canonical_revision
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx

Row = Mapping[str, Any]


def _time(value: Any) -> str:
    return str(value or "").replace(".", "-").replace("T", " ")


def _price_matches(a: Any, b: Any) -> bool:
    try:
        return isfinite(float(a)) and isclose(float(a), float(b), rel_tol=0.0, abs_tol=1e-8)
    except (TypeError, ValueError, OverflowError):
        return False


def _direction(row: Row) -> str:
    return str(row.get("direction") or row.get("dir") or "").lower()


def _same_leg(left: Row, right: Row) -> bool:
    return all(_time(left.get(k)) == _time(right.get(k)) for k in ("t1", "t2")) and all(
        _price_matches(left.get(k), right.get(k)) for k in ("p1", "p2")
    )


def _connected(left: Row, right: Row) -> bool:
    return _time(left.get("t2")) == _time(right.get("t1")) and _price_matches(left.get("p2"), right.get("p1"))


def _stroke_endpoint(leg: Row, terminal: Row, bars: Sequence[Row]) -> dict | None:
    """Bind the physical segment, contiguous member pens and one confirmed fractal."""
    native = [r for r in terminal.get("segments") or () if _same_leg(leg, r)]
    if len(native) != 1 or _direction(native[0]) != _direction(leg):
        return None
    parent = native[0]
    members = parent.get("constituent_stroke_indices") or ()
    if len(members) < 3 or list(members) != list(range(members[0], members[-1] + 1)):
        return None
    member_set = set(members)
    chain = [p for p in terminal.get("strokes") or () if p.get("idx") in member_set]
    if ([p.get("idx") for p in chain] != list(members)
            or any(p.get("is_virtual") is not False or p.get("is_sure") is not True for p in chain)
            or any(not _connected(a, b) or _direction(a) == _direction(b) for a, b in zip(chain, chain[1:]))):
        return None
    start, end = chain[0], chain[-1]
    if (start["begin_bar_idx"] != parent["begin_bar_idx"] or end["end_bar_idx"] != parent["end_bar_idx"]
            or _time(start["t1"]) != _time(parent["t1"]) or _time(end["t2"]) != _time(parent["t2"])
            or not _price_matches(start["p1"], parent["p1"]) or not _price_matches(end["p2"], parent["p2"])
            or _direction(end) != _direction(leg)):
        return None
    offset = int(leg["end_idx"]) - int(parent["end_bar_idx"])
    if offset != int(leg["begin_idx"]) - int(parent["begin_bar_idx"]):
        return None
    for pen in chain:
        side = _direction(pen)
        first = int(pen["begin_bar_idx"]) + offset
        last = int(pen["end_bar_idx"]) + offset
        if not 0 <= first < last < len(bars) or side not in {"up", "down"}:
            return None
        if (_time(bars[first]["time"]) != _time(pen["t1"]) or _time(bars[last]["time"]) != _time(pen["t2"])
                or not _price_matches(bars[first]["low" if side == "up" else "high"], pen["p1"])
                or not _price_matches(bars[last]["high" if side == "up" else "low"], pen["p2"])):
            return None
    buy = _direction(leg) == "down"
    kind, price_key = ("bottom", "low") if buy else ("top", "high")
    matches = [f for f in terminal.get("fractals") or () if f.get("idx") == end["end_klc_idx"]
               and f.get("type") == kind and f.get("confirmed") is True]
    if len(matches) != 1:
        return None
    fx = matches[0]
    middle, right = fx["middle"], fx["right"]
    bar = int(end["end_bar_idx"])
    formed = int(fx["formed_at_bar_idx"])
    if (not int(middle["raw_begin_bar_idx"]) <= bar <= int(middle["raw_end_bar_idx"]) < formed
            or int(right["raw_end_bar_idx"]) != formed or not 0 <= formed + offset < len(bars)
            or not _price_matches(middle[price_key], leg["p2"])):
        return None
    return {"type": kind, "time": str(bars[formed + offset]["closed_at"]), "terminal_pen": int(end["idx"]),
            "segment_t1": _time(leg["t1"]), "segment_t2": _time(leg["t2"]), "member_count": len(chain)}


def _segment_comparison(previous: Row, current: Row, bars: Sequence[Row], macd: Sequence[Row]) -> dict | None:
    direction = _direction(current)
    if (direction != _direction(previous) or direction not in {"up", "down"}
            or _time(previous["t2"]) > _time(current["t1"])):
        return None
    old, new = float(previous["p2"]), float(current["p2"])
    if not (new > old if direction == "up" else new < old):
        return None
    # Indices here label a private comparison pair. Source geometry remains unchanged.
    pair = [{**source, "idx": i, "direction": direction, "t1": _time(source["t1"]),
             "t2": _time(source["t2"])} for i, source in enumerate((previous, current), 1)]
    metrics = build_segment_macd_metrics_by_idx(segments=pair, klines=bars, macd_rows=macd)
    if len(metrics) != 2 or not all(m.get("macd_interval_source_complete") and m.get("macd_interval_line_values_complete") for m in metrics.values()):
        return None
    result = strict_segment_macd_divergence(metrics[1], metrics[2], direction=direction)
    if result.get("strict_macd_divergence") is not True:
        return None
    return {"a_t1": _time(previous["t1"]), "a_t2": _time(previous["t2"]),
            "c_t1": _time(current["t1"]), "c_t2": _time(current["t2"]),
            "a_area": result["previous_leg_macd_area"], "c_area": result["current_leg_macd_area"]}


def _live_parent(bundle: Row, roots: Sequence[Row]) -> tuple[Row, list[Row]] | None:
    levels = bundle["levels"]
    context = (bundle.get("manifest") or {}).get("coordinate_context") or {}
    units = [u for u in context.get("formal", {}).get("levels", {}).get("L1", {}).get("final_units", ())
             if u.get("unit_type") == "boundary_pending" and u.get("boundary_pending_side") in {"suffix", "both"}]
    if len(units) != 1:
        return None
    unit = units[0]
    indices = list(unit.get("segment_indices") or ())
    l1 = levels["L1"].get("segments") or []
    if not indices or not l1 or indices[-1] != l1[-1].get("idx"):
        return None
    atoms = [r for r in l1 if indices[0] <= r["idx"] <= indices[-1]]
    if [r["idx"] for r in atoms] != indices or any(r.get("is_sure") is not True for r in atoms):
        return None
    # Reconstruct the forming swing(s) from the same fixed parent start and
    # actually observed L0 prices as the recursive preview. Never edit final_units.
    swings = pending_segment_preview(
        source_level="L0", parent_level="L1", formal_rows=levels["L0"].get("segments") or [],
        watch_rows=roots, parent_rows=l1, root_rows=roots, coordinate_context=context, color="")
    if not swings:
        return None
    next_root = int(atoms[-1]["source_root_l0_segment_indices"][-1]) + 1
    physical = {r["idx"]: r for r in roots}
    for swing in swings:
        if not _connected(atoms[-1], swing) or _direction(atoms[-1]) == _direction(swing):
            return None
        members: list[Row] = []
        while next_root in physical and _time(physical[next_root]["t2"]) <= _time(swing["t2"]):
            members.append(physical[next_root])
            next_root += 1
        if (not members or _time(members[0]["t1"]) != _time(swing["t1"])
                or not _price_matches(members[0]["p1"], swing["p1"])
                or _time(members[-1]["t2"]) != _time(swing["t2"])
                or not _price_matches(members[-1]["p2"], swing["p2"])
                or any(not _connected(a, b) for a, b in zip(members, members[1:]))):
            return None
        atoms.append({**swing, "idx": atoms[-1]["idx"] + 1, "is_sure": False,
                      "t1": _time(swing["t1"]), "t2": _time(swing["t2"]),
                      "low": min(float(r["low"]) for r in members), "high": max(float(r["high"]) for r in members),
                      "source_root_l0_segment_indices": [r["idx"] for r in members]})
    return unit, atoms


def detect_endpoint_warning(*, bundle: Row, terminal: Row | None, bars: Sequence[Row],
                            macd: Sequence[Row], symbol: str, base_level: str) -> tuple[dict | None, str]:
    """Evaluate a revocable first-point setup using only the current closed prefix."""
    if not terminal or not bars or not macd:
        return None, "closed_market_or_native_evidence_missing"
    if (_time(terminal.get("as_of_bar_time")) != _time(bars[-1]["time"])
            or _time(terminal.get("as_of_close_time")) != _time(bars[-1]["closed_at"])):
        return None, "native_market_frontier_mismatch"
    roots = (bundle.get("watch_segments_by_level") or {}).get("L0") or []
    if len(roots) < 3:
        return None, "l0_triplet_missing"
    a, middle, c = roots[-3:]
    direction = _direction(c)
    if (not _connected(a, middle) or not _connected(middle, c) or _direction(a) != direction
            or _direction(middle) == direction):
        return None, "l0_triplet_disconnected"
    fractal = _stroke_endpoint(c, terminal, bars)
    if not fractal:
        return None, "terminal_pen_fractal_unconfirmed"
    low_side = direction == "down"
    # A fresh extreme beyond the candidate withdraws the old warning even if
    # the structural producer still reports yesterday's terminal segment.
    if any((float(bar["low"]) < c["p2"] if low_side else float(bar["high"]) > c["p2"])
           for bar in bars[int(c["end_idx"]) + 1:]):
        return None, "endpoint_breached"
    lower = _segment_comparison(a, c, bars, macd)
    if not lower:
        return None, "l0_strict_macd_divergence_missing"
    current = _live_parent(bundle, roots)
    if not current:
        return None, "forming_l1_parent_unbound"
    unit, atoms = current
    leg = atoms[-1]
    if (_direction(unit) != direction or _direction(leg) != direction or not _connected(atoms[-2], leg)
            or _time(leg["t2"]) != _time(c["t2"]) or not _price_matches(leg["p2"], c["p2"])
            or not {r["idx"] for r in (a, middle, c)}.issubset(leg["source_root_l0_segment_indices"])):
        return None, "l0_outside_forming_l1_end"
    selected = _v2_complete_walk_centers(
        unit, indices=[r["idx"] for r in atoms], rows=list(atoms), policy="ver9",
        third_bsp_context=L0ThirdBspContext(atoms, protect_origin_prefix=True),
        preserve_non_extreme_front_members=True)
    if not selected or len(selected[0]) < 2:
        return None, "two_live_l1_centers_unavailable"
    centers = [_parent_role_center(r, direction=direction, last_child_idx=leg["idx"]) for r in selected[0]]
    prev, now = centers[-2:]
    by_idx = {r["idx"]: r for r in atoms}
    if _center_relation(prev, now) != direction or center_range_violations(centers, by_idx):
        return None, "l1_centers_not_separated"
    try:
        a_rows, c_rows = complete_outer_intervals(prev, now, by_idx, direction=direction)
        a_span, c_span = (interval_span(group, direction=direction) for group in (a_rows, c_rows))
    except ValueError:
        return None, "l1_full_intervals_unbound"
    extreme = "low" if low_side else "high"
    if c_rows[-1]["idx"] != leg["idx"] or not _price_matches(c_span[extreme], c["p2"]):
        return None, "l1_exit_extreme_mismatch"
    if not (c_span[extreme] < a_span[extreme] if low_side else c_span[extreme] > a_span[extreme]):
        return None, "l1_prior_extreme_unbroken"
    middle_rows = [by_idx[i] for i in now["segment_indices"]]
    metrics = build_segment_macd_metrics_by_idx(segments=[a_span, *middle_rows, c_span], klines=bars, macd_rows=macd)
    if len(metrics) != len(middle_rows) + 2 or any(not m["macd_interval_source_complete"]
            or not m["macd_interval_line_values_complete"] for m in metrics.values()):
        return None, "l1_macd_interval_incomplete"
    # Use the same outer A/C area and zero-axis contract as the official first-class
    # producer. The L0 locator has its own stricter DIF/DEA contract above.
    evidence = completed_leg_directional_macd_area_proxy(
        metrics[a_span["idx"]], metrics[c_span["idx"]], direction=direction,
        center_metrics=[metrics[r["idx"]] for r in middle_rows])
    if not evidence.get("macd_area_shrink"):
        return None, "l1_directional_area_did_not_shrink"
    if not (evidence.get("zero_axis_pullback") or {}).get("passed"):
        return None, "center_zero_axis_pullback_missing"
    outer = {"a_t1": a_span["t1"], "a_t2": a_span["t2"], "c_t1": c_span["t1"], "c_t2": c_span["t2"],
             "a_area": evidence["previous_leg_macd_area"], "c_area": evidence["current_leg_macd_area"]}
    side = "buy" if low_side else "sell"
    token = canonical_revision([symbol.strip().upper(), base_level.strip().upper(), "l1_endpoint_warning",
                                side, _time(c["t2"]), float(c["p2"])])
    return {"event_id": "watch-" + token[7:], "alert_token": token, "target_level": "L1", "side": side,
            "bsp_code": "1B" if low_side else "1S", "state": "WARNING", "formal_bsp": False,
            "revocable": True, "replay_only": False, "execution_allowed": False, "event_time": _time(c["t2"]),
            "event_price": c["p2"], "warning_reason": "forming_l1_l0_divergence_with_confirmed_endpoint_fractal",
            "fractal": fractal, "divergence": {"L1": outer, "L0": lower},
            "l1_center_count": len(centers), "center_zero_axis_pullback": True}, "ready"


def reconcile_endpoint_warning(
    candidate: Row | None, *, prior: Row | None, transition: str, cutoff: str, price: float,
    expire_minutes: int, formal: Sequence[Row] = (),
) -> tuple[dict, list[dict]]:
    """Only a transition actually observed after the baseline may raise an alert."""
    previous = dict(prior or {}) if transition in {"same", "append"} else {}
    ready = previous.get("initialized") is True
    seen = set(previous.get("seen") or ())
    active = previous.get("active") or {}
    current: dict = {}
    if candidate:
        token = str(candidate["event_id"])
        still_active = active.get("event_id") == token
        promoted = any(m.get("side") == candidate["side"] and _time(m.get("event_time")) == candidate["event_time"]
                       and _price_matches(m.get("event_price"), candidate["event_price"]) for m in formal)
        if not promoted and still_active:
            age = datetime.fromisoformat(cutoff) - datetime.fromisoformat(active["signal_time"])
            if timedelta(0) <= age <= timedelta(minutes=expire_minutes):
                current = dict(active)
        elif not promoted and ready and transition == "append" and token not in seen:
            current = {**candidate, "signal_time": cutoff, "signal_price": price, "alert_eligible": True,
                       "evidence_time": cutoff}
        seen.add(token)
    state = {"initialized": True, "seen": sorted(seen), "active": current}
    return state, [current] if current else []

