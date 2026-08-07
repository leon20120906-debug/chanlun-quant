from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from .l0_internal_probe import parse_signal_time, segment_direction, segment_idx_from_name


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _side_direction(side: str) -> str:
    normalized = str(side or "").strip().lower()
    if normalized == "buy":
        return "up"
    if normalized == "sell":
        return "down"
    return "flat"


def _opposite_direction(direction: str) -> str:
    normalized = str(direction or "").strip().lower()
    if normalized == "up":
        return "down"
    if normalized == "down":
        return "up"
    return "flat"


def _time_key(value: Any) -> Any:
    try:
        return parse_signal_time(value)
    except ValueError:
        return None


def _ordered_effective_segments(l0_segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for pos, raw in enumerate(l0_segments):
        segment = dict(raw)
        direction = segment_direction(segment)
        if direction not in {"up", "down"}:
            continue
        segment.setdefault("idx", segment_idx_from_name(segment, fallback=pos + 1))
        segment["dir"] = direction
        rows.append(segment)
    rows.sort(key=lambda item: (_time_key(item.get("t1")) or datetime.min, _time_key(item.get("t2")) or datetime.min))
    return rows


def _segment_low_high(segment: Mapping[str, Any]) -> tuple[float, float]:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    return min(p1, p2), max(p1, p2)


def _direction_area(metrics: Mapping[str, Any], *, direction: str) -> float:
    if direction == "down":
        return _as_float(metrics.get("negative_area"))
    return _as_float(metrics.get("positive_area"))


def _metric_for_segment(
    *,
    segment: Mapping[str, Any],
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None,
) -> Mapping[str, Any] | None:
    if not macd_metrics_by_segment_idx:
        return None
    idx = segment_idx_from_name(segment)
    return macd_metrics_by_segment_idx.get(int(idx))


def _macd_time(row: Mapping[str, Any]) -> Any:
    existing = row.get("time_key")
    if existing is not None:
        return existing
    return _time_key(row.get("time"))


def _macd_rows_in_segment(
    *,
    segment: Mapping[str, Any],
    macd_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    start = _time_key(segment.get("t1"))
    end = _time_key(segment.get("t2"))
    if start is None or end is None:
        return []
    rows: list[dict[str, Any]] = []
    for raw in macd_rows:
        row = dict(raw)
        row_time = _macd_time(row)
        if row_time is None or row_time <= start or row_time > end:
            continue
        row["time_key"] = row_time
        rows.append(row)
    rows.sort(key=lambda item: item["time_key"])
    return rows


def _direction_macd_values(rows: Sequence[Mapping[str, Any]], *, direction: str) -> list[float]:
    values: list[float] = []
    for row in rows:
        value = _as_float(row.get("macd"))
        if direction == "down":
            values.append(abs(min(value, 0.0)))
        else:
            values.append(max(value, 0.0))
    return values


def _bar_slowdown(values: Sequence[float]) -> bool:
    directional = [float(item) for item in values if float(item) > 0]
    if len(directional) < 3:
        return False
    latest = directional[-1]
    previous = directional[-2]
    before_previous = directional[-3]
    peak_before_latest = max(directional[:-1], default=0.0)
    if peak_before_latest > 0 and latest < peak_before_latest:
        return True
    latest_delta = latest - previous
    previous_delta = previous - before_previous
    return bool(latest_delta >= 0 and previous_delta > 0 and latest_delta < previous_delta)


def _price_extreme_break(
    *,
    side: str,
    previous_segment: Mapping[str, Any],
    current_segment: Mapping[str, Any],
) -> tuple[bool, float, float, str, float]:
    previous_low, previous_high = _segment_low_high(previous_segment)
    current_low, current_high = _segment_low_high(current_segment)
    if side == "buy":
        endpoint = "p1" if _as_float(current_segment.get("p1")) <= _as_float(current_segment.get("p2")) else "p2"
        return bool(current_low < previous_low), float(previous_low), float(current_low), endpoint, float(current_low)
    endpoint = "p1" if _as_float(current_segment.get("p1")) >= _as_float(current_segment.get("p2")) else "p2"
    return bool(current_high > previous_high), float(previous_high), float(current_high), endpoint, float(current_high)


def find_l0_projected_macd_divergence(
    *,
    side: str,
    l0_segments: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None = None,
    projection_factor: float = 2.0,
    area_ratio_threshold: float = 1.0,
) -> dict[str, Any] | None:
    side = str(side or "").strip().lower()
    side_dir = _side_direction(side)
    active_dir = _opposite_direction(side_dir)
    if active_dir == "flat" or not macd_rows:
        return None

    segments = _ordered_effective_segments(l0_segments)
    if len(segments) < 2:
        return None
    current = segments[-1]
    if str(current.get("dir") or "") != active_dir:
        return None
    previous = next((item for item in reversed(segments[:-1]) if str(item.get("dir") or "") == active_dir), None)
    if previous is None:
        return None

    previous_metric = _metric_for_segment(
        segment=previous,
        macd_metrics_by_segment_idx=macd_metrics_by_segment_idx,
    )
    previous_area = _direction_area(previous_metric, direction=active_dir) if previous_metric is not None else 0.0
    if previous_area <= 0:
        previous_rows = _macd_rows_in_segment(segment=previous, macd_rows=macd_rows)
        previous_area = sum(_direction_macd_values(previous_rows, direction=active_dir))
    if previous_area <= 0:
        return None

    current_rows = _macd_rows_in_segment(segment=current, macd_rows=macd_rows)
    current_values = _direction_macd_values(current_rows, direction=active_dir)
    current_area_so_far = float(sum(current_values))
    if current_area_so_far <= 0:
        return None

    price_break, previous_extreme, current_extreme, endpoint, event_price = _price_extreme_break(
        side=side,
        previous_segment=previous,
        current_segment=current,
    )
    bar_slowdown = _bar_slowdown(current_values)
    projected_area = float(current_area_so_far * max(0.1, float(projection_factor)))
    area_ratio = float(projected_area / previous_area) if previous_area else 0.0
    projected_area_shrink = bool(projected_area < previous_area * float(area_ratio_threshold))
    if not (price_break and bar_slowdown and projected_area_shrink):
        return None

    event_time = str(current.get("t1") if endpoint == "p1" else current.get("t2") or "")
    return {
        "ready": True,
        "side": side,
        "action": "prepare",
        "source": "projected_macd_divergence",
        "segment_name": str(current.get("name") or ""),
        "segment_idx": segment_idx_from_name(current),
        "time": event_time,
        "price": float(event_price),
        "endpoint": endpoint,
        "reason": "projected_macd_area_divergence",
        "direction": active_dir,
        "previous_segment_name": str(previous.get("name") or ""),
        "previous_segment_idx": segment_idx_from_name(previous),
        "previous_area": round(float(previous_area), 8),
        "current_area_so_far": round(float(current_area_so_far), 8),
        "projected_area": round(float(projected_area), 8),
        "projection_factor": round(float(projection_factor), 8),
        "area_ratio": round(float(area_ratio), 8),
        "area_ratio_threshold": round(float(area_ratio_threshold), 8),
        "bar_slowdown": True,
        "price_extreme_break": True,
        "previous_extreme": round(float(previous_extreme), 8),
        "current_extreme": round(float(current_extreme), 8),
        "macd_values": [round(float(item), 8) for item in current_values],
    }
