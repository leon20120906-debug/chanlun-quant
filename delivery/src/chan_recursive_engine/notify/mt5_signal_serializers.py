from __future__ import annotations

from typing import Any, Mapping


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


def mt5_signal_push_item_to_dict(item: Any) -> dict[str, Any]:
    return {
        "symbol": str(getattr(item, "symbol", "")),
        "base_level": str(getattr(item, "base_level", "")),
        "side": str(getattr(item, "side", "")),
        "action": str(getattr(item, "action", "")),
        "setup_type": str(getattr(item, "setup_type", "")),
        "signal_id": str(getattr(item, "signal_id", "")),
        "time": str(getattr(item, "time", "")),
        "price": round(float(getattr(item, "price", 0.0)), 8),
        "l2_idx": int(getattr(item, "l2_idx", 0)),
        "l1_segment_idx": int(getattr(item, "l1_segment_idx", 0)),
        "l0_segment_idx": int(getattr(item, "l0_segment_idx", 0)),
        "confirmation_source": str(getattr(item, "confirmation_source", "")),
        "target_1": round(float(getattr(item, "target_1", 0.0)), 8),
        "target_2": round(float(getattr(item, "target_2", 0.0)), 8),
        "target_3": round(float(getattr(item, "target_3", 0.0)), 8),
        "stop_loss": round(float(getattr(item, "stop_loss", 0.0)), 8),
        "local_time": str(getattr(item, "local_time", "")),
        "market_clock_gap_minutes": round(float(getattr(item, "market_clock_gap_minutes", 0.0)), 4),
    }


def mt5_signal_push_item_from_dict(data: Mapping[str, Any]) -> Any:
    from .mt5_signal_push import MT5SignalPushItem

    raw = dict(data)
    return MT5SignalPushItem(
        symbol=str(raw.get("symbol") or ""),
        base_level=str(raw.get("base_level") or ""),
        side=str(raw.get("side") or ""),
        action=str(raw.get("action") or ""),
        setup_type=str(raw.get("setup_type") or ""),
        signal_id=str(raw.get("signal_id") or ""),
        time=str(raw.get("time") or ""),
        price=_as_float(raw.get("price")),
        l2_idx=_as_int(raw.get("l2_idx")),
        l1_segment_idx=_as_int(raw.get("l1_segment_idx")),
        l0_segment_idx=_as_int(raw.get("l0_segment_idx")),
        confirmation_source=str(raw.get("confirmation_source") or ""),
        target_1=_as_float(raw.get("target_1")),
        target_2=_as_float(raw.get("target_2")),
        target_3=_as_float(raw.get("target_3")),
        stop_loss=_as_float(raw.get("stop_loss")),
        local_time=str(raw.get("local_time") or ""),
        market_clock_gap_minutes=_as_float(raw.get("market_clock_gap_minutes")),
    )
