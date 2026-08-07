"""Rust L0 bridge — replace Python compute_level0_from_klines with chan_py.

Usage:
    from .rust_bridge import compute_l0_via_rust
    l0_segments = compute_l0_via_rust(klines)
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

import chan_py


def _ensure_rust_time_fmt(klines: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Normalise klines so time strings are '%Y-%m-%d %H:%M:%S'."""
    rows: list[dict[str, Any]] = []
    for raw in klines:
        row = dict(raw)
        t = str(row.get("time", ""))
        # pad missing seconds
        parts = t.strip().split(" ")
        if len(parts) >= 2:
            time_part = parts[1]
            if time_part.count(":") == 1:
                t = t + ":00"
        row["time"] = t
        # ensure numeric
        for f in ("open", "high", "low", "close", "volume"):
            if f in row:
                try:
                    row[f] = float(row[f])
                except (TypeError, ValueError):
                    row[f] = 0.0
        rows.append(row)
    return rows


def _rust_seg_to_l0_format(
    seg: Mapping[str, Any],
    klus: Sequence[Mapping[str, Any]],
    idx: int,
) -> dict[str, Any]:
    """Convert a Rust segment dict to the format expected by alternating_group_flow."""
    start_ep = seg.get("start_endpoint", {})
    end_ep = seg.get("end_endpoint", {})

    begin_klu_idx = int(start_ep.get("begin_klu_idx", 0))
    end_klu_idx = int(end_ep.get("end_klu_idx", 0))

    p1 = float(start_ep.get("begin_val", 0))
    p2 = float(end_ep.get("end_val", 0))
    t1_ms = klus[begin_klu_idx].get("time", 0) if begin_klu_idx < len(klus) else 0
    t2_ms = klus[end_klu_idx].get("time", 0) if end_klu_idx < len(klus) else 0

    from datetime import datetime, timezone
    try:
        t1_str = datetime.fromtimestamp(t1_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError):
        t1_str = str(t1_ms)
    try:
        t2_str = datetime.fromtimestamp(t2_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError):
        t2_str = str(t2_ms)

    # high/low across segment's KLU range
    seg_klus = klus[begin_klu_idx : end_klu_idx + 1]
    highs = [float(k.get("high", 0)) for k in seg_klus]
    lows = [float(k.get("low", 0)) for k in seg_klus]
    high = max(highs) if highs else max(p1, p2)
    low = min(lows) if lows else min(p1, p2)

    direction = str(seg.get("dir", "UP")).upper()
    dir_mapped = "up" if direction == "UP" else "down" if direction == "DOWN" else ("up" if p2 >= p1 else "down")

    return {
        "idx": idx,
        "name": f"seg{idx}",
        "begin_idx": begin_klu_idx,
        "end_idx": end_klu_idx,
        "t1": t1_str,
        "t2": t2_str,
        "p1": round(p1, 8),
        "p2": round(p2, 8),
        "high": round(high, 8),
        "low": round(low, 8),
        "dir": dir_mapped,
        "is_sure": bool(seg.get("is_sure", True)),
    }


def compute_l0_via_rust(klines: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Run Rust chan_py engine and return L0 segments in pipeline-compatible format."""
    rows = _ensure_rust_time_fmt(klines)
    payload = json.dumps(rows)
    result = json.loads(chan_py.compute_level0(payload))

    klus = result.get("klus", [])
    segs = result.get("segs", [])

    l0_segments: list[dict[str, Any]] = []
    for idx, seg in enumerate(segs):
        l0_segments.append(_rust_seg_to_l0_format(seg, klus, idx + 1))

    return l0_segments
