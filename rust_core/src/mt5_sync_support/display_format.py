from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Sequence

from mt5_sync_support.fetch import _parse_dt

def _format_mt5_time(t: str) -> str:
    for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"]:
        try:
            return datetime.strptime(str(t)[:19], fmt).strftime("%Y.%m.%d %H:%M:%S")
        except ValueError:
            continue
    parsed = _parse_dt(t)
    if parsed is not None:
        return parsed.strftime("%Y.%m.%d %H:%M:%S")
    return str(t)[:19]

def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

def build_display_segments(segments: Sequence[dict], color: str = "red") -> list[dict]:
    display = []
    for i, seg in enumerate(segments, 1):
        display.append({
            "name": str(seg.get("name") or f"seg{i}"),
            "t1": _format_mt5_time(seg.get("t1", "")),
            "p1": round(float(seg.get("p1", 0)), 8),
            "t2": _format_mt5_time(seg.get("t2", "")),
            "p2": round(float(seg.get("p2", 0)), 8),
            "color": color, "is_sure": bool(seg.get("is_sure", True)),
        })
    return display

def build_display_payload(segments: Sequence[dict], color: str = "red") -> dict:
    display = build_display_segments(segments, color=color)
    rev = "sha256:" + hashlib.sha256(_canonical_json(display).encode()).hexdigest()
    return {
        "revision": rev, "combined_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "segment_count": len(display), "segments": display,
    }
