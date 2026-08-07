from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .context import SignalContext
from .hierarchy import find_child_segments_by_time, segment_net_direction
from .indicators.macd import compute_macd_rows, parse_time_key
from .l0_profile import build_l0_path_profile_from_parent
from .l1_profile import detect_l1_centers
from .models import TradeSetup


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


def _segment_low_high(segment: Mapping[str, Any]) -> tuple[float, float]:
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    return min(p1, p2), max(p1, p2)


def _find_l1_segment_by_idx(
    *,
    context: SignalContext,
    segment_idx: int | None,
) -> dict[str, Any] | None:
    if segment_idx is None:
        return None
    for fallback, raw in enumerate(context.level("L1").segments):
        segment = dict(raw)
        if _segment_idx(segment, fallback=fallback) == int(segment_idx):
            return segment
    return None


def _macd_config(config: Mapping[str, Any] | None) -> tuple[int, int, int]:
    macd_conf = dict((config or {}).get("macd") or {})
    return (
        int(macd_conf.get("fast", 24)),
        int(macd_conf.get("slow", 52)),
        int(macd_conf.get("signal", 18)),
    )


@dataclass
class L0SegmentMACDMetrics:
    segment_idx: int
    segment_name: str
    direction: str
    t1: str
    t2: str
    p1: float
    p2: float
    price_low: float
    price_high: float
    bar_count: int
    positive_area: float
    negative_area: float
    direction_area: float
    macd_peak_abs: float
    macd_positive_peak: float
    macd_negative_peak_abs: float
    dif_high: float
    dif_low: float
    dea_high: float
    dea_low: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_idx": int(self.segment_idx),
            "segment_name": str(self.segment_name),
            "direction": str(self.direction),
            "t1": str(self.t1),
            "t2": str(self.t2),
            "p1": round(float(self.p1), 8),
            "p2": round(float(self.p2), 8),
            "price_low": round(float(self.price_low), 8),
            "price_high": round(float(self.price_high), 8),
            "bar_count": int(self.bar_count),
            "positive_area": round(float(self.positive_area), 8),
            "negative_area": round(float(self.negative_area), 8),
            "direction_area": round(float(self.direction_area), 8),
            "macd_peak_abs": round(float(self.macd_peak_abs), 8),
            "macd_positive_peak": round(float(self.macd_positive_peak), 8),
            "macd_negative_peak_abs": round(float(self.macd_negative_peak_abs), 8),
            "dif_high": round(float(self.dif_high), 8),
            "dif_low": round(float(self.dif_low), 8),
            "dea_high": round(float(self.dea_high), 8),
            "dea_low": round(float(self.dea_low), 8),
        }


@dataclass
class L0MACDConfirmationProfile:
    available: bool
    side: str
    divergence_dir: str
    structure_completed: bool
    price_extreme_break: bool
    dif_divergence: bool
    dea_divergence: bool
    histogram_area_shrink: bool
    macd_peak_shrink: bool
    cross_confirmed: bool
    confirmed: bool
    reason: str
    previous_leg: L0SegmentMACDMetrics | None = None
    current_leg: L0SegmentMACDMetrics | None = None
    turn_leg: L0SegmentMACDMetrics | None = None
    segment_metrics: list[L0SegmentMACDMetrics] = field(default_factory=list)
    macd_params: dict[str, int] = field(default_factory=dict)
    center_count: int = 0
    first_class_min_center_count: int = 0
    comparison_mode: str = ""
    event_segment_idx: int | None = None
    event_time: str = ""
    event_price: float = 0.0
    divergence_evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "available": bool(self.available),
            "side": str(self.side),
            "divergence_dir": str(self.divergence_dir),
            "structure_completed": bool(self.structure_completed),
            "price_extreme_break": bool(self.price_extreme_break),
            "dif_divergence": bool(self.dif_divergence),
            "dea_divergence": bool(self.dea_divergence),
            "histogram_area_shrink": bool(self.histogram_area_shrink),
            "macd_peak_shrink": bool(self.macd_peak_shrink),
            "cross_confirmed": bool(self.cross_confirmed),
            "confirmed": bool(self.confirmed),
            "reason": str(self.reason),
            "previous_leg": self.previous_leg.to_dict() if self.previous_leg else None,
            "current_leg": self.current_leg.to_dict() if self.current_leg else None,
            "turn_leg": self.turn_leg.to_dict() if self.turn_leg else None,
            "segment_metrics": [item.to_dict() for item in self.segment_metrics],
            "macd_params": dict(self.macd_params),
            "center_count": int(self.center_count),
            "first_class_min_center_count": int(self.first_class_min_center_count),
            "comparison_mode": str(self.comparison_mode),
            "event_time": str(self.event_time),
            "event_price": round(float(self.event_price), 8),
            "divergence_evidence": dict(self.divergence_evidence),
        }
        if self.event_segment_idx is not None:
            payload["event_segment_idx"] = int(self.event_segment_idx)
        return payload


