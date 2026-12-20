"""Shared normalization, bounded right-edge slicing, and tail-only MACD helpers.

This module intentionally avoids full-history scanning. All helpers operate on
the bounded rightmost structures of a V70 (or compatible Ver9) delivery bundle
or lightweight MT5/A-share segment/center payloads.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Mapping, Sequence

from chan_recursive_engine.signals.indicators.macd import (
    compute_macd_rows,
    parse_time_key,
)


SCHEMA_VERSION = "chan_live_bsp_snapshot_v1"
# The MT5 cursor and the stock ledger have separate eligibility rules.
STOCK_RULES_REVISION = "chan-v70-live-bsp-strict-endpoint-v7"
RULES_REVISION = "chan-v70-live-bsp-current-v9"

# Default MACD warm-up bars before the earliest right-edge segment timestamp.
# With fast=24, slow=52, signal=18, 300 bars gives <1e-5 EMA convergence error
# while avoiding recalculating 100,000+ historical bars.
DEFAULT_MACD_WARMUP_BARS = 320


def as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result):
        return None
    return result


def as_int(value: Any, default: int = -1) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    parsed = parse_time_key(text)
    if parsed is not None:
        return parsed
    cleaned = text.replace("T", " ").replace("Z", "")
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y.%m.%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M",
    ):
        try:
            return datetime.strptime(cleaned[:19], fmt)
        except ValueError:
            continue
    return None


def fmt_dt(dt: datetime | None, fallback: str = "") -> str:
    if dt is None:
        return str(fallback or "")
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def evidence_cutoff(native: Mapping[str, Any] | None, opened: datetime | None) -> datetime | None:
    """Fractals are confirmed at the close, while geometry uses bar open timestamps."""
    if opened is None or not native or parse_dt(native.get("as_of_bar_time")) != opened:
        return opened
    return parse_dt(native.get("as_of_close_time")) or opened


def segment_direction(row: Mapping[str, Any]) -> str:
    raw = str(row.get("direction") or row.get("dir") or "").strip().lower()
    if raw in {"up", "down"}:
        return raw
    p1 = as_float(row.get("p1"))
    p2 = as_float(row.get("p2"))
    if p1 is not None and p2 is not None and p1 != p2:
        return "up" if p2 > p1 else "down"
    return ""


def segment_idx(row: Mapping[str, Any], fallback: int = -1) -> int:
    for key in ("idx", "segment_idx", "seg_idx"):
        val = as_int(row.get(key), -1)
        if val >= 0:
            return val
    name = str(row.get("name") or "").strip()
    if name.startswith("seg") and name[3:].isdigit():
        return int(name[3:])
    return fallback


def segment_low(row: Mapping[str, Any]) -> float | None:
    vals = [as_float(row.get(k)) for k in ("p1", "p2", "low")]
    finite = [v for v in vals if v is not None]
    return min(finite) if finite else None


def segment_high(row: Mapping[str, Any]) -> float | None:
    vals = [as_float(row.get(k)) for k in ("p1", "p2", "high")]
    finite = [v for v in vals if v is not None]
    return max(finite) if finite else None


def segment_roots(row: Mapping[str, Any]) -> list[int]:
    raw = row.get("source_root_l0_segment_indices")
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes, bytearray)):
        out = [as_int(v, -1) for v in raw]
        out = [v for v in out if v >= 0]
        if out:
            return out
    return []


def normalize_segment(row: Mapping[str, Any], fallback_idx: int) -> dict[str, Any]:
    idx = segment_idx(row, fallback_idx)
    p1 = as_float(row.get("p1"))
    p2 = as_float(row.get("p2"))
    low = segment_low(row)
    high = segment_high(row)
    direction = segment_direction(row)
    t1 = str(row.get("t1") or "")
    t2 = str(row.get("t2") or "")
    out = dict(row)
    out["idx"] = idx
    out["direction"] = direction
    out["p1"] = p1
    out["p2"] = p2
    out["low"] = low
    out["high"] = high
    out["t1"] = t1
    out["t2"] = t2
    out["t1_dt"] = parse_dt(t1)
    out["t2_dt"] = parse_dt(t2)
    out["is_sure"] = bool(row.get("is_sure", False))
    return out


def normalize_center(row: Mapping[str, Any], fallback_idx: int) -> dict[str, Any]:
    out = dict(row)
    c_idx = as_int(row.get("center_idx"), as_int(row.get("center_id"), fallback_idx))
    start_idx = as_int(row.get("start_seg_idx"), -1)
    end_idx = as_int(row.get("end_seg_idx"), -1)
    members = row.get("segment_indices")
    if not isinstance(members, list) or not members:
        if start_idx >= 0 and end_idx >= start_idx:
            members = list(range(start_idx, end_idx + 1))
        else:
            members = []
    else:
        members = [as_int(v, -1) for v in members if as_int(v, -1) >= 0]
    seg_count = as_int(row.get("segment_count"), len(members))
    zd = as_float(row.get("zd"))
    zg = as_float(row.get("zg"))
    dd = as_float(row.get("dd"))
    if dd is None:
        dd = as_float(row.get("range_low"))
    if dd is None:
        dd = zd
    gg = as_float(row.get("gg"))
    if gg is None:
        gg = as_float(row.get("range_high"))
    if gg is None:
        gg = zg

    out["center_idx"] = c_idx
    out["start_seg_idx"] = start_idx
    out["end_seg_idx"] = end_idx
    out["segment_indices"] = members
    out["segment_count"] = seg_count
    out["zd"] = zd
    out["zg"] = zg
    out["dd"] = dd
    out["gg"] = gg
    out["start_dt"] = parse_dt(row.get("start_time"))
    out["end_dt"] = parse_dt(row.get("end_time"))
    out["is_sure"] = bool(row.get("is_sure", False))
    out["watch_only"] = bool(
        row.get("watch_only")
        or str(row.get("lifecycle_state") or "") == "LIVE_TAIL_OPEN"
        or not out["is_sure"]
    )
    out["parent_direction"] = str(row.get("parent_direction") or "").strip().lower()
    out["parent_segment_idx"] = as_int(
        row.get("parent_segment_idx"),
        as_int(row.get("parent_trend_id"), -1),
    )
    return out


def fixed_origin_observation(level: Mapping[str, Any]) -> bool:
    """V70.0.1 preserves an observation suffix without granting confirmation rights."""
    if level.get("fixed_origin_observation") is True:
        return True
    entry = (level.get("authoritative_chain_evidence") or {}).get("entry") or {}
    units = (entry.get("payload") or {}).get("final_units") or []
    return bool(units and ("fixed_origin_break_wait" in units[-1]
                           or units[-1].get("boundary_pending_reason") == "fixed_origin_break_wait"))


def extract_level_data(
    bundle: Mapping[str, Any],
    level: str,
    *,
    max_tail_segments: int | None = 32,
    max_tail_centers: int | None = 12,
) -> dict[str, list[dict[str, Any]]]:
    """Extract only bounded rightmost segments/centers/previews for one level.

    Supports both full V70 authoritative bundles (``levels`` +
    ``centers_by_level`` + ``watch_centers_by_level`` + ``mt5_segments_by_level``)
    and lightweight exported MT5 JSON dicts.
    """
    lv = str(level).upper()
    levels_map = bundle.get("levels") or {}
    mt5_segs_map = bundle.get("mt5_segments_by_level") or {}
    mt5_centers_map = bundle.get("mt5_centers_by_level") or {}
    centers_map = bundle.get("centers_by_level") or {}
    watch_centers_map = bundle.get("watch_centers_by_level") or {}

    raw_segs: list[Mapping[str, Any]] = []
    raw_preview_segs: list[Mapping[str, Any]] = []
    raw_watch_segs: list[Mapping[str, Any]] = []
    if isinstance(levels_map, Mapping) and isinstance(levels_map.get(lv), Mapping):
        lv_entry = levels_map[lv]
        raw_segs = list(lv_entry.get("segments") or [])
        raw_preview_segs = list(lv_entry.get("preview_segments") or [])
        if isinstance(lv_entry.get("watch_segments"), list):
            raw_watch_segs = list(lv_entry["watch_segments"])
    if not raw_preview_segs and isinstance(mt5_segs_map, Mapping):
        m_entry = mt5_segs_map.get(lv)
        if isinstance(m_entry, Mapping):
            if not raw_segs:
                raw_segs = list(m_entry.get("segments") or [])
            raw_preview_segs = list(m_entry.get("preview_segments") or [])
    if raw_watch_segs and (lv == "L0" or not raw_preview_segs):
        # Compact bundles may omit the explicit MT5 preview lane. Preserve the
        # whole unconfirmed physical suffix; taking only its last row can drop
        # the target extreme and leave a later counter-move in its place.
        suffix_start = len(raw_watch_segs)
        while suffix_start > 0 and raw_watch_segs[suffix_start - 1].get("is_sure") is False:
            suffix_start -= 1
        suffix = raw_watch_segs[suffix_start:]
        if not raw_preview_segs:
            raw_preview_segs = suffix
        elif lv == "L0" and len(suffix) == len(raw_preview_segs) and all(
            s.get("idx") == p.get("source_start_segment_idx")
            and parse_dt(s.get("t1")) == parse_dt(p.get("t1"))
            and parse_dt(s.get("t2")) == parse_dt(p.get("t2"))
            and s.get("p1") == p.get("p1") and s.get("p2") == p.get("p2")
            for s, p in zip(suffix, raw_preview_segs)
        ):
            # MT5's drawing rows have endpoints only. Keep source wicks and roots.
            raw_preview_segs = [{**p, **s} for s, p in zip(suffix, raw_preview_segs)]

    raw_centers: list[Mapping[str, Any]] = []
    raw_preview_centers: list[Mapping[str, Any]] = []
    if isinstance(centers_map, Mapping) and centers_map.get(lv) is not None:
        c_entry = centers_map[lv]
        if isinstance(c_entry, Mapping):
            raw_centers = list(c_entry.get("centers") or [])
            raw_preview_centers = list(c_entry.get("preview_centers") or [])
        elif isinstance(c_entry, list):
            raw_centers = list(c_entry)
    if isinstance(watch_centers_map, Mapping) and watch_centers_map.get(lv) is not None:
        wc_entry = watch_centers_map[lv]
        if isinstance(wc_entry, Mapping):
            raw_preview_centers.extend(list(wc_entry.get("centers") or []))
        elif isinstance(wc_entry, list):
            raw_preview_centers.extend(list(wc_entry))
    if isinstance(mt5_centers_map, Mapping) and isinstance(mt5_centers_map.get(lv), Mapping):
        mc_entry = mt5_centers_map[lv]
        if not raw_centers:
            raw_centers = list(mc_entry.get("centers") or [])
        if not raw_preview_centers:
            raw_preview_centers = list(mc_entry.get("preview_centers") or [])

    # Slice strictly to the bounded rightmost window (never scan ancient history)
    start_seg_offset = 0 if max_tail_segments is None else max(0, len(raw_segs) - max_tail_segments)
    tail_segs = [
        normalize_segment(row, start_seg_offset + i + 1)
        for i, row in enumerate(raw_segs[start_seg_offset:])
        if isinstance(row, Mapping)
    ]
    # The MT5 view is sliced to the last 16/24/... rows before it arrives.
    # An unnumbered pending leg follows the last global segment, not the slice length.
    last_idx = tail_segs[-1]["idx"] if tail_segs else len(raw_segs)
    preview_segs = []
    for row in raw_preview_segs:
        if not isinstance(row, Mapping):
            continue
        fallback = last_idx + 1
        normalized_row = row
        if lv == "L0" and row.get("source_level") == "L0":
            fallback = as_int(row.get("source_start_segment_idx"), fallback)
            normalized_row = {**row, "idx": fallback}
        preview_segs.append(normalize_segment(normalized_row, fallback))
        last_idx = preview_segs[-1]["idx"]

    start_c_offset = 0 if max_tail_centers is None else max(0, len(raw_centers) - max_tail_centers)
    tail_centers = [
        nc
        for i, row in enumerate(raw_centers[start_c_offset:])
        if isinstance(row, Mapping)
        for nc in (normalize_center(row, start_c_offset + i + 1),)
        if nc["segment_count"] >= 3
    ]
    # Deduplicate preview centers by (start_seg_idx, end_seg_idx, zd, zg)
    # and skip 1-segment pre-center placeholders (segment_count < 3).
    seen_pc: set[tuple[Any, ...]] = set()
    preview_centers: list[dict[str, Any]] = []
    for i, row in enumerate((raw_preview_centers if max_tail_centers is None else raw_preview_centers[-max_tail_centers:])):
        if not isinstance(row, Mapping):
            continue
        nc = normalize_center(row, i + 1)
        if nc["segment_count"] < 3:
            continue
        sig = (nc["start_seg_idx"], nc["end_seg_idx"], nc["zd"], nc["zg"])
        if sig in seen_pc:
            continue
        seen_pc.add(sig)
        preview_centers.append(nc)

    return {
        "segments": tail_segs,
        "preview_segments": preview_segs,
        "centers": tail_centers,
        "preview_centers": preview_centers,
        "total_segment_count": len(raw_segs),
        "total_center_count": len(raw_centers),
    }


def extract_tail_klines_and_macd(
    klines: Sequence[Mapping[str, Any]],
    *,
    earliest_needed_dt: datetime | None,
    warmup_bars: int = DEFAULT_MACD_WARMUP_BARS,
    prebuilt_macd_rows: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Slice only the right-edge K-lines needed for tail nesting & MACD.

    Returns ``(tail_klines, tail_macd_rows, start_bar_offset)``.
    If ``prebuilt_macd_rows`` aligned with ``klines`` is provided, slices it
    directly in O(1); otherwise computes MACD ONLY on the bounded tail slice
    (with EMA warm-up bars).
    """
    n = len(klines)
    if n == 0:
        return [], [], 0

    start_idx = 0
    if earliest_needed_dt is not None:
        # Binary search for earliest_needed_dt on sorted klines
        lo, hi = 0, n - 1
        found = n - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            mid_dt = parse_dt(klines[mid].get("time") or klines[mid].get("datetime"))
            if mid_dt is not None and mid_dt >= earliest_needed_dt:
                found = mid
                hi = mid - 1
            else:
                lo = mid + 1
        start_idx = max(0, found - max(0, int(warmup_bars)))
    else:
        start_idx = max(0, n - max(1000, int(warmup_bars)))

    tail_klines = [dict(row) for row in klines[start_idx:]]
    for local_i, row in enumerate(tail_klines):
        row["_global_bar_idx"] = start_idx + local_i
        row["_dt"] = parse_dt(row.get("time") or row.get("datetime"))

    if prebuilt_macd_rows is not None and len(prebuilt_macd_rows) == n:
        tail_macd = [dict(row) for row in prebuilt_macd_rows[start_idx:]]
        for row in tail_macd:
            if not isinstance(row.get("time_key"), datetime):
                row["time_key"] = parse_dt(row.get("time") or row.get("time_key"))
        return tail_klines, tail_macd, start_idx

    tail_macd = compute_macd_rows(tail_klines)
    return tail_klines, tail_macd, start_idx


