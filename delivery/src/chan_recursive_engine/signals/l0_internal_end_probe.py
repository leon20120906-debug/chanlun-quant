from __future__ import annotations

from dataclasses import dataclass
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


def _kline_time(value: Mapping[str, Any]) -> Any:
    try:
        return parse_signal_time(value.get("time"))
    except ValueError:
        return None


def _klines_in_time_range(
    *,
    klines: Sequence[Mapping[str, Any]],
    start: Any,
    end: Any,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in klines:
        row = dict(raw)
        time_key = _kline_time(row)
        if time_key is None or time_key < start or time_key > end:
            continue
        row["time_key"] = time_key
        rows.append(row)
    rows.sort(key=lambda item: item["time_key"])
    return rows


def _latest_active_segment(
    *,
    side: str,
    l0_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    side_dir = _side_direction(side)
    active_dir = _opposite_direction(side_dir)
    rows: list[dict[str, Any]] = []
    for pos, raw in enumerate(l0_segments):
        segment = dict(raw)
        direction = segment_direction(segment)
        if direction not in {"up", "down"}:
            continue
        segment.setdefault("idx", segment_idx_from_name(segment, fallback=pos + 1))
        segment["dir"] = direction
        rows.append(segment)
    if not rows:
        return None
    rows.sort(key=lambda item: (parse_signal_time(item.get("t1")), parse_signal_time(item.get("t2"))))
    latest = rows[-1]
    if str(latest.get("dir") or "") != active_dir:
        return None
    return latest


def _row_low(row: Mapping[str, Any]) -> float:
    low = row.get("low")
    if low is not None:
        return _as_float(low)
    return min(_as_float(row.get("open")), _as_float(row.get("close")))


def _row_high(row: Mapping[str, Any]) -> float:
    high = row.get("high")
    if high is not None:
        return _as_float(high)
    return max(_as_float(row.get("open")), _as_float(row.get("close")))


def _pivot_positions(rows: Sequence[Mapping[str, Any]], *, kind: str) -> list[int]:
    positions: list[int] = []
    for pos in range(1, len(rows) - 1):
        previous = rows[pos - 1]
        current = rows[pos]
        following = rows[pos + 1]
        if kind == "low":
            value = _row_low(current)
            if value <= _row_low(previous) and value <= _row_low(following):
                positions.append(pos)
        else:
            value = _row_high(current)
            if value >= _row_high(previous) and value >= _row_high(following):
                positions.append(pos)
    return positions


def _last_position_before(positions: Sequence[int], current_pos: int) -> int | None:
    best: int | None = None
    for pos in positions:
        if pos >= current_pos:
            break
        best = pos
    return best


def _is_lowest_until(rows: Sequence[Mapping[str, Any]], pos: int) -> bool:
    current = _row_low(rows[pos])
    return current <= min(_row_low(row) for row in rows[: pos + 1])


def _is_lowest_after(rows: Sequence[Mapping[str, Any]], pos: int) -> bool:
    current = _row_low(rows[pos])
    return current <= min(_row_low(row) for row in rows[pos:])


def _is_highest_until(rows: Sequence[Mapping[str, Any]], pos: int) -> bool:
    current = _row_high(rows[pos])
    return current >= max(_row_high(row) for row in rows[: pos + 1])


def _is_highest_after(rows: Sequence[Mapping[str, Any]], pos: int) -> bool:
    current = _row_high(rows[pos])
    return current >= max(_row_high(row) for row in rows[pos:])


def _macd_leg_metrics(
    *,
    rows: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    direction: str,
) -> dict[str, float]:
    time_keys = {item.get("time_key") for item in rows}
    selected = [row for row in macd_rows if row.get("time_key") in time_keys]
    macd_values = [_as_float(row.get("macd")) for row in selected]
    dif_values = [_as_float(row.get("dif")) for row in selected]
    dea_values = [_as_float(row.get("dea")) for row in selected]
    if direction == "down":
        return {
            "area": float(sum(abs(min(value, 0.0)) for value in macd_values)),
            "peak": float(max((abs(min(value, 0.0)) for value in macd_values), default=0.0)),
            "dif_extreme": float(min(dif_values, default=0.0)),
            "dea_extreme": float(min(dea_values, default=0.0)),
        }
    return {
        "area": float(sum(max(value, 0.0) for value in macd_values)),
        "peak": float(max((max(value, 0.0) for value in macd_values), default=0.0)),
        "dif_extreme": float(max(dif_values, default=0.0)),
        "dea_extreme": float(max(dea_values, default=0.0)),
    }


def _micro_divergence_flags(
    *,
    previous_metrics: Mapping[str, Any],
    current_metrics: Mapping[str, Any],
    direction: str,
) -> dict[str, Any]:
    histogram_area_shrink = bool(_as_float(current_metrics.get("area")) < _as_float(previous_metrics.get("area")))
    macd_peak_shrink = bool(_as_float(current_metrics.get("peak")) < _as_float(previous_metrics.get("peak")))
    if direction == "down":
        dif_divergence = bool(
            _as_float(current_metrics.get("dif_extreme")) > _as_float(previous_metrics.get("dif_extreme"))
        )
        dea_divergence = bool(
            _as_float(current_metrics.get("dea_extreme")) > _as_float(previous_metrics.get("dea_extreme"))
        )
    else:
        dif_divergence = bool(
            _as_float(current_metrics.get("dif_extreme")) < _as_float(previous_metrics.get("dif_extreme"))
        )
        dea_divergence = bool(
            _as_float(current_metrics.get("dea_extreme")) < _as_float(previous_metrics.get("dea_extreme"))
        )
    macd_support_count = int(
        sum(
            1
            for flag in (histogram_area_shrink, macd_peak_shrink, dif_divergence, dea_divergence)
            if flag
        )
    )
    return {
        "histogram_area_shrink": bool(histogram_area_shrink),
        "macd_peak_shrink": bool(macd_peak_shrink),
        "dif_divergence": bool(dif_divergence),
        "dea_divergence": bool(dea_divergence),
        "macd_support_count": int(macd_support_count),
    }


@dataclass(frozen=True)
class L0InternalEndProbe:
    ready: bool
    side: str
    source: str
    segment_name: str
    segment_idx: int
    time: str
    price: float
    confirm_time: str
    confirm_price: float
    reason: str
    break_level: float
    previous_extreme: float
    current_extreme: float
    first_area: float
    second_area: float
    histogram_area_shrink: bool
    macd_peak_shrink: bool
    dif_divergence: bool
    dea_divergence: bool
    macd_support_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": bool(self.ready),
            "side": str(self.side),
            "source": str(self.source),
            "segment_name": str(self.segment_name),
            "segment_idx": int(self.segment_idx),
            "time": str(self.time),
            "price": round(float(self.price), 8),
            "confirm_time": str(self.confirm_time),
            "confirm_price": round(float(self.confirm_price), 8),
            "reason": str(self.reason),
            "break_level": round(float(self.break_level), 8),
            "previous_extreme": round(float(self.previous_extreme), 8),
            "current_extreme": round(float(self.current_extreme), 8),
            "first_area": round(float(self.first_area), 8),
            "second_area": round(float(self.second_area), 8),
            "histogram_area_shrink": bool(self.histogram_area_shrink),
            "macd_peak_shrink": bool(self.macd_peak_shrink),
            "dif_divergence": bool(self.dif_divergence),
            "dea_divergence": bool(self.dea_divergence),
            "macd_support_count": int(self.macd_support_count),
        }


def _buy_internal_end_probe(
    *,
    side: str,
    segment: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    low_positions = _pivot_positions(rows, kind="low")
    high_positions = _pivot_positions(rows, kind="high")
    best_probe: dict[str, Any] | None = None
    for index in range(1, len(low_positions)):
        previous_low_pos = int(low_positions[index - 1])
        current_low_pos = int(low_positions[index])
        if current_low_pos - previous_low_pos < 2:
            continue
        previous_low = _row_low(rows[previous_low_pos])
        current_low = _row_low(rows[current_low_pos])
        if current_low >= previous_low:
            continue
        if not _is_lowest_until(rows, current_low_pos):
            continue
        if not _is_lowest_after(rows, current_low_pos):
            continue
        response_slice = rows[previous_low_pos + 1 : current_low_pos]
        if not response_slice:
            continue
        response_offset = max(range(len(response_slice)), key=lambda pos: _row_high(response_slice[pos]))
        response_high_pos = int(previous_low_pos + 1 + response_offset)
        response_high = _row_high(rows[response_high_pos])
        previous_high_pos = _last_position_before(high_positions, previous_low_pos)
        leg1_start = int(previous_high_pos if previous_high_pos is not None else 0)
        leg2_start = int(response_high_pos)
        previous_rows = rows[leg1_start : previous_low_pos + 1]
        current_rows = rows[leg2_start : current_low_pos + 1]
        previous_metrics = _macd_leg_metrics(rows=previous_rows, macd_rows=macd_rows, direction="down")
        current_metrics = _macd_leg_metrics(rows=current_rows, macd_rows=macd_rows, direction="down")
        flags = _micro_divergence_flags(
            previous_metrics=previous_metrics,
            current_metrics=current_metrics,
            direction="down",
        )
        confirm_row = next(
            (
                row
                for row in rows[current_low_pos + 1 :]
                if _as_float(row.get("close"), _row_high(row)) > response_high
            ),
            None,
        )
        if confirm_row is None:
            continue
        best_probe = L0InternalEndProbe(
            ready=True,
            side=side,
            source="last_segment_internal_divergence",
            segment_name=str(segment.get("name") or ""),
            segment_idx=segment_idx_from_name(segment),
            time=str(rows[current_low_pos].get("time") or ""),
            price=float(current_low),
            confirm_time=str(confirm_row.get("time") or ""),
            confirm_price=_as_float(confirm_row.get("close"), _row_high(confirm_row)),
            reason="l0_internal_end_negative_divergence_break",
            break_level=float(response_high),
            previous_extreme=float(previous_low),
            current_extreme=float(current_low),
            first_area=float(previous_metrics["area"]),
            second_area=float(current_metrics["area"]),
            histogram_area_shrink=bool(flags["histogram_area_shrink"]),
            macd_peak_shrink=bool(flags["macd_peak_shrink"]),
            dif_divergence=bool(flags["dif_divergence"]),
            dea_divergence=bool(flags["dea_divergence"]),
            macd_support_count=int(flags["macd_support_count"]),
        ).to_dict()
    return best_probe


def _sell_internal_end_probe(
    *,
    side: str,
    segment: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    low_positions = _pivot_positions(rows, kind="low")
    high_positions = _pivot_positions(rows, kind="high")
    best_probe: dict[str, Any] | None = None
    for index in range(1, len(high_positions)):
        previous_high_pos = int(high_positions[index - 1])
        current_high_pos = int(high_positions[index])
        if current_high_pos - previous_high_pos < 2:
            continue
        previous_high = _row_high(rows[previous_high_pos])
        current_high = _row_high(rows[current_high_pos])
        if current_high <= previous_high:
            continue
        if not _is_highest_until(rows, current_high_pos):
            continue
        if not _is_highest_after(rows, current_high_pos):
            continue
        response_slice = rows[previous_high_pos + 1 : current_high_pos]
        if not response_slice:
            continue
        response_offset = min(range(len(response_slice)), key=lambda pos: _row_low(response_slice[pos]))
        response_low_pos = int(previous_high_pos + 1 + response_offset)
        response_low = _row_low(rows[response_low_pos])
        previous_low_pos = _last_position_before(low_positions, previous_high_pos)
        leg1_start = int(previous_low_pos if previous_low_pos is not None else 0)
        leg2_start = int(response_low_pos)
        previous_rows = rows[leg1_start : previous_high_pos + 1]
        current_rows = rows[leg2_start : current_high_pos + 1]
        previous_metrics = _macd_leg_metrics(rows=previous_rows, macd_rows=macd_rows, direction="up")
        current_metrics = _macd_leg_metrics(rows=current_rows, macd_rows=macd_rows, direction="up")
        flags = _micro_divergence_flags(
            previous_metrics=previous_metrics,
            current_metrics=current_metrics,
            direction="up",
        )
        confirm_row = next(
            (
                row
                for row in rows[current_high_pos + 1 :]
                if _as_float(row.get("close"), _row_low(row)) < response_low
            ),
            None,
        )
        if confirm_row is None:
            continue
        best_probe = L0InternalEndProbe(
            ready=True,
            side=side,
            source="last_segment_internal_divergence",
            segment_name=str(segment.get("name") or ""),
            segment_idx=segment_idx_from_name(segment),
            time=str(rows[current_high_pos].get("time") or ""),
            price=float(current_high),
            confirm_time=str(confirm_row.get("time") or ""),
            confirm_price=_as_float(confirm_row.get("close"), _row_low(confirm_row)),
            reason="l0_internal_end_positive_divergence_break",
            break_level=float(response_low),
            previous_extreme=float(previous_high),
            current_extreme=float(current_high),
            first_area=float(previous_metrics["area"]),
            second_area=float(current_metrics["area"]),
            histogram_area_shrink=bool(flags["histogram_area_shrink"]),
            macd_peak_shrink=bool(flags["macd_peak_shrink"]),
            dif_divergence=bool(flags["dif_divergence"]),
            dea_divergence=bool(flags["dea_divergence"]),
            macd_support_count=int(flags["macd_support_count"]),
        ).to_dict()
    return best_probe


def find_l0_internal_end_probe(
    *,
    side: str,
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    side = str(side or "").strip().lower()
    side_dir = _side_direction(side)
    if side_dir == "flat" or not klines or not macd_rows:
        return None
    segment = _latest_active_segment(side=side, l0_segments=l0_segments)
    if segment is None:
        return None
    try:
        start = parse_signal_time(segment.get("t1"))
        end = parse_signal_time(segment.get("t2"))
    except ValueError:
        return None
    rows = _klines_in_time_range(klines=klines, start=start, end=end)
    if len(rows) < 6:
        return None
    if side == "buy":
        return _buy_internal_end_probe(
            side=side,
            segment=segment,
            rows=rows,
            macd_rows=macd_rows,
        )
    if side == "sell":
        return _sell_internal_end_probe(
            side=side,
            segment=segment,
            rows=rows,
            macd_rows=macd_rows,
        )
    return None