def _first_class_min_center_count(config: Mapping[str, Any] | None) -> int:
    conf = dict(config or {})
    return int(conf.get("first_class_min_center_count", conf.get("l0_first_class_min_center_count", 0)) or 0)


def map_macd_to_l0_segments(
    *,
    segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
    config: Mapping[str, Any] | None = None,
) -> list[L0SegmentMACDMetrics]:
    fast, slow, signal = _macd_config(config)
    resolved_macd_rows = (
        [dict(item) for item in macd_rows]
        if macd_rows is not None
        else compute_macd_rows(klines, fast=fast, slow=slow, signal=signal)
    )
    metrics: list[L0SegmentMACDMetrics] = []
    for pos, raw_segment in enumerate(segments):
        segment = dict(raw_segment)
        start = parse_time_key(segment.get("t1"))
        end = parse_time_key(segment.get("t2"))
        if start is None or end is None:
            continue
        rows = [
            row
            for row in resolved_macd_rows
            if start < row["time_key"] <= end
        ]
        direction = segment_net_direction(segment)
        positive_area = sum(max(_as_float(row.get("macd")), 0.0) for row in rows)
        negative_area = sum(abs(min(_as_float(row.get("macd")), 0.0)) for row in rows)
        macd_values = [_as_float(row.get("macd")) for row in rows]
        dif_values = [_as_float(row.get("dif")) for row in rows]
        dea_values = [_as_float(row.get("dea")) for row in rows]
        price_low, price_high = _segment_low_high(segment)
        direction_area = positive_area if direction == "up" else negative_area
        metrics.append(
            L0SegmentMACDMetrics(
                segment_idx=_segment_idx(segment, fallback=pos),
                segment_name=str(segment.get("name") or ""),
                direction=direction,
                t1=str(segment.get("t1") or ""),
                t2=str(segment.get("t2") or ""),
                p1=_as_float(segment.get("p1")),
                p2=_as_float(segment.get("p2")),
                price_low=price_low,
                price_high=price_high,
                bar_count=int(len(rows)),
                positive_area=float(positive_area),
                negative_area=float(negative_area),
                direction_area=float(direction_area),
                macd_peak_abs=max((abs(item) for item in macd_values), default=0.0),
                macd_positive_peak=max((max(item, 0.0) for item in macd_values), default=0.0),
                macd_negative_peak_abs=max((abs(min(item, 0.0)) for item in macd_values), default=0.0),
                dif_high=max(dif_values, default=0.0),
                dif_low=min(dif_values, default=0.0),
                dea_high=max(dea_values, default=0.0),
                dea_low=min(dea_values, default=0.0),
            )
        )
    return metrics