def compute_interval_macd_metrics(
    macd_rows: Sequence[Mapping[str, Any]],
    *,
    t1_dt: datetime | None,
    t2_dt: datetime | None,
    require_full_span: bool = False,
) -> dict[str, Any]:
    """Compute directional MACD area/peak/DIF/DEA metrics for one time span."""
    if not macd_rows or t1_dt is None or t2_dt is None or t2_dt < t1_dt:
        return {"available": False, "bar_count": 0}

    pos_area = 0.0
    neg_area = 0.0
    pos_peak = 0.0
    neg_peak_abs = 0.0
    dif_vals: list[float] = []
    dea_vals: list[float] = []
    hist_vals: list[float] = []
    first_dt = last_dt = None

    for row in macd_rows:
        dt = row.get("time_key")
        if not isinstance(dt, datetime):
            dt = parse_dt(row.get("time"))
        if dt is None or dt < t1_dt or dt > t2_dt:
            continue
        hist = as_float(row.get("macd"))
        dif = as_float(row.get("dif"))
        dea = as_float(row.get("dea"))
        if hist is None or dif is None or dea is None:
            if require_full_span:
                return {"available": False, "bar_count": 0}
            continue
        if require_full_span:
            if last_dt is not None and dt <= last_dt:
                return {"available": False, "bar_count": 0}
            first_dt = first_dt or dt
            last_dt = dt
        hist_vals.append(hist)
        dif_vals.append(dif)
        dea_vals.append(dea)
        if hist > 0.0:
            pos_area += hist
            if hist > pos_peak:
                pos_peak = hist
        elif hist < 0.0:
            abs_h = abs(hist)
            neg_area += abs_h
            if abs_h > neg_peak_abs:
                neg_peak_abs = abs_h

    if not hist_vals or (require_full_span and (first_dt != t1_dt or last_dt != t2_dt or first_dt == last_dt)):
        return {"available": False, "bar_count": 0}

    return {
        "available": True,
        "bar_count": len(hist_vals),
        "positive_area": round(pos_area, 8),
        "negative_area": round(neg_area, 8),
        "macd_positive_peak": round(pos_peak, 8),
        "macd_negative_peak_abs": round(neg_peak_abs, 8),
        "dif_high": round(max(dif_vals), 8),
        "dif_low": round(min(dif_vals), 8),
        "dea_high": round(max(dea_vals), 8),
        "dea_low": round(min(dea_vals), 8),
        "last_hist": round(hist_vals[-1], 8),
        "prev_hist": round(hist_vals[-2], 8) if len(hist_vals) >= 2 else round(hist_vals[-1], 8),
        "hist_tail": [round(v, 8) for v in hist_vals[-6:]],
    }


