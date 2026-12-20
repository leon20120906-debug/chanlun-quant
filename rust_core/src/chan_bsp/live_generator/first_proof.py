"""Bind a live first to its original evidence, independent of later bar closes."""
from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
from collections.abc import Mapping

from .common import as_float, parse_dt, segment_direction, segment_high, segment_low
from .expectations import _first_center_identity, _has_first_anchor, _same_price


def _time(row):
    return parse_dt(row.get("time") or row.get("datetime"))


def _leg(row):
    return (parse_dt(row.get("t1")), parse_dt(row.get("t2")),
            as_float(row.get("p1")), as_float(row.get("p2")), segment_direction(row))


def _connected(a, b):
    return (a[1] == b[0] and _same_price(a[3], b[2]) and a[4] != b[4])


def _original_parent(anchor, trend):
    """The original L2 may have settled at the exact recorded first since the last poll."""
    current = trend["l1"]
    boundary = current["scope_boundary"]
    start = parse_dt(anchor.get("parent_start"))
    index = anchor.get("parent_index")
    if start == boundary["start"] and index == boundary["l2_index"]:
        return current["recent_confirmed_segments"], current["active_centers"]
    last = trend.get("_last_complete_l2") or {}
    if (last.get("is_sure") is not True or last.get("idx") != index
            or parse_dt(last.get("t1")) != start
            or parse_dt(last.get("t2")) != boundary["start"]
            or boundary["start"] != parse_dt(anchor.get("leg_end"))
            or not _same_price(last.get("p2"), anchor.get("price"))
            or segment_direction(last) != anchor.get("direction")):
        return [], []
    source = trend["_l1_source"]
    centers = [c for c in source["centers"] if c.get("parent_segment_idx") == index
               and c.get("is_sure") is True and not c.get("watch_only")]
    return source["segments"], centers


def _identity(code, anchor, trend, bars):
    """Only original OHLC and geometry enter the digest. A preview can settle in place."""
    l1 = trend["l1"]
    scope = l1.get("scope_boundary") or {}
    if not scope.get("verified"):
        return None
    history, parent_centers = _original_parent(anchor, trend)
    legs = list(history)
    if l1.get("active_tail"):
        legs.append(l1["active_tail"])
    since, until = parse_dt(anchor.get("proof_start")), parse_dt(anchor.get("proof_end"))
    if not since or not until or not bars or since >= until:
        return None
    i = bisect_left(bars, since, key=_time)
    j = bisect_right(bars, until, key=_time)
    if j <= i or _time(bars[i]) != since or _time(bars[j - 1]) != until:
        return None
    # Last three legs at most: first, departure, first return.
    cutoff = anchor.get("observed_at")
    target = next((r for r in legs[-3:] if _has_first_anchor({code: anchor}, r, code, cutoff)), None)
    if target is None:
        return None
    idx = target["idx"]
    if legs[-1]["idx"] == idx + 2 and legs[-1].get("is_sure") is True:
        return None
    if any(a["idx"] + 1 != b["idx"] or not _connected(_leg(a), _leg(b))
           for a, b in zip(legs, legs[1:]) if a["idx"] >= idx):
        return None
    # Before the first return the original extreme must still hold. The
    # return itself has a stricter touch rule and its own invalidation event.
    if legs[-1]["idx"] < idx + 2:
        buy = code == "1B"
        for bar in bars[j:]:
            value = as_float(bar.get("low" if buy else "high"))
            if value is None or (value < anchor["price"] if buy else value > anchor["price"]):
                return None
    centers = [c for c in parent_centers if c["end_seg_idx"] < idx][-2:]
    if (len(centers) != 2 or centers[-1]["end_seg_idx"] != idx - 1
            or anchor.get("origin_center") != _first_center_identity(centers[-1])):
        return None
    start = centers[0]["start_seg_idx"]
    origin = [r for r in legs if start <= r["idx"] < idx]
    if [r["idx"] for r in origin] != list(range(start, idx)) or any(not r.get("is_sure") for r in origin):
        return None
    lower = trend["_l0_source"]
    t1, t2 = parse_dt(anchor["leg_start"]), parse_dt(anchor["leg_end"])
    units = []
    source_ranges = []
    for source in (*lower["segments"], *lower["preview_segments"]):
        leg = _leg(source)
        if leg[0] and leg[1] and t1 <= leg[0] < leg[1] <= t2:
            if leg[1] < t2 and source.get("is_sure") is not True:
                return None
            units.append(leg)
            source_ranges.append((segment_low(source), segment_high(source)))
    if (not units or units[0][0] != t1 or units[-1][1] != t2
            or not _same_price(units[0][2], anchor["start_price"])
            or not _same_price(units[-1][3], anchor["price"])
            or not all(_connected(a, b) for a, b in zip(units, units[1:]))):
        return None
    core = [(c["start_seg_idx"], c["end_seg_idx"], c["zd"], c["zg"], c["dd"], c["gg"])
            for c in centers]
    payload = [code, {k: v for k, v in anchor.items() if k != "proof_sha256"},
               core, [(_leg(r), segment_low(r), segment_high(r)) for r in origin], units, source_ranges]
    proof = hashlib.sha256(json.dumps(payload, default=str, sort_keys=True, allow_nan=False).encode())
    for n in range(i, j):
        row = bars[n]
        prices = tuple(as_float(row.get(k)) for k in ("open", "high", "low", "close"))
        if None in prices:
            return None
        proof.update(str((row.get("time") or row.get("datetime"), *prices)).encode())
    return proof.hexdigest()


def bind_first(code, anchor, trend, bars, warmup_start):
    scope = trend["l1"]["scope_boundary"]
    bound = dict(anchor, proof_start=warmup_start, proof_end=trend["latest_time"],
                 parent_start=scope["start"].isoformat(sep=" "), parent_index=scope["l2_index"])
    digest = _identity(code, bound, trend, bars)
    return dict(bound, proof_sha256=digest) if digest else None


def verified_firsts(prior, trend, bars):
    result = {}
    for code in ("1B", "1S"):
        first = prior.get(code)
        if not isinstance(first, Mapping) or not first.get("proof_sha256"):
            continue
        if first["proof_sha256"] == _identity(code, first, trend, bars):
            result[code] = first
            if parse_dt(first["leg_end"]) == trend["l1"]["scope_boundary"]["start"]:
                # Only the proven predecessor can cross this boundary. Its old
                # centers cannot seed any candidate in the new L2.
                history, _ = _original_parent(first, trend)
                predecessor = next((r for r in history[-3:] if _has_first_anchor(
                    {code: first}, r, code, first["observed_at"])), None)
                if predecessor is not None:
                    trend["_second_predecessor"] = predecessor
    return result
