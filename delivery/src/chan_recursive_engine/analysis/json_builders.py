from __future__ import annotations

import hashlib
import json
import time
import traceback
from datetime import datetime
from functools import lru_cache
from typing import Any, Mapping, Sequence

from ..signals.bsp_realtime_visibility import (
    DEFAULT_ENTER_REALTIME_MAX_AGE_MINUTES,
    DEFAULT_PREPARE_REALTIME_MAX_AGE_MINUTES,
    annotate_flow_realtime_visibility,
    is_event_realtime_tradeable,
)
from ..signals.provenance_bsp_flow import analyze_l2_l1_l0_bsp_flow

DEFAULT_BSP_RECENT_L2_CASE_COUNT = 5
DEFAULT_BSP_ANALYSIS_TIMEOUT_SECONDS = 45.0
DEFAULT_BSP_ENTER_REALTIME_MAX_AGE_MINUTES = DEFAULT_ENTER_REALTIME_MAX_AGE_MINUTES
DEFAULT_BSP_PREPARE_REALTIME_MAX_AGE_MINUTES = DEFAULT_PREPARE_REALTIME_MAX_AGE_MINUTES
DEFAULT_EA_SIGNAL_EXPIRE_MINUTES = 30
DEFAULT_EA_ATR_PERIOD = 14
DEFAULT_EA_ATR_STOP_MULTIPLIER = 1.5
DEFAULT_EA_ATR_BUFFER_MULTIPLIER = 0.15


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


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


@lru_cache(maxsize=1_000_000)
def _parse_segment_time_text_cached(text: str) -> datetime:
    normalized = text.strip().replace("T", " ").replace("Z", "")
    if not normalized:
        raise ValueError("empty segment time")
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
    raise ValueError(f"invalid segment time: {text}")


def _parse_segment_time_text(value: Any) -> datetime:
    return _parse_segment_time_text_cached(str(value or ""))


def _format_mt5_display_time(value: Any) -> str:
    return _parse_segment_time_text(value).strftime("%Y.%m.%d %H:%M:%S")


def _stable_segment_cutoff(segments: Sequence[Mapping[str, Any]]) -> str:
    """Use the latest source endpoint instead of a scheduler wall clock."""

    parsed: list[datetime] = []
    for raw in segments:
        if not isinstance(raw, Mapping):
            continue
        for field in ("t2", "t1", "time", "datetime", "timestamp", "date"):
            value = raw.get(field)
            if value in (None, ""):
                continue
            try:
                parsed.append(_parse_segment_time_text(value))
            except ValueError:
                continue
    cutoff = max(parsed, default=datetime(1970, 1, 1))
    return cutoff.strftime("%Y-%m-%d %H:%M:%S")


def build_mt5_display_payload(
    segments: Sequence[Mapping[str, Any]],
    *,
    color: str = "red",
    generated_at: str | None = None,
    prefer_display_endpoint: bool = False,
) -> dict[str, Any]:
    display_segments: list[dict[str, Any]] = []
    for index, raw_item in enumerate(segments, start=1):
        raw = dict(raw_item)
        t2_value = raw.get("display_t2") if prefer_display_endpoint and raw.get("display_t2") else raw.get("t2")
        p2_value = raw.get("display_p2") if prefer_display_endpoint and raw.get("display_p2") is not None else raw.get("p2")
        display_segments.append(
            {
                "name": f"seg{index}",
                "t1": _format_mt5_display_time(raw.get("t1")),
                "p1": round(float(raw.get("p1", 0.0) or 0.0), 8),
                "t2": _format_mt5_display_time(t2_value),
                "p2": round(float(p2_value or 0.0), 8),
                "color": str(color),
                "is_sure": bool(raw.get("is_sure", True)),
            }
        )
    revision = "sha256:" + hashlib.sha256(_canonical_json(display_segments).encode("utf-8")).hexdigest()
    return {
        "revision": revision,
        "combined_date": generated_at or _stable_segment_cutoff(segments),
        "segment_count": int(len(display_segments)),
        "segments": display_segments,
    }


