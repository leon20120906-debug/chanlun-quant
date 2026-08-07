from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction
from .l0_internal_probe import parse_signal_time, segment_idx_from_name
from .l1_profile import L1Center, detect_l1_centers


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _segment_direction(segment: Mapping[str, Any]) -> str:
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
        return "down"
    if normalized == "sell":
        return "up"
    return "flat"


def _point_low(segment: Mapping[str, Any]) -> float:
    return min(_as_float(segment.get("p1")), _as_float(segment.get("p2")))


def _point_high(segment: Mapping[str, Any]) -> float:
    return max(_as_float(segment.get("p1")), _as_float(segment.get("p2")))


def _row_low(row: Mapping[str, Any]) -> float:
    return _as_float(row.get("low"), min(_as_float(row.get("open")), _as_float(row.get("close"))))


def _row_high(row: Mapping[str, Any]) -> float:
    return _as_float(row.get("high"), max(_as_float(row.get("open")), _as_float(row.get("close"))))


def _row_time(row: Mapping[str, Any]) -> datetime | None:
    current = row.get("time_key")
    if isinstance(current, datetime):
        return current
    try:
        return parse_signal_time(row.get("time"))
    except ValueError:
        return None


def _segment_time_range(segment: Mapping[str, Any]) -> tuple[datetime, datetime] | None:
    try:
        return parse_signal_time(segment.get("t1")), parse_signal_time(segment.get("t2"))
    except ValueError:
        return None


def _segment_indices(segments: Sequence[Mapping[str, Any]]) -> list[int]:
    return [int(segment_idx_from_name(item, fallback=pos + 1)) for pos, item in enumerate(segments)]


def _leg_price_extreme(segments: Sequence[Mapping[str, Any]], *, direction: str) -> tuple[float, dict[str, Any]]:
    rows = [dict(item) for item in segments]
    if direction == "down":
        segment = min(rows, key=_point_low)
        return _point_low(segment), segment
    segment = max(rows, key=_point_high)
    return _point_high(segment), segment


def _leg_area_from_metrics(
    segments: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None,
) -> float:
    if not macd_metrics_by_segment_idx:
        return 0.0
    area = 0.0
    for pos, raw in enumerate(segments):
        idx = int(segment_idx_from_name(raw, fallback=pos + 1))
        metrics = dict(macd_metrics_by_segment_idx.get(idx) or {})
        if direction == "down":
            area += _as_float(metrics.get("negative_area"))
        elif direction == "up":
            area += _as_float(metrics.get("positive_area"))
    return float(area)