def centers_relation(prev_center: Mapping[str, Any], curr_center: Mapping[str, Any]) -> str:
    """Compare two centers strictly by core [zd, zg] non-overlap."""
    p_zd, p_zg = as_float(prev_center.get("zd")), as_float(prev_center.get("zg"))
    c_zd, c_zg = as_float(curr_center.get("zd")), as_float(curr_center.get("zg"))
    if None in (p_zd, p_zg, c_zd, c_zg):
        return "unknown"
    if c_zd > p_zg:
        return "up"
    if c_zg < p_zd:
        return "down"
    return "overlap"


def filter_segments_in_time_span(
    segments: Sequence[Mapping[str, Any]],
    *,
    start_dt: datetime | None,
    end_dt: datetime | None,
) -> list[dict[str, Any]]:
    """Select segments belonging to a parent time window [start_dt, end_dt]."""
    if not segments or start_dt is None:
        return []
    selected: list[dict[str, Any]] = []
    for seg in segments:
        s_t1 = seg.get("t1_dt") or parse_dt(seg.get("t1"))
        s_t2 = seg.get("t2_dt") or parse_dt(seg.get("t2"))
        if s_t1 is None:
            continue
        if s_t1 < start_dt:
            continue
        if end_dt is not None and s_t2 is not None and s_t2 > end_dt:
            # Allow a slight boundary overrun only if start is strictly inside and end is close;
            # otherwise stop because the child belongs to the next parent segment.
            continue
        selected.append(dict(seg))
    return selected
