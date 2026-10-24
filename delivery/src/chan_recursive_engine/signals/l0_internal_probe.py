from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from datetime import datetime
from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@lru_cache(maxsize=1_000_000)
def _parse_signal_time_cached(text: str) -> datetime:
    normalized = text.strip().replace("T", " ").replace("Z", "")
    if not normalized:
        raise ValueError(text)
    try:
        if len(normalized) >= 10 and normalized[4] in {"-", "."} and normalized[7] in {"-", "."}:
            year = int(normalized[0:4])
            month = int(normalized[5:7])
            day = int(normalized[8:10])
            if len(normalized) >= 16 and normalized[10] == " ":
                hour = int(normalized[11:13])
                minute = int(normalized[14:16])
                second = int(normalized[17:19]) if len(normalized) >= 19 else 0
                return datetime(year, month, day, hour, minute, second)
            return datetime(year, month, day)
    except (TypeError, ValueError):
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d %H:%M",
        "%Y-%m-%d",
        "%Y.%m.%d",
    ):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue
    raise ValueError(text)


def parse_signal_time(value: Any) -> datetime:
    return _parse_signal_time_cached(str(value or ""))


def segment_idx_from_name(segment: Mapping[str, Any], *, fallback: int = 0) -> int:
    raw_idx = segment.get("idx")
    try:
        if raw_idx is not None:
            return int(raw_idx)
    except (TypeError, ValueError):
        pass
    match = re.search(r"(\d+)$", str(segment.get("name") or ""))
    if match:
        return int(match.group(1))
    return int(fallback)


def segment_direction(segment: Mapping[str, Any]) -> str:
    direction = segment_net_direction(segment)
    if direction in {"up", "down"}:
        return direction
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    if p2 > p1:
        return "up"
    if p2 < p1:
        return "down"
    return "flat"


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


def _kline_time(value: Mapping[str, Any]) -> datetime | None:
    try:
        return parse_signal_time(value.get("time"))
    except ValueError:
        return None


def _klines_in_time_range(
    *,
    klines: Sequence[Mapping[str, Any]],
    start: datetime,
    end: datetime,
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


def _macd_area_by_kline_rows(
    *,
    rows: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    direction: str,
) -> float:
    time_keys = {item.get("time_key") for item in rows}
    selected = [row for row in macd_rows if row.get("time_key") in time_keys]
    if direction == "down":
        return float(sum(abs(min(_as_float(row.get("macd")), 0.0)) for row in selected))
    if direction == "up":
        return float(sum(max(_as_float(row.get("macd")), 0.0) for row in selected))
    return 0.0


def _latest_post_event_opposite_segment(
    *,
    side: str,
    event_time: datetime,
    l0_segments: Sequence[Mapping[str, Any]],
    max_delay_minutes: int,
) -> dict[str, Any] | None:
    side_dir = _side_direction(side)
    opposite_dir = _opposite_direction(side_dir)
    if side_dir == "flat":
        return None
    rows = [dict(item) for item in l0_segments]
    rows.sort(key=lambda item: (parse_signal_time(item.get("t1")), parse_signal_time(item.get("t2"))))
    latest: dict[str, Any] | None = None
    fallback: dict[str, Any] | None = None
    for pos, segment in enumerate(rows):
        try:
            seg_end = parse_signal_time(segment.get("t2"))
        except ValueError:
            continue
        direction = segment_direction(segment)
        if direction == opposite_dir and seg_end <= event_time:
            before_delay_minutes = (event_time - seg_end).total_seconds() / 60.0
            if 0 <= before_delay_minutes <= max_delay_minutes:
                segment.setdefault("idx", segment_idx_from_name(segment, fallback=pos + 1))
                fallback = segment
        delay_minutes = (seg_end - event_time).total_seconds() / 60.0
        if delay_minutes < 0 or delay_minutes > max_delay_minutes:
            continue
        if direction == side_dir and latest is not None:
            break
        if direction == opposite_dir and seg_end >= event_time:
            segment.setdefault("idx", segment_idx_from_name(segment, fallback=pos + 1))
            latest = segment
    return latest if latest is not None else fallback


@dataclass(frozen=True)
class L0InternalProbe:
    ready: bool
    side: str
    time: str
    price: float
    reason: str
    segment_name: str
    segment_idx: int
    break_level: float
    first_area: float
    second_area: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": bool(self.ready),
            "side": str(self.side),
            "time": str(self.time),
            "price": round(float(self.price), 8),
            "reason": str(self.reason),
            "segment_name": str(self.segment_name),
            "segment_idx": int(self.segment_idx),
            "break_level": round(float(self.break_level), 8),
            "first_area": round(float(self.first_area), 8),
            "second_area": round(float(self.second_area), 8),
        }