def _macd_rows_in_window(
    *,
    start: datetime,
    end: datetime,
    macd_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in macd_rows:
        row = dict(raw)
        time_key = _row_time(row)
        if time_key is None:
            continue
        if start <= time_key <= end:
            row["time_key"] = time_key
            rows.append(row)
    rows.sort(key=lambda item: item["time_key"])
    return rows


def _klines_in_window(
    *,
    start: datetime,
    end: datetime,
    klines: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in klines:
        row = dict(raw)
        time_key = _row_time(row)
        if time_key is None:
            continue
        if start <= time_key <= end:
            row["time_key"] = time_key
            rows.append(row)
    rows.sort(key=lambda item: item["time_key"])
    return rows


def _macd_area(rows: Sequence[Mapping[str, Any]], *, direction: str) -> float:
    if direction == "down":
        return float(sum(abs(min(_as_float(row.get("macd")), 0.0)) for row in rows))
    if direction == "up":
        return float(sum(max(_as_float(row.get("macd")), 0.0) for row in rows))
    return 0.0


def _macd_extreme(rows: Sequence[Mapping[str, Any]], *, direction: str, field: str) -> float:
    values = [_as_float(row.get(field)) for row in rows]
    if direction == "down":
        return float(min(values, default=0.0))
    return float(max(values, default=0.0))


def _pivot_positions(rows: Sequence[Mapping[str, Any]], *, kind: str) -> list[int]:
    positions: list[int] = []
    for pos in range(1, len(rows) - 1):
        previous = rows[pos - 1]
        current = rows[pos]
        following = rows[pos + 1]
        if kind == "low":
            if _row_low(current) <= _row_low(previous) and _row_low(current) <= _row_low(following):
                positions.append(pos)
        else:
            if _row_high(current) >= _row_high(previous) and _row_high(current) >= _row_high(following):
                positions.append(pos)
    return positions


def _last_segment_internal_divergence(
    *,
    side: str,
    segment: Mapping[str, Any],
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    time_range = _segment_time_range(segment)
    if time_range is None:
        return {"confirmed": False, "reason": "missing_last_segment_time_range"}
    start, end = time_range
    rows = _klines_in_window(start=start, end=end, klines=klines)
    scoped_macd = _macd_rows_in_window(start=start, end=end, macd_rows=macd_rows)
    if len(rows) < 5 or len(scoped_macd) < 2:
        return {"confirmed": False, "reason": "insufficient_last_segment_internal_rows"}

    side = str(side or "").strip().lower()
    direction = "down" if side == "buy" else "up" if side == "sell" else "flat"
    if direction == "flat":
        return {"confirmed": False, "reason": "unsupported_side"}

    pivots = _pivot_positions(rows, kind="low" if side == "buy" else "high")
    if len(pivots) < 2:
        return {"confirmed": False, "reason": "missing_two_internal_extremes"}

    best: dict[str, Any] | None = None
    for left, right in zip(pivots, pivots[1:]):
        if right - left < 2:
            continue
        if side == "buy":
            previous_extreme = _row_low(rows[left])
            current_extreme = _row_low(rows[right])
            price_extreme_break = current_extreme < previous_extreme
        else:
            previous_extreme = _row_high(rows[left])
            current_extreme = _row_high(rows[right])
            price_extreme_break = current_extreme > previous_extreme
        if not price_extreme_break:
            continue

        previous_rows = rows[: left + 1]
        current_rows = rows[left + 1 : right + 1]
        previous_times = {_row_time(row) for row in previous_rows}
        current_times = {_row_time(row) for row in current_rows}
        previous_macd = [row for row in scoped_macd if row.get("time_key") in previous_times]
        current_macd = [row for row in scoped_macd if row.get("time_key") in current_times]
        previous_area = _macd_area(previous_macd, direction=direction)
        current_area = _macd_area(current_macd, direction=direction)
        if previous_area <= 0.0 or current_area >= previous_area:
            continue
        if direction == "down":
            dif_divergence = _macd_extreme(current_macd, direction=direction, field="dif") > _macd_extreme(
                previous_macd,
                direction=direction,
                field="dif",
            )
            dea_divergence = _macd_extreme(current_macd, direction=direction, field="dea") > _macd_extreme(
                previous_macd,
                direction=direction,
                field="dea",
            )
        else:
            dif_divergence = _macd_extreme(current_macd, direction=direction, field="dif") < _macd_extreme(
                previous_macd,
                direction=direction,
                field="dif",
            )
            dea_divergence = _macd_extreme(current_macd, direction=direction, field="dea") < _macd_extreme(
                previous_macd,
                direction=direction,
                field="dea",
            )
        support_count = int(sum(1 for flag in (True, dif_divergence, dea_divergence) if flag))
        best = {
            "confirmed": True,
            "reason": "last_l0_segment_internal_macd_divergence",
            "segment_name": str(segment.get("name") or ""),
            "segment_idx": int(segment_idx_from_name(segment)),
            "time": str(rows[right].get("time") or ""),
            "price": float(current_extreme),
            "previous_extreme": float(previous_extreme),
            "current_extreme": float(current_extreme),
            "first_area": float(previous_area),
            "second_area": float(current_area),
            "histogram_area_shrink": True,
            "dif_divergence": bool(dif_divergence),
            "dea_divergence": bool(dea_divergence),
            "macd_support_count": int(support_count),
        }
    return best or {"confirmed": False, "reason": "missing_last_segment_internal_macd_divergence"}


@dataclass(frozen=True)
class L0CenterFirstClassConfirm:
    action: str
    status: str
    side: str
    reason: str
    anchor_l0_segment_name: str
    anchor_l0_segment_idx: int
    anchor_time: str
    anchor_price: float
    evidence: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": str(self.action),
            "status": str(self.status),
            "side": str(self.side),
            "reason": str(self.reason),
            "anchor_l0_segment_name": str(self.anchor_l0_segment_name),
            "anchor_l0_segment_idx": int(self.anchor_l0_segment_idx),
            "anchor_time": str(self.anchor_time),
            "anchor_price": round(float(self.anchor_price), 8),
            "evidence": dict(self.evidence),
        }


def _empty_result(side: str, reason: str, evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return L0CenterFirstClassConfirm(
        action="wait",
        status="watching",
        side=str(side),
        reason=str(reason),
        anchor_l0_segment_name="",
        anchor_l0_segment_idx=0,
        anchor_time="",
        anchor_price=0.0,
        evidence=dict(evidence or {}),
    ).to_dict()


def _connection_leg_before_center(
    *,
    rows: Sequence[Mapping[str, Any]],
    center: L1Center,
    direction: str,
) -> list[dict[str, Any]]:
    candidates = [dict(item) for item in rows[: center.start_pos] if _segment_direction(item) == direction]
    return candidates[-1:] if candidates else []


def _leave_leg_after_center(
    *,
    rows: Sequence[Mapping[str, Any]],
    center: L1Center,
    direction: str,
) -> list[dict[str, Any]]:
    leg: list[dict[str, Any]] = []
    for raw in rows[center.end_pos + 1 :]:
        segment = dict(raw)
        if _segment_direction(segment) == direction:
            leg.append(segment)
    return leg


def confirm_l0_center_first_class_bsp(
    *,
    side: str,
    parent_l1_segment: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]],
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    side = str(side or "").strip().lower()
    direction = _side_direction(side)
    if direction == "flat":
        return _empty_result(side, "unsupported_side")

    rows = [dict(item) for item in l0_segments if _segment_direction(item) in {"up", "down"}]
    rows.sort(key=lambda item: _segment_time_range(item) or (datetime.min, datetime.min))
    if len(rows) < 5:
        return _empty_result(side, "insufficient_l0_segments", {"l0_segment_count": int(len(rows))})

    parent_dir = segment_net_direction(parent_l1_segment)
    centers = detect_l1_centers(rows, parent_l2_dir=parent_dir)
    usable_centers = [center for center in centers if center.start_pos > 0 and center.end_pos < len(rows) - 1]
    if not usable_centers:
        return _empty_result(side, "missing_l0_center", {"center_count": int(len(centers))})
    center = usable_centers[-1]

    connection_leg = _connection_leg_before_center(rows=rows, center=center, direction=direction)
    leave_leg = _leave_leg_after_center(rows=rows, center=center, direction=direction)
    if not connection_leg:
        return _empty_result(side, "missing_center_front_connection_leg", {"center": center.to_dict()})
    if not leave_leg:
        return _empty_result(side, "missing_center_leave_leg", {"center": center.to_dict()})

    connection_extreme, _ = _leg_price_extreme(connection_leg, direction=direction)
    leave_extreme, leave_extreme_segment = _leg_price_extreme(leave_leg, direction=direction)
    if side == "buy":
        break_center_edge = bool(leave_extreme < center.core_low)
        price_extreme_break = bool(leave_extreme < connection_extreme)
    else:
        break_center_edge = bool(leave_extreme > center.core_high)
        price_extreme_break = bool(leave_extreme > connection_extreme)

    connection_area = _leg_area_from_metrics(
        connection_leg,
        direction=direction,
        macd_metrics_by_segment_idx=macd_metrics_by_segment_idx,
    )
    leave_area = _leg_area_from_metrics(
        leave_leg,
        direction=direction,
        macd_metrics_by_segment_idx=macd_metrics_by_segment_idx,
    )
    large_macd_divergence = bool(connection_area > 0.0 and leave_area > 0.0 and leave_area < connection_area)
    large_structure_ready = bool(break_center_edge and price_extreme_break and large_macd_divergence)

    latest_leave_segment = dict(leave_leg[-1])
    internal = _last_segment_internal_divergence(
        side=side,
        segment=latest_leave_segment,
        klines=klines,
        macd_rows=macd_rows,
    )
    evidence = {
        "rule": "l0_center_first_class_confirm",
        "center": center.to_dict(),
        "connection_leg": {
            "segment_indices": _segment_indices(connection_leg),
            "extreme": round(float(connection_extreme), 8),
            "macd_area": round(float(connection_area), 8),
        },
        "leave_leg": {
            "segment_indices": _segment_indices(leave_leg),
            "extreme": round(float(leave_extreme), 8),
            "extreme_segment_idx": int(segment_idx_from_name(leave_extreme_segment)),
            "macd_area": round(float(leave_area), 8),
            "break_center_edge": bool(break_center_edge),
            "price_extreme_break": bool(price_extreme_break),
            "large_macd_divergence": bool(large_macd_divergence),
        },
        "large_structure_ready": bool(large_structure_ready),
        "last_segment_internal_divergence": dict(internal),
    }

    if large_structure_ready and bool(internal.get("confirmed")):
        return L0CenterFirstClassConfirm(
            action="enter",
            status="triggered",
            side=side,
            reason="l0_center_first_class_large_and_last_segment_internal_divergence",
            anchor_l0_segment_name=str(internal.get("segment_name") or latest_leave_segment.get("name") or ""),
            anchor_l0_segment_idx=int(internal.get("segment_idx") or segment_idx_from_name(latest_leave_segment)),
            anchor_time=str(internal.get("time") or latest_leave_segment.get("t2") or ""),
            anchor_price=_as_float(internal.get("price"), leave_extreme),
            evidence=evidence,
        ).to_dict()

    if large_structure_ready:
        return L0CenterFirstClassConfirm(
            action="prepare",
            status="candidate",
            side=side,
            reason="l0_center_first_class_large_divergence_waiting_last_segment_internal_divergence",
            anchor_l0_segment_name=str(latest_leave_segment.get("name") or ""),
            anchor_l0_segment_idx=int(segment_idx_from_name(latest_leave_segment)),
            anchor_time=str(latest_leave_segment.get("t2") or ""),
            anchor_price=float(leave_extreme),
            evidence=evidence,
        ).to_dict()

    return L0CenterFirstClassConfirm(
        action="wait",
        status="watching",
        side=side,
        reason="l0_center_first_class_conditions_not_ready",
        anchor_l0_segment_name=str(latest_leave_segment.get("name") or ""),
        anchor_l0_segment_idx=int(segment_idx_from_name(latest_leave_segment)),
        anchor_time=str(latest_leave_segment.get("t2") or ""),
        anchor_price=float(leave_extreme),
        evidence=evidence,
    ).to_dict()

