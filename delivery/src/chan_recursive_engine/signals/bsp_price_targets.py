from __future__ import annotations

from typing import Any, Mapping, Sequence


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _segment_idx(segment: Mapping[str, Any], fallback: int = 0) -> int:
    value = segment.get("idx")
    if value is not None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback
    name = str(segment.get("name") or "")
    digits = "".join(ch for ch in name if ch.isdigit())
    return int(digits) if digits else fallback


def _high(segment: Mapping[str, Any]) -> float:
    values = [
        _as_float(segment.get("high")),
        _as_float(segment.get("p1")),
        _as_float(segment.get("p2")),
    ]
    return max(value for value in values if value != 0.0) if any(value != 0.0 for value in values) else 0.0


def _low(segment: Mapping[str, Any]) -> float:
    values = [
        _as_float(segment.get("low")),
        _as_float(segment.get("p1")),
        _as_float(segment.get("p2")),
    ]
    non_zero = [value for value in values if value != 0.0]
    return min(non_zero) if non_zero else 0.0


def _segment_direction(segment: Mapping[str, Any]) -> str:
    raw = str(segment.get("dir") or "").strip().lower()
    if raw in {"up", "down"}:
        return raw
    if raw == "上涨":
        return "up"
    if raw == "下跌":
        return "down"
    p1 = _as_float(segment.get("p1"))
    p2 = _as_float(segment.get("p2"))
    return "up" if p2 >= p1 else "down"


def _center_range(event: Mapping[str, Any]) -> tuple[float, float]:
    center = dict(event.get("reference_center_core_range") or {})
    zd = _as_float(center.get("zd"))
    zg = _as_float(center.get("zg"))
    if zd > 0 and zg > 0 and zg >= zd:
        return zd, zg
    return 0.0, 0.0


def _anchor_segment(
    segments: Sequence[Mapping[str, Any]],
    *,
    anchor_l0_segment_idx: int,
) -> Mapping[str, Any]:
    for segment in segments:
        if _segment_idx(segment) == int(anchor_l0_segment_idx):
            return dict(segment)
    return dict(segments[-1]) if segments else {}


def _previous_same_direction_amplitude(
    segments: Sequence[Mapping[str, Any]],
    *,
    anchor_l0_segment_idx: int,
    side: str,
) -> float:
    target_dir = "up" if side == "buy" else "down"
    previous = [
        dict(segment)
        for segment in segments
        if _segment_idx(segment) < int(anchor_l0_segment_idx) and _segment_direction(segment) == target_dir
    ]
    if not previous:
        return 0.0
    segment = previous[-1]
    return abs(_as_float(segment.get("p2")) - _as_float(segment.get("p1")))


def _first_reachable(
    values: Sequence[tuple[float, str]],
    *,
    side: str,
    anchor_price: float,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[float] = set()
    for price, reason in values:
        rounded = round(float(price), 8)
        if rounded <= 0 or rounded in seen:
            continue
        if side == "buy" and rounded <= anchor_price:
            continue
        if side == "sell" and rounded >= anchor_price:
            continue
        seen.add(rounded)
        result.append({"price": rounded, "reason": reason})
        if len(result) >= 3:
            break
    return result


def build_bsp_price_targets(
    *,
    event: Mapping[str, Any],
    l1_segment: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    anchor_l0_segment_idx: int,
    anchor_price: float,
) -> dict[str, Any]:
    side = str(event.get("side") or event.get("event_side") or "").strip().lower()
    setup_type = str(event.get("bsp_type") or event.get("event_type") or "").strip()
    anchor = _anchor_segment(l0_segments, anchor_l0_segment_idx=anchor_l0_segment_idx)
    zd, zg = _center_range(event)
    width = max(0.0, zg - zd)
    mid = (zd + zg) / 2.0 if zd > 0 and zg > 0 else 0.0
    l1_high = _high(l1_segment)
    l1_low = _low(l1_segment)
    previous_amp = _previous_same_direction_amplitude(
        l0_segments,
        anchor_l0_segment_idx=anchor_l0_segment_idx,
        side=side,
    )

    if side == "buy":
        stop_loss = _low(anchor)
        candidates: list[tuple[float, str]]
        if setup_type in {"first_buy_divergence"}:
            candidates = [(zd, "回到最近中枢下沿"), (mid, "回到最近中枢中轴"), (zg, "回到最近中枢上沿")]
        elif setup_type in {"second_buy"}:
            candidates = [(l1_high, "一买后反弹高点"), (zg, "最近中枢上沿"), (zg + width, "中枢宽度上移")]
        elif setup_type in {"third_buy"}:
            candidates = [
                (l1_high, "离开中枢后的前高"),
                (zg + width, "中枢宽度上移"),
                (anchor_price + previous_amp, "上一同向段幅度投影"),
            ]
        elif setup_type in {"center_below_zd_buy"}:
            candidates = [(mid, "中枢中轴"), (zg, "中枢上沿"), (zg + width, "中枢宽度上移")]
        else:
            candidates = [(mid, "结构中轴"), (zg, "结构上沿"), (anchor_price + previous_amp, "同向段幅度投影")]
    elif side == "sell":
        stop_loss = _high(anchor)
        if setup_type in {"first_sell_divergence"}:
            candidates = [(zg, "回到最近中枢上沿"), (mid, "回到最近中枢中轴"), (zd, "回到最近中枢下沿")]
        elif setup_type in {"second_sell"}:
            candidates = [(l1_low, "一卖后回落低点"), (zd, "最近中枢下沿"), (zd - width, "中枢宽度下移")]
        elif setup_type in {"third_sell"}:
            candidates = [
                (l1_low, "离开中枢后的前低"),
                (zd - width, "中枢宽度下移"),
                (anchor_price - previous_amp, "上一同向段幅度投影"),
            ]
        elif setup_type in {"center_above_zg_sell"}:
            candidates = [(mid, "中枢中轴"), (zd, "中枢下沿"), (zd - width, "中枢宽度下移")]
        else:
            candidates = [(mid, "结构中轴"), (zd, "结构下沿"), (anchor_price - previous_amp, "同向段幅度投影")]
    else:
        stop_loss = 0.0
        candidates = []

    targets = _first_reachable(candidates, side=side, anchor_price=float(anchor_price))
    risk = abs(float(anchor_price) - float(stop_loss)) if stop_loss > 0 else 0.0
    for target in targets:
        distance = abs(float(target["price"]) - float(anchor_price))
        target["risk_reward"] = round(distance / risk, 4) if risk > 0 else 0.0

    payload: dict[str, Any] = {
        "schema_version": "bsp_price_targets_v1",
        "side": side,
        "setup_type": setup_type,
        "anchor_price": round(float(anchor_price), 8),
        "stop_loss": round(float(stop_loss), 8) if stop_loss > 0 else 0.0,
        "stop_loss_reason": "买点所在L0线段低点" if side == "buy" else "卖点所在L0线段高点" if side == "sell" else "",
        "targets": targets,
        "reference_center": {"zd": round(zd, 8), "zg": round(zg, 8), "mid": round(mid, 8), "width": round(width, 8)},
        "previous_same_direction_amplitude": round(previous_amp, 8),
    }
    for index, target in enumerate(targets, start=1):
        payload[f"target_{index}"] = target["price"]
        payload[f"target_{index}_reason"] = target["reason"]
        payload[f"risk_reward_{index}"] = target["risk_reward"]
    return payload