def _aggregate_leg_metrics(
    *,
    leg_segment_names: Sequence[str],
    direction: str,
    segments_by_name: Mapping[str, Mapping[str, Any]],
    metrics_by_name: Mapping[str, L0SegmentMACDMetrics],
) -> L0SegmentMACDMetrics | None:
    names = [str(name or "") for name in leg_segment_names if str(name or "")]
    if not names:
        return None
    leg_segments = [dict(segments_by_name[name]) for name in names if name in segments_by_name]
    if not leg_segments:
        return None
    leg_metrics = [metrics_by_name[name] for name in names if name in metrics_by_name]
    first_segment = leg_segments[0]
    last_segment = leg_segments[-1]
    price_lows = [_segment_low_high(segment)[0] for segment in leg_segments]
    price_highs = [_segment_low_high(segment)[1] for segment in leg_segments]
    positive_area = float(sum(metric.positive_area for metric in leg_metrics))
    negative_area = float(sum(metric.negative_area for metric in leg_metrics))
    macd_peak_abs = max((metric.macd_peak_abs for metric in leg_metrics), default=0.0)
    macd_positive_peak = max((metric.macd_positive_peak for metric in leg_metrics), default=0.0)
    macd_negative_peak_abs = max((metric.macd_negative_peak_abs for metric in leg_metrics), default=0.0)
    dif_high = max((metric.dif_high for metric in leg_metrics), default=0.0)
    dif_low = min((metric.dif_low for metric in leg_metrics), default=0.0)
    dea_high = max((metric.dea_high for metric in leg_metrics), default=0.0)
    dea_low = min((metric.dea_low for metric in leg_metrics), default=0.0)
    direction_area = positive_area if direction == "up" else negative_area
    return L0SegmentMACDMetrics(
        segment_idx=_segment_idx(last_segment, fallback=len(leg_segments) - 1),
        segment_name=" + ".join(names),
        direction=str(direction),
        t1=str(first_segment.get("t1") or ""),
        t2=str(last_segment.get("t2") or ""),
        p1=_as_float(first_segment.get("p1")),
        p2=_as_float(last_segment.get("p2")),
        price_low=min(price_lows, default=0.0),
        price_high=max(price_highs, default=0.0),
        bar_count=int(sum(metric.bar_count for metric in leg_metrics)),
        positive_area=positive_area,
        negative_area=negative_area,
        direction_area=float(direction_area),
        macd_peak_abs=float(macd_peak_abs),
        macd_positive_peak=float(macd_positive_peak),
        macd_negative_peak_abs=float(macd_negative_peak_abs),
        dif_high=float(dif_high),
        dif_low=float(dif_low),
        dea_high=float(dea_high),
        dea_low=float(dea_low),
    )


def _cross_confirmed(
    *,
    turn_leg: L0SegmentMACDMetrics,
    klines: Sequence[Mapping[str, Any]],
    side: str,
    config: Mapping[str, Any] | None,
) -> bool:
    fast, slow, signal = _macd_config(config)
    rows = compute_macd_rows(klines, fast=fast, slow=slow, signal=signal)
    start = parse_time_key(turn_leg.t1)
    end = parse_time_key(turn_leg.t2)
    if start is None or end is None:
        return False
    leg_rows = [row for row in rows if start < row["time_key"] <= end]
    if len(leg_rows) < 2:
        return False
    for previous, current in zip(leg_rows, leg_rows[1:]):
        previous_diff = _as_float(previous.get("dif")) - _as_float(previous.get("dea"))
        current_diff = _as_float(current.get("dif")) - _as_float(current.get("dea"))
        if side == "buy" and previous_diff <= 0 < current_diff:
            return True
        if side == "sell" and previous_diff >= 0 > current_diff:
            return True
    return False