def strip_l0_event_analysis_for_export(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    stripped: list[dict[str, Any]] = []
    for item in items:
        action = str(dict(item).get("entry_action") or "").strip().lower()
        if action not in {"enter", "prepare"}:
            continue
        stripped.append(
            {
                key: value
                for key, value in dict(item).items()
                if key not in {"l0_segments", "l0_macd_area_by_idx"}
            }
        )
    return stripped


def strip_bsp_case_for_export(case: Mapping[str, Any]) -> dict[str, Any]:
    case_dict = dict(case or {})
    if not case_dict:
        return {}
    exported_l0_event_analysis = strip_l0_event_analysis_for_export(
        [dict(item) for item in case_dict.get("l0_event_analysis") or []]
    )
    exported_l1_full_event_analysis = strip_l0_event_analysis_for_export(
        [dict(item) for item in case_dict.get("l1_bsp_full_event_analysis") or []]
    )
    exported_enter_count = sum(1 for item in exported_l0_event_analysis if str(item.get("entry_action") or "") == "enter")
    exported_prepare_count = sum(
        1 for item in exported_l0_event_analysis if str(item.get("entry_action") or "") == "prepare"
    )
    exported_full_enter_count = sum(
        1 for item in exported_l1_full_event_analysis if str(item.get("entry_action") or "") == "enter"
    )
    exported_full_prepare_count = sum(
        1 for item in exported_l1_full_event_analysis if str(item.get("entry_action") or "") == "prepare"
    )
    counts = {"enter": int(exported_enter_count), "prepare": int(exported_prepare_count)}
    has_full_l1_bsp = bool(case_dict.get("l1_bsp_full_history") or case_dict.get("l1_bsp_full_event_analysis"))
    if has_full_l1_bsp:
        counts.update({"l1_full_enter": int(exported_full_enter_count), "l1_full_prepare": int(exported_full_prepare_count)})
    exported_case = {
        "parent_l2": dict(case_dict.get("parent_l2") or {}),
        "child_l1_segments": [dict(item) for item in case_dict.get("child_l1_segments") or []],
        "child_l1_count": int(case_dict.get("child_l1_count") or 0),
        "history": dict(case_dict.get("history") or {}),
        "history_event_count": int(case_dict.get("history_event_count") or 0),
        "l0_event_analysis": exported_l0_event_analysis,
        "l1_macd_area_by_idx": dict(case_dict.get("l1_macd_area_by_idx") or {}),
        "counts": counts,
    }
    if has_full_l1_bsp:
        exported_case["l1_bsp_full_history"] = dict(case_dict.get("l1_bsp_full_history") or {})
        exported_case["l1_bsp_full_event_count"] = int(case_dict.get("l1_bsp_full_event_count") or 0)
        exported_case["l1_bsp_full_event_analysis"] = exported_l1_full_event_analysis
    return exported_case


def recent_bsp_cases_for_export(flow: Mapping[str, Any], *, limit: int = 5) -> list[dict[str, Any]]:
    cases = [dict(item) for item in flow.get("cases") or []]
    cases.sort(key=lambda item: int(dict(item.get("parent_l2") or {}).get("idx") or 0), reverse=True)
    return [strip_bsp_case_for_export(item) for item in cases[: max(0, int(limit))]]



def build_bsp_flow_export_payload(
    *,
    symbol: str,
    base_level: str,
    provenance: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    recent_l2_case_count: int = DEFAULT_BSP_RECENT_L2_CASE_COUNT,
    analysis_timeout_seconds: float = DEFAULT_BSP_ANALYSIS_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    timeout_seconds = max(0.0, float(analysis_timeout_seconds))
    deadline = time.monotonic() + timeout_seconds if timeout_seconds > 0 else None
    try:
        flow = analyze_l2_l1_l0_bsp_flow(
            symbol=symbol,
            base_level=base_level,
            provenance=dict(provenance),
            l0_segments=[dict(item) for item in l0_segments],
            klines=[dict(item) for item in klines],
            requested_l2_idx=0,
            recent_l2_case_count=max(1, int(recent_l2_case_count)),
            deadline_monotonic=deadline,
        )
        flow = annotate_flow_realtime_visibility(
            flow,
            latest_kline_time=_latest_kline_time(klines),
            enter_max_age_minutes=DEFAULT_BSP_ENTER_REALTIME_MAX_AGE_MINUTES,
            prepare_max_age_minutes=DEFAULT_BSP_PREPARE_REALTIME_MAX_AGE_MINUTES,
        )
        return {
            "schema_version": "mt5_l2_l1_l0_bsp_flow_v1",
            "status": "ok",
            "symbol": str(symbol),
            "base_level": str(base_level),
            "source": "mt5_periodic_sync",
            "flow_schema_version": str(flow.get("schema_version") or ""),
            "case_count": int(flow.get("case_count") or 0),
            "recent_case_count": max(1, int(recent_l2_case_count)),
            "analysis_timeout_seconds": timeout_seconds,
            "counts": dict(flow.get("counts") or {}),
            "selected_case": strip_bsp_case_for_export(dict(flow.get("selected_case") or {})),
            "recent_cases": recent_bsp_cases_for_export(flow, limit=5),
            "cases": [strip_bsp_case_for_export(dict(item)) for item in flow.get("cases") or []],
        }
    except Exception as exc:
        return {
            "schema_version": "mt5_l2_l1_l0_bsp_flow_v1",
            "status": "error",
            "symbol": str(symbol),
            "base_level": str(base_level),
            "source": "mt5_periodic_sync",
            "case_count": 0,
            "recent_case_count": max(1, int(recent_l2_case_count)),
            "analysis_timeout_seconds": timeout_seconds,
            "counts": {},
            "selected_case": {},
            "recent_cases": [],
            "cases": [],
            "reason": str(exc),
            "traceback": traceback.format_exc(),
        }

def _iter_bsp_events_for_ea(bsp_flow_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    containers = list(bsp_flow_payload.get("recent_cases") or [])
    if not containers:
        containers = list(bsp_flow_payload.get("cases") or [])
    selected_case = dict(bsp_flow_payload.get("selected_case") or {})
    if selected_case:
        containers.append(selected_case)

    seen: set[tuple[str, str, int, str]] = set()
    for raw_case in containers:
        case = dict(raw_case or {})
        for raw_event in case.get("l0_event_analysis") or []:
            event = dict(raw_event or {})
            key = (
                str(event.get("event_side") or ""),
                str(event.get("event_type") or ""),
                _as_int(event.get("anchor_l0_segment_idx")),
                str(event.get("anchor_time") or event.get("confirmation_time") or ""),
            )
            if key in seen:
                continue
            seen.add(key)
            events.append(event)
    return events


def _latest_kline_time(klines: Sequence[Mapping[str, Any]]) -> datetime | None:
    for raw_row in reversed(list(klines)):
        try:
            return _parse_segment_time_text(dict(raw_row).get("time"))
        except ValueError:
            continue
    return None


def _fresh_enter_event_for_ea(
    bsp_flow_payload: Mapping[str, Any],
    *,
    latest_kline_time: datetime | None,
    max_age_minutes: int,
) -> dict[str, Any] | None:
    enter_events: list[tuple[datetime, dict[str, Any]]] = []
    max_age = max(0, int(max_age_minutes))
    for event in _iter_bsp_events_for_ea(bsp_flow_payload):
        if str(event.get("entry_action") or "").strip().lower() != "enter":
            continue
        time_text = str(event.get("anchor_time") or event.get("confirmation_time") or event.get("event_time") or "")
        try:
            anchor_dt = _parse_segment_time_text(time_text)
        except ValueError:
            continue
        if not is_event_realtime_tradeable(event, latest_kline_time=latest_kline_time, max_age_minutes=max_age):
            continue
        enter_events.append((anchor_dt, event))
    if not enter_events:
        return None
    enter_events.sort(key=lambda item: item[0])
    return dict(enter_events[-1][1])


def _average_true_range(klines: Sequence[Mapping[str, Any]], *, period: int = DEFAULT_EA_ATR_PERIOD) -> float:
    rows = [dict(item) for item in klines][-max(1, int(period)) - 1 :]
    if len(rows) < 2:
        return 0.0
    ranges: list[float] = []
    previous_close = _as_float(rows[0].get("close"))
    for row in rows[1:]:
        high = _as_float(row.get("high"), previous_close)
        low = _as_float(row.get("low"), previous_close)
        true_range = max(high - low, abs(high - previous_close), abs(low - previous_close))
        if true_range > 0:
            ranges.append(float(true_range))
        previous_close = _as_float(row.get("close"), previous_close)
    if not ranges:
        return 0.0
    return sum(ranges[-max(1, int(period)) :]) / len(ranges[-max(1, int(period)) :])


def _l0_segment_extreme_stop(
    *,
    side: str,
    anchor_l0_segment_idx: int,
    anchor_time: str = "",
    l0_segments: Sequence[Mapping[str, Any]],
) -> float:
    target_name = f"seg{int(anchor_l0_segment_idx)}"
    anchor_dt: datetime | None = None
    try:
        anchor_dt = _parse_segment_time_text(anchor_time)
    except ValueError:
        anchor_dt = None
    for raw_segment in l0_segments:
        segment = dict(raw_segment)
        if str(segment.get("name") or "") != target_name:
            continue
        if anchor_dt is not None:
            try:
                t1 = _parse_segment_time_text(segment.get("t1"))
                t2 = _parse_segment_time_text(segment.get("t2"))
            except ValueError:
                continue
            if not (min(t1, t2) <= anchor_dt <= max(t1, t2)):
                continue
        p1 = _as_float(segment.get("p1"))
        p2 = _as_float(segment.get("p2"))
        return min(p1, p2) if side == "buy" else max(p1, p2)
    if anchor_dt is not None:
        nearest: tuple[float, dict[str, Any]] | None = None
        for raw_segment in l0_segments:
            segment = dict(raw_segment)
            try:
                t1 = _parse_segment_time_text(segment.get("t1"))
                t2 = _parse_segment_time_text(segment.get("t2"))
            except ValueError:
                continue
            if min(t1, t2) <= anchor_dt <= max(t1, t2):
                p1 = _as_float(segment.get("p1"))
                p2 = _as_float(segment.get("p2"))
                return min(p1, p2) if side == "buy" else max(p1, p2)
            distance = min(abs((anchor_dt - t1).total_seconds()), abs((anchor_dt - t2).total_seconds()))
            if nearest is None or distance < nearest[0]:
                nearest = (distance, segment)
        if nearest is not None:
            p1 = _as_float(nearest[1].get("p1"))
            p2 = _as_float(nearest[1].get("p2"))
            return min(p1, p2) if side == "buy" else max(p1, p2)
    return 0.0


def _build_ea_signal_id(*, symbol: str, base_level: str, side: str, setup_type: str, anchor_l0_segment_idx: int, anchor_time: str) -> str:
    raw = f"{symbol}_{base_level}_{side}_{setup_type}_seg{anchor_l0_segment_idx}_{anchor_time}"
    for old, new in ((" ", "_"), (":", ""), (".", ""), ("-", ""), ("/", ""), ("\\", "")):
        raw = raw.replace(old, new)
    return raw


def _quality_multiplier_for_ea(event: Mapping[str, Any]) -> float:
    if bool(event.get("internal_end_ready")):
        return 1.0
    if bool(event.get("internal_probe_ready")):
        return 0.7
    return 0.5


def build_ea_signal_export_payload(
    *,
    symbol: str,
    base_level: str,
    bsp_flow_payload: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    expire_minutes: int = DEFAULT_EA_SIGNAL_EXPIRE_MINUTES,
) -> dict[str, Any]:
    generated_at = datetime.now().strftime("%Y.%m.%d %H:%M:%S")
    base_payload: dict[str, Any] = {
        "schema_version": "mt5_ea_signal_v1",
        "status": "no_signal",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "source": "mt5_periodic_sync",
        "generated_at": generated_at,
        "signal": {},
    }
    if str(bsp_flow_payload.get("status") or "") != "ok":
        base_payload["status"] = "source_error"
        base_payload["source_status"] = str(bsp_flow_payload.get("status") or "")
        base_payload["reason"] = str(bsp_flow_payload.get("reason") or "")
        return base_payload

    latest_kline_dt = _latest_kline_time(klines)
    event = _fresh_enter_event_for_ea(bsp_flow_payload, latest_kline_time=latest_kline_dt, max_age_minutes=int(expire_minutes))
    if event is None:
        base_payload["reason"] = "no_fresh_enter_signal"
        if latest_kline_dt is not None:
            base_payload["latest_kline_time"] = latest_kline_dt.strftime("%Y.%m.%d %H:%M:%S")
        base_payload["max_enter_age_minutes"] = int(expire_minutes)
        return base_payload

    side = str(event.get("event_side") or "").strip().lower()
    setup_type = str(event.get("event_type") or "").strip()
    anchor_time = str(event.get("anchor_time") or event.get("confirmation_time") or event.get("event_time") or "")
    anchor_l0_segment_idx = _as_int(event.get("anchor_l0_segment_idx"))
    entry_price = _as_float(event.get("anchor_price"), _as_float(event.get("confirmation_price"), _as_float(event.get("event_price"))))
    atr = _average_true_range(klines, period=DEFAULT_EA_ATR_PERIOD)
    buffer = atr * DEFAULT_EA_ATR_BUFFER_MULTIPLIER
    structural_stop = _l0_segment_extreme_stop(side=side, anchor_l0_segment_idx=anchor_l0_segment_idx, anchor_time=anchor_time, l0_segments=l0_segments)
    stop_loss = structural_stop
    min_risk_price = max(atr * DEFAULT_EA_ATR_STOP_MULTIPLIER, entry_price * 0.002)
    if side == "buy":
        if stop_loss > 0:
            stop_loss -= buffer
        if stop_loss <= 0 or stop_loss >= entry_price or abs(entry_price - stop_loss) < min_risk_price:
            stop_loss = entry_price - min_risk_price
    elif side == "sell":
        if stop_loss > 0:
            stop_loss += buffer
        if stop_loss <= 0 or stop_loss <= entry_price or abs(entry_price - stop_loss) < min_risk_price:
            stop_loss = entry_price + min_risk_price

    risk_price = abs(entry_price - stop_loss)
    price_targets = dict(event.get("price_targets") or {})
    structural_target_1 = _as_float(price_targets.get("target_1") or event.get("target_1"))
    structural_target_2 = _as_float(price_targets.get("target_2") or event.get("target_2"))
    if side == "buy":
        take_profit_1 = structural_target_1 if structural_target_1 > entry_price else entry_price + risk_price
        take_profit_2 = structural_target_2 if structural_target_2 > entry_price else entry_price + risk_price * 2
    else:
        take_profit_1 = structural_target_1 if 0 < structural_target_1 < entry_price else entry_price - risk_price
        take_profit_2 = structural_target_2 if 0 < structural_target_2 < entry_price else entry_price - risk_price * 2

    signal_id = _build_ea_signal_id(symbol=str(symbol), base_level=str(base_level), side=side, setup_type=setup_type, anchor_l0_segment_idx=anchor_l0_segment_idx, anchor_time=anchor_time)
    base_payload["status"] = "ok"
    base_payload["signal"] = {
        "id": signal_id,
        "signal_id": signal_id,
        "symbol": str(symbol),
        "base_level": str(base_level),
        "side": side,
        "action": "enter",
        "setup_type": setup_type,
        "anchor_time": anchor_time,
        "anchor_price": round(float(entry_price), 8),
        "anchor_l0_segment_idx": int(anchor_l0_segment_idx),
        "entry_price": round(float(entry_price), 8),
        "stop_loss": round(float(stop_loss), 8),
        "take_profit_1": round(float(take_profit_1), 8),
        "take_profit_2": round(float(take_profit_2), 8),
        "target_1": round(float(structural_target_1), 8) if structural_target_1 > 0 else round(float(take_profit_1), 8),
        "target_1_reason": str(price_targets.get("target_1_reason") or event.get("target_1_reason") or "结构第一目标"),
        "target_2": round(float(structural_target_2), 8) if structural_target_2 > 0 else round(float(take_profit_2), 8),
        "target_2_reason": str(price_targets.get("target_2_reason") or event.get("target_2_reason") or "结构第二目标"),
        "target_3": round(float(_as_float(price_targets.get("target_3") or event.get("target_3"))), 8),
        "target_3_reason": str(price_targets.get("target_3_reason") or event.get("target_3_reason") or ""),
        "price_targets": price_targets,
        "risk_price": round(float(risk_price), 8),
        "risk_model": "chan_structure_target_with_l0_extreme_atr_stop",
        "quality_multiplier": round(float(_quality_multiplier_for_ea(event)), 4),
        "expire_minutes": int(expire_minutes),
        "source_event": {
            "event_idx": _as_int(event.get("event_idx")),
            "event_type": setup_type,
            "event_time": str(event.get("event_time") or ""),
            "event_price": _as_float(event.get("event_price")),
            "entry_action": str(event.get("entry_action") or ""),
            "internal_probe_ready": bool(event.get("internal_probe_ready")),
            "internal_end_ready": bool(event.get("internal_end_ready")),
            "internal_probe_reason": str(event.get("internal_probe_reason") or ""),
            "internal_end_reason": str(event.get("internal_end_reason") or ""),
            "target_1": _as_float(event.get("target_1")),
            "target_1_reason": str(event.get("target_1_reason") or ""),
            "target_2": _as_float(event.get("target_2")),
            "target_2_reason": str(event.get("target_2_reason") or ""),
            "target_3": _as_float(event.get("target_3")),
            "target_3_reason": str(event.get("target_3_reason") or ""),
            "price_targets": price_targets,
        },
    }
    return base_payload


def build_centers_export_payload(*, symbol: str, base_level: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    raw = dict(payload or {})
    layers = raw.get("centers") if isinstance(raw.get("centers"), Mapping) else {}
    return {
        "schema_version": "centers_v1",
        "symbol": str(symbol),
        "base_level": str(base_level),
        "source": "analysis_pipeline",
        "layers": {
            "L0": list(dict(layers).get("L0") or []),
            "L1": list(dict(layers).get("L1") or []),
            "L2": list(dict(layers).get("L2") or []),
        },
        "note": "Empty arrays mean center export is not yet wired to internal ZS records.",
    }


def _display_segment_low_high(segment: Mapping[str, Any]) -> tuple[float, float]:
    p1 = _as_float(dict(segment).get("p1"))
    p2 = _as_float(dict(segment).get("p2"))
    return (min(p1, p2), max(p1, p2))


def build_mt5_center_layer_payload(
    *,
    symbol: str,
    base_level: str,
    level: str,
    segments: Sequence[Mapping[str, Any]],
    generated_at: str | None = None,
    parent_level: str = "",
    parent_name: str = "",
) -> dict[str, Any]:
    """Build the MQ5 drawing contract for one center layer.

    MQ5 intentionally consumes a flat top-level ``centers`` array.  The older
    ``centers_v1/layers`` payload is kept as a legacy analysis artifact and is
    not suitable for the MT5 indicator reader.
    """
    from ..signals.l1_profile import detect_l1_centers

    normalized_level = str(level or "").strip().upper()
    rows = [dict(item) for item in segments]
    detected = detect_l1_centers(rows)
    centers: list[dict[str, Any]] = []
    for detected_center in detected:
        if detected_center.start_pos < 0 or detected_center.end_pos >= len(rows):
            continue
        start_segment = rows[detected_center.start_pos]
        end_segment = rows[detected_center.end_pos]
        involved = rows[detected_center.start_pos : detected_center.end_pos + 1]
        lows_highs = [_display_segment_low_high(item) for item in involved]
        full_low = min((item[0] for item in lows_highs), default=float(detected_center.full_low))
        full_high = max((item[1] for item in lows_highs), default=float(detected_center.full_high))
        center_name = f"{normalized_level}C_{detected_center.center_idx}"
        centers.append(
            {
                "name": center_name,
                "level": normalized_level,
                "center_idx": int(detected_center.center_idx),
                "start_time": _format_mt5_display_time(start_segment.get("t1")),
                "end_time": _format_mt5_display_time(end_segment.get("t2")),
                "zd": round(float(detected_center.core_low), 8),
                "zg": round(float(detected_center.core_high), 8),
                "active_zd": round(float(detected_center.active_core_low), 8),
                "active_zg": round(float(detected_center.active_core_high), 8),
                "dd": round(float(full_low), 8),
                "gg": round(float(full_high), 8),
                "start_segment_idx": int(detected_center.start_segment_idx),
                "end_segment_idx": int(detected_center.end_segment_idx),
                "start_segment_name": str(start_segment.get("name") or ""),
                "end_segment_name": str(end_segment.get("name") or ""),
                "segment_count": int(detected_center.segment_count),
                "source_segment_names": list(detected_center.segment_names),
                "is_sure": all(bool(dict(item).get("is_sure", True)) for item in involved),
                "parent_level": str(parent_level),
                "parent_name": str(parent_name),
            }
        )
    revision = "sha256:" + hashlib.sha256(_canonical_json(centers).encode("utf-8")).hexdigest()
    return {
        "schema_version": "mt5_centers_v1",
        "revision": revision,
        "generated_at": generated_at or datetime.now().strftime("%Y.%m.%d %H:%M:%S"),
        "symbol": str(symbol),
        "base_level": str(base_level),
        "level": normalized_level,
        "source": "analysis_pipeline",
        "center_count": int(len(centers)),
        "centers": centers,
    }


def build_mt5_center_payloads(
    *,
    symbol: str,
    base_level: str,
    display_segments: Mapping[str, Sequence[Mapping[str, Any]]],
    generated_at: str | None = None,
) -> dict[str, dict[str, Any]]:
    return {
        "L1_centers": build_mt5_center_layer_payload(
            symbol=symbol,
            base_level=base_level,
            level="L1",
            segments=list(display_segments.get("L1") or []),
            generated_at=generated_at,
            parent_level="L2",
        ),
        "L2_centers": build_mt5_center_layer_payload(
            symbol=symbol,
            base_level=base_level,
            level="L2",
            segments=list(display_segments.get("L2") or []),
            generated_at=generated_at,
        ),
    }


def build_stock_signals_payload(
    *,
    symbol: str,
    name: str = "",
    base_level: str = "",
    candidates: Sequence[Mapping[str, Any]] | None = None,
    diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    candidate_rows = [dict(item) for item in list(candidates or [])]
    diag = dict(diagnostics or {})
    return {
        "schema_version": "stock_signals_v1",
        "symbol": str(symbol),
        "name": str(name),
        "base_level": str(base_level),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "signals": candidate_rows,
        "summary": {
            "candidate_count": int(len(candidate_rows)),
            "buy_count": int(len(candidate_rows)),
            "sell_count": 0,
            "latest_l2_direction": str(diag.get("l2_direction") or ""),
        },
    }
