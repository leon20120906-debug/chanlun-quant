from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from .context import SignalContext
from .l2_candidate import is_terminal_candidate_l2_item
from .models import TrendBias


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


def segment_net_direction(segment: Mapping[str, Any]) -> str:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    if p2 > p1:
        return "up"
    if p2 < p1:
        return "down"
    return "flat"


def side_for_direction(direction: str) -> str:
    normalized = str(direction or "").strip().lower()
    if normalized == "up":
        return "buy"
    if normalized == "down":
        return "sell"
    return "none"


def bias_for_direction(direction: str) -> str:
    normalized = str(direction or "").strip().lower()
    if normalized == "up":
        return "long"
    if normalized == "down":
        return "short"
    return "neutral"


def last_effective_segment(segments: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    for raw in reversed([dict(item) for item in segments]):
        if segment_net_direction(raw) in {"up", "down"}:
            return raw
    return None


def is_terminal_candidate_l2_segment(
    segment: Mapping[str, Any],
    *,
    is_last_segment: bool,
    min_source_l1_count: int = 3,
) -> bool:
    return is_terminal_candidate_l2_item(
        segment,
        is_last_item=bool(is_last_segment),
        min_source_l1_count=int(min_source_l1_count),
    )


def last_confirmed_l2_segment(segments: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    ordered = [dict(item) for item in segments]
    last_index = len(ordered) - 1
    for pos in range(last_index, -1, -1):
        raw = ordered[pos]
        if is_terminal_candidate_l2_segment(raw, is_last_segment=pos == last_index):
            continue
        if segment_net_direction(raw) in {"up", "down"}:
            return raw
    return None


def _l2_path_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    """Overall direction of the L2 segment list (first p1 → last p2)."""
    rows = [dict(item) for item in segments]
    if not rows:
        return "flat"
    start = _as_float(rows[0].get("p1"))
    end = _as_float(rows[-1].get("p2"))
    if end > start:
        return "up"
    if end < start:
        return "down"
    return "flat"


def _l2_center_direction(segments: Sequence[Mapping[str, Any]]) -> str:
    """Determine L2 bias from L2‑level centre positions (缠论中枢方向).

    - Rising centres  → up   (long bias)
    - Falling centres → down (short bias)
    - Overlapping / inside centre → flat (neutral)
    - No centres → use path direction.
    """
    rows = [dict(item) for item in segments]
    if len(rows) < 3:
        return _l2_path_direction(rows)

    # The center detector itself imports the direction helpers above.
    from .l1_centers import detect_l1_centers
    centers = detect_l1_centers(rows)
    if not centers:
        return _l2_path_direction(rows)

    if len(centers) >= 2:
        prev = centers[-2]
        curr = centers[-1]
        rising = curr.core_low > prev.core_low and curr.core_high > prev.core_high
        falling = curr.core_low < prev.core_low and curr.core_high < prev.core_high
        if rising and not falling:
            return "up"
        if falling and not rising:
            return "down"
        return "flat"

    # Single centre — classify by price position
    curr = centers[-1]
    latest = rows[-1]
    latest_end = _as_float(latest.get("p2"))
    if latest_end > curr.core_high:
        return "up"
    if latest_end < curr.core_low:
        return "down"
    return "flat"


def build_l2_line_direction_bias(context: SignalContext) -> TrendBias:
    l2 = context.level("L2")
    segments = l2.segments
    if not segments:
        return TrendBias(
            level="L2", bias="neutral", direction="flat", side="none",
            status="watching", reason="no_l2_segments",
            evidence={"segment_count": 0},
        )

    direction = _l2_center_direction(segments)
    if direction not in ("up", "down"):
        return TrendBias(
            level="L2", bias="neutral", direction="flat", side="none",
            status="watching", reason="l2_center_flat_or_overlapping",
            evidence={"segment_count": int(len(segments))},
        )

    last_seg = segments[-1]
    return TrendBias(
        level="L2",
        bias=bias_for_direction(direction),
        direction=direction,
        side=side_for_direction(direction),
        status="active",
        source_segment_idx=_as_int(last_seg.get("idx")),
        source_segment_t1=str(last_seg.get("t1") or ""),
        source_segment_t2=str(last_seg.get("t2") or ""),
        source_segment_p1=_as_float(last_seg.get("p1")),
        source_segment_p2=_as_float(last_seg.get("p2")),
        reason="l2_center_position_direction",
        evidence={
            "segment_count": int(len(segments)),
            "direction_source": "center_position",
            "source_segment": {
                "idx": _as_int(last_seg.get("idx")),
                "t1": str(last_seg.get("t1") or ""),
                "t2": str(last_seg.get("t2") or ""),
                "p1": _as_float(last_seg.get("p1")),
                "p2": _as_float(last_seg.get("p2")),
                "is_sure": bool(last_seg.get("is_sure", True)),
            },
        },
    )


def _parse_time_key(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def find_child_segments_by_time(
    *,
    parent_segment: Mapping[str, Any],
    child_segments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    parent_start = _parse_time_key(parent_segment.get("t1"))
    parent_end = _parse_time_key(parent_segment.get("t2"))
    if parent_start is None or parent_end is None:
        return []
    children: list[dict[str, Any]] = []
    for raw_child in child_segments:
        child = dict(raw_child)
        child_start = _parse_time_key(child.get("t1"))
        child_end = _parse_time_key(child.get("t2"))
        if child_start is None or child_end is None:
            continue
        if parent_start <= child_start and child_end <= parent_end:
            children.append(child)
    children.sort(key=lambda item: _as_int(item.get("idx")))
    return children
