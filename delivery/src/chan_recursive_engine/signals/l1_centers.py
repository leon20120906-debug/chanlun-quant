from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _segment_idx(segment: Mapping[str, Any], *, fallback: int = 0) -> int:
    idx = _as_int(segment.get("idx"), 0)
    if idx:
        return idx
    match = re.search(r"(\d+)$", str(segment.get("name") or ""))
    if match:
        return int(match.group(1))
    return int(fallback)


def _segment_low_high(segment: Mapping[str, Any]) -> tuple[float, float]:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    endpoint_low = min(p1, p2)
    endpoint_high = max(p1, p2)
    low = _as_float(segment.get("low"), endpoint_low)
    high = _as_float(segment.get("high"), endpoint_high)
    return min(endpoint_low, low), max(endpoint_high, high)


def _ranges_overlap(left_low: float, left_high: float, right_low: float, right_high: float) -> bool:
    return max(float(left_low), float(right_low)) <= min(float(left_high), float(right_high))


@dataclass
class L1Center:
    center_idx: int
    start_pos: int
    end_pos: int
    start_segment_idx: int
    end_segment_idx: int
    core_low: float
    core_high: float
    active_core_low: float
    active_core_high: float
    full_low: float
    full_high: float
    segment_count: int
    segment_names: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "center_idx": int(self.center_idx),
            "start_pos": int(self.start_pos),
            "end_pos": int(self.end_pos),
            "start_segment_idx": int(self.start_segment_idx),
            "end_segment_idx": int(self.end_segment_idx),
            "core_range": {
                "zd": round(float(self.core_low), 8),
                "zg": round(float(self.core_high), 8),
            },
            "active_core_range": {
                "zd": round(float(self.active_core_low), 8),
                "zg": round(float(self.active_core_high), 8),
            },
            "full_range": {
                "low": round(float(self.full_low), 8),
                "high": round(float(self.full_high), 8),
            },
            "segment_count": int(self.segment_count),
            "segment_names": list(self.segment_names),
        }


@dataclass
class _CenterCandidate:
    start_pos: int
    end_pos: int
    core_low: float
    core_high: float
    full_low: float
    full_high: float

def _build_center_candidate(segments: Sequence[Mapping[str, Any]], start_pos: int) -> _CenterCandidate | None:
    window = [segments[start_pos], segments[start_pos + 1], segments[start_pos + 2]]
    lows: list[float] = []
    highs: list[float] = []
    for segment in window:
        low, high = _segment_low_high(segment)
        lows.append(low)
        highs.append(high)
    core_low = max(lows)
    core_high = min(highs)
    if core_low > core_high:
        return None
    return _CenterCandidate(
        start_pos=int(start_pos),
        end_pos=int(start_pos + 2),
        core_low=float(core_low),
        core_high=float(core_high),
        full_low=float(min(lows)),
        full_high=float(max(highs)),
    )

def _center_start_direction_for_l2(l2_dir: str) -> str:
    normalized = str(l2_dir or "").strip().lower()
    if normalized == "up":
        return "down"
    if normalized == "down":
        return "up"
    return ""

def detect_l1_centers(
    segments: Sequence[Mapping[str, Any]],
    *,
    parent_l2_dir: str = "",
) -> list[L1Center]:
    rows = [dict(item) for item in segments]
    if len(rows) < 3:
        return []

    required_start_dir = _center_start_direction_for_l2(parent_l2_dir)
    merged: list[L1Center] = []
    for pos in range(0, len(rows) - 2):
        if required_start_dir and segment_net_direction(rows[pos]) != required_start_dir:
            continue
        candidate = _build_center_candidate(rows, pos)
        if candidate is None:
            continue
        if merged and _ranges_overlap(
            merged[-1].full_low,
            merged[-1].full_high,
            candidate.full_low,
            candidate.full_high,
        ):
            center = merged[-1]
            center.end_pos = max(center.end_pos, candidate.end_pos)
            center.end_segment_idx = _segment_idx(rows[center.end_pos], fallback=center.end_pos)
            center.active_core_low = candidate.core_low
            center.active_core_high = candidate.core_high
            center.full_low = min(center.full_low, candidate.full_low)
            center.full_high = max(center.full_high, candidate.full_high)
            center.segment_count = center.end_pos - center.start_pos + 1
            center.segment_names = [str(item.get("name") or "") for item in rows[center.start_pos : center.end_pos + 1]]
            continue

        merged.append(
            L1Center(
                center_idx=len(merged) + 1,
                start_pos=int(candidate.start_pos),
                end_pos=int(candidate.end_pos),
                start_segment_idx=_segment_idx(rows[candidate.start_pos], fallback=candidate.start_pos),
                end_segment_idx=_segment_idx(rows[candidate.end_pos], fallback=candidate.end_pos),
                core_low=float(candidate.core_low),
                core_high=float(candidate.core_high),
                active_core_low=float(candidate.core_low),
                active_core_high=float(candidate.core_high),
                full_low=float(candidate.full_low),
                full_high=float(candidate.full_high),
                segment_count=int(candidate.end_pos - candidate.start_pos + 1),
                segment_names=[
                    str(item.get("name") or "") for item in rows[candidate.start_pos : candidate.end_pos + 1]
                ],
            )
        )
    return merged
