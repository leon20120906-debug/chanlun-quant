from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

DEFAULT_ENTER_REALTIME_MAX_AGE_MINUTES = 30
DEFAULT_PREPARE_REALTIME_MAX_AGE_MINUTES = 60

_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y.%m.%d %H:%M:%S",
    "%Y.%m.%d %H:%M",
    "%Y-%m-%d",
    "%Y.%m.%d",
)


def parse_event_time(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def event_anchor_time(event: Mapping[str, Any]) -> datetime | None:
    return (
        parse_event_time(event.get("anchor_time"))
        or parse_event_time(event.get("confirmation_time"))
        or parse_event_time(event.get("event_time"))
    )


def event_required_time(event: Mapping[str, Any]) -> datetime | None:
    candidates = [
        parse_event_time(event.get("confirmation_time")),
        parse_event_time(event.get("projected_macd_time")),
        parse_event_time(event.get("internal_probe_time")),
        parse_event_time(event.get("internal_end_confirm_time")),
        parse_event_time(event.get("internal_end_time")),
        event_anchor_time(event),
    ]
    candidates = [item for item in candidates if item is not None]
    return max(candidates) if candidates else None


def realtime_age_limit_for_action(
    action: str,
    *,
    enter_max_age_minutes: int = DEFAULT_ENTER_REALTIME_MAX_AGE_MINUTES,
    prepare_max_age_minutes: int = DEFAULT_PREPARE_REALTIME_MAX_AGE_MINUTES,
) -> int:
    action_text = str(action or "").strip().lower()
    if action_text == "prepare":
        return max(0, int(prepare_max_age_minutes))
    return max(0, int(enter_max_age_minutes))


def annotate_event_realtime_visibility(
    event: Mapping[str, Any],
    *,
    latest_kline_time: datetime | None,
    enter_max_age_minutes: int = DEFAULT_ENTER_REALTIME_MAX_AGE_MINUTES,
    prepare_max_age_minutes: int = DEFAULT_PREPARE_REALTIME_MAX_AGE_MINUTES,
) -> dict[str, Any]:
    annotated = dict(event)
    action = str(annotated.get("entry_action") or "").strip().lower()
    if action not in {"enter", "prepare"} or latest_kline_time is None:
        return annotated

    anchor_time = event_anchor_time(annotated)
    required_time = event_required_time(annotated)
    max_age = realtime_age_limit_for_action(
        action,
        enter_max_age_minutes=enter_max_age_minutes,
        prepare_max_age_minutes=prepare_max_age_minutes,
    )
    annotated["realtime_max_age_minutes"] = int(max_age)
    if anchor_time is None:
        annotated["realtime_tradeable"] = False
        annotated["late_backfill"] = True
        annotated["realtime_reject_reason"] = "missing_anchor_time"
        return annotated

    anchor_age = (latest_kline_time - anchor_time).total_seconds() / 60.0
    required_age = (latest_kline_time - required_time).total_seconds() / 60.0 if required_time else anchor_age
    annotated["signal_age_minutes"] = round(anchor_age, 4)
    annotated["required_age_minutes"] = round(required_age, 4)
    annotated["visibility_delay_minutes"] = round(required_age, 4)

    stale_anchor = anchor_age < 0 or anchor_age > max_age
    stale_required = required_age < 0 or required_age > max_age
    annotated["late_backfill"] = bool(stale_anchor or stale_required)
    annotated["realtime_tradeable"] = not bool(stale_anchor or stale_required)
    if stale_anchor:
        annotated["realtime_reject_reason"] = "anchor_time_outside_realtime_window"
    elif stale_required:
        annotated["realtime_reject_reason"] = "required_time_outside_realtime_window"
    else:
        annotated["realtime_reject_reason"] = ""
    return annotated


def is_event_realtime_tradeable(
    event: Mapping[str, Any],
    *,
    latest_kline_time: datetime | None,
    max_age_minutes: int,
) -> bool:
    if event.get("realtime_tradeable") is False:
        return False
    anchor_time = event_anchor_time(event)
    if anchor_time is None:
        return False
    if latest_kline_time is None:
        return True
    anchor_age = (latest_kline_time - anchor_time).total_seconds() / 60.0
    if anchor_age < 0 or anchor_age > max(0, int(max_age_minutes)):
        return False
    required_time = event_required_time(event)
    if required_time is not None:
        required_age = (latest_kline_time - required_time).total_seconds() / 60.0
        if required_age < 0 or required_age > max(0, int(max_age_minutes)):
            return False
    return True


def annotate_case_realtime_visibility(
    case: Mapping[str, Any],
    *,
    latest_kline_time: datetime | None,
    enter_max_age_minutes: int = DEFAULT_ENTER_REALTIME_MAX_AGE_MINUTES,
    prepare_max_age_minutes: int = DEFAULT_PREPARE_REALTIME_MAX_AGE_MINUTES,
) -> dict[str, Any]:
    annotated = dict(case)
    for field in ("l0_event_analysis", "l1_bsp_full_event_analysis"):
        if field in annotated:
            annotated[field] = [
                annotate_event_realtime_visibility(
                    dict(item),
                    latest_kline_time=latest_kline_time,
                    enter_max_age_minutes=enter_max_age_minutes,
                    prepare_max_age_minutes=prepare_max_age_minutes,
                )
                for item in annotated.get(field) or []
            ]
    return annotated


def annotate_flow_realtime_visibility(
    flow: Mapping[str, Any],
    *,
    latest_kline_time: datetime | None,
    enter_max_age_minutes: int = DEFAULT_ENTER_REALTIME_MAX_AGE_MINUTES,
    prepare_max_age_minutes: int = DEFAULT_PREPARE_REALTIME_MAX_AGE_MINUTES,
) -> dict[str, Any]:
    annotated = dict(flow)
    if latest_kline_time is None:
        return annotated
    if annotated.get("selected_case"):
        annotated["selected_case"] = annotate_case_realtime_visibility(
            dict(annotated.get("selected_case") or {}),
            latest_kline_time=latest_kline_time,
            enter_max_age_minutes=enter_max_age_minutes,
            prepare_max_age_minutes=prepare_max_age_minutes,
        )
    annotated["cases"] = [
        annotate_case_realtime_visibility(
            dict(item),
            latest_kline_time=latest_kline_time,
            enter_max_age_minutes=enter_max_age_minutes,
            prepare_max_age_minutes=prepare_max_age_minutes,
        )
        for item in annotated.get("cases") or []
    ]
    return annotated