def find_l0_internal_probe(
    *,
    side: str,
    event_time: Any,
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    max_delay_minutes: int = 7200,
) -> dict[str, Any] | None:
    side = str(side or "").strip().lower()
    side_dir = _side_direction(side)
    opposite_dir = _opposite_direction(side_dir)
    if side_dir == "flat" or not klines or not macd_rows:
        return None
    try:
        parsed_event_time = parse_signal_time(event_time)
    except ValueError:
        return None
    segment = _latest_post_event_opposite_segment(
        side=side,
        event_time=parsed_event_time,
        l0_segments=l0_segments,
        max_delay_minutes=max_delay_minutes,
    )
    if segment is None:
        return None
    try:
        start = parse_signal_time(segment.get("t1"))
        end = parse_signal_time(segment.get("t2"))
    except ValueError:
        return None
    rows = _klines_in_time_range(klines=klines, start=start, end=end)
    if len(rows) < 8:
        return None
    mid = len(rows) // 2
    first_rows = rows[:mid]
    second_rows = rows[mid:]
    first_area = _macd_area_by_kline_rows(rows=first_rows, macd_rows=macd_rows, direction=opposite_dir)
    second_area = _macd_area_by_kline_rows(rows=second_rows, macd_rows=macd_rows, direction=opposite_dir)
    if first_area <= 0.0 or second_area >= first_area:
        return None

    if side == "buy":
        first_extreme = min(_as_float(row.get("low")) for row in first_rows)
        second_extreme = min(_as_float(row.get("low")) for row in second_rows)
        has_internal_extreme = second_extreme < first_extreme
        extreme_pos = max(
            range(len(rows)),
            key=lambda pos: (-_as_float(rows[pos].get("low")), rows[pos]["time_key"]),
        )
        swing_start = max(0, extreme_pos - 5)
        break_level = max(_as_float(row.get("high")) for row in rows[swing_start : extreme_pos + 1])
        for row in rows[extreme_pos + 1 :]:
            close = _as_float(row.get("close"))
            if close > break_level:
                return L0InternalProbe(
                    ready=True,
                    side=side,
                    time=str(row.get("time") or ""),
                    price=close,
                    reason="l0_internal_negative_area_shrink_swing_break",
                    segment_name=str(segment.get("name") or ""),
                    segment_idx=segment_idx_from_name(segment),
                    break_level=float(break_level),
                    first_area=float(first_area),
                    second_area=float(second_area),
                ).to_dict()
        if has_internal_extreme:
            return L0InternalProbe(
                ready=True,
                side=side,
                time=str(segment.get("t2") or ""),
                price=_as_float(segment.get("p2")),
                reason="l0_internal_negative_area_shrink_extreme",
                segment_name=str(segment.get("name") or ""),
                segment_idx=segment_idx_from_name(segment),
                break_level=0.0,
                first_area=float(first_area),
                second_area=float(second_area),
            ).to_dict()
    elif side == "sell":
        first_extreme = max(_as_float(row.get("high")) for row in first_rows)
        second_extreme = max(_as_float(row.get("high")) for row in second_rows)
        has_internal_extreme = second_extreme > first_extreme
        extreme_pos = max(
            range(len(rows)),
            key=lambda pos: (_as_float(rows[pos].get("high")), rows[pos]["time_key"]),
        )
        swing_start = max(0, extreme_pos - 5)
        break_level = min(_as_float(row.get("low")) for row in rows[swing_start : extreme_pos + 1])
        for row in rows[extreme_pos + 1 :]:
            close = _as_float(row.get("close"))
            if close < break_level:
                return L0InternalProbe(
                    ready=True,
                    side=side,
                    time=str(row.get("time") or ""),
                    price=close,
                    reason="l0_internal_positive_area_shrink_swing_break",
                    segment_name=str(segment.get("name") or ""),
                    segment_idx=segment_idx_from_name(segment),
                    break_level=float(break_level),
                    first_area=float(first_area),
                    second_area=float(second_area),
                ).to_dict()
        if has_internal_extreme:
            return L0InternalProbe(
                ready=True,
                side=side,
                time=str(segment.get("t2") or ""),
                price=_as_float(segment.get("p2")),
                reason="l0_internal_positive_area_shrink_extreme",
                segment_name=str(segment.get("name") or ""),
                segment_idx=segment_idx_from_name(segment),
                break_level=0.0,
                first_area=float(first_area),
                second_area=float(second_area),
            ).to_dict()
    return None