def build_l0_macd_confirmation_profile(
    *,
    context: SignalContext,
    setup: TradeSetup,
    has_turning_probe: bool,
    config: Mapping[str, Any] | None = None,
) -> L0MACDConfirmationProfile:
    side_dir = _side_direction(setup.side)
    divergence_dir = _opposite_direction(side_dir)
    fast, slow, signal = _macd_config(config)
    params = {"fast": fast, "slow": slow, "signal": signal}
    l1_segment = _find_l1_segment_by_idx(context=context, segment_idx=setup.watch_segment_idx)
    if l1_segment is None:
        return L0MACDConfirmationProfile(
            available=False,
            side=setup.side,
            divergence_dir=divergence_dir,
            structure_completed=False,
            price_extreme_break=False,
            dif_divergence=False,
            dea_divergence=False,
            histogram_area_shrink=False,
            macd_peak_shrink=False,
            cross_confirmed=False,
            confirmed=False,
            reason="missing_l1_watch_segment",
            macd_params=params,
        )

    child_l0_segments = find_child_segments_by_time(
        parent_segment=l1_segment,
        child_segments=context.level("L0").segments,
    )
    center_count = int(len(detect_l1_centers(child_l0_segments, parent_l2_dir=segment_net_direction(l1_segment))))
    min_center_count = _first_class_min_center_count(config)
    metrics = (
        map_macd_to_l0_segments(
            segments=child_l0_segments,
            klines=context.klines,
            config=config,
        )
        if context.klines
        else []
    )
    metrics_by_idx = {int(item.segment_idx): item.to_dict() for item in metrics}
    metrics_by_name = {str(item.segment_name): item for item in metrics if str(item.segment_name)}
    segments_by_name = {
        str(segment.get("name") or f"seg{_segment_idx(segment, fallback=pos)}"): dict(segment)
        for pos, segment in enumerate(child_l0_segments)
    }
    path_profile = build_l0_path_profile_from_parent(
        parent_segment=l1_segment,
        child_segments=child_l0_segments,
        reason="",
        macd_metrics_by_segment_idx=metrics_by_idx if metrics_by_idx else None,
        config=config,
    )
    evidence = dict(path_profile.macd_evidence or {})
    previous_leg = _aggregate_leg_metrics(
        leg_segment_names=[str(item) for item in evidence.get("previous_leg_segment_names") or []],
        direction=divergence_dir,
        segments_by_name=segments_by_name,
        metrics_by_name=metrics_by_name,
    )
    current_leg = _aggregate_leg_metrics(
        leg_segment_names=[str(item) for item in evidence.get("current_leg_segment_names") or []],
        direction=divergence_dir,
        segments_by_name=segments_by_name,
        metrics_by_name=metrics_by_name,
    )
    structure_completed = bool(previous_leg and current_leg)
    price_extreme_break = bool(evidence.get("price_extreme_break"))
    dif_divergence = bool(evidence.get("dif_divergence"))
    dea_divergence = bool(evidence.get("dea_divergence"))
    histogram_area_shrink = bool(evidence.get("histogram_area_shrink"))
    macd_peak_shrink = bool(evidence.get("macd_peak_shrink"))
    cross_confirmed = False
    confirmed = bool(path_profile.confirmed)
    reason = (
        "l0_first_class_divergence_confirmed"
        if confirmed
        else ("l0_first_class_divergence_watch" if bool(has_turning_probe) else "waiting_l0_first_class_structure")
    )
    return L0MACDConfirmationProfile(
        available=bool(context.klines),
        side=setup.side,
        divergence_dir=divergence_dir,
        structure_completed=structure_completed,
        price_extreme_break=price_extreme_break,
        dif_divergence=dif_divergence,
        dea_divergence=dea_divergence,
        histogram_area_shrink=histogram_area_shrink,
        macd_peak_shrink=macd_peak_shrink,
        cross_confirmed=cross_confirmed,
        confirmed=confirmed,
        reason=reason,
        previous_leg=previous_leg,
        current_leg=current_leg,
        turn_leg=None,
        segment_metrics=metrics,
        macd_params=params,
        center_count=int(path_profile.center_count or center_count),
        first_class_min_center_count=min_center_count,
        comparison_mode=str(path_profile.comparison_mode or ""),
        event_segment_idx=path_profile.event_segment_idx,
        event_time=str(path_profile.event_time or ""),
        event_price=float(path_profile.event_price or 0.0),
        divergence_evidence=evidence,
    )
