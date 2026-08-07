"""Closed-bar decision clock validation."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence


REQUIRED_CLOCK_FIELDS = (
    "as_of_bar_seq",
    "as_of_bar_close_time",
    "generation_seq",
    "snapshot_revision",
    "rules_revision",
)


def _parse_time(value: Any) -> datetime:
    text = str(value or "").strip().replace("T", " ").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    raise ValueError(f"invalid closed-bar time: {value!r}")


def validate_observation_clock(
    clock: Mapping[str, Any],
    *,
    previous_clock: Mapping[str, Any] | None = None,
    events: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Fail closed on missing, non-monotonic, or future-dated evidence."""
    missing = [field for field in REQUIRED_CLOCK_FIELDS if clock.get(field) in (None, "")]
    if missing:
        raise ValueError(f"observation clock missing fields: {', '.join(missing)}")
    normalized = {
        "as_of_bar_seq": int(clock["as_of_bar_seq"]),
        "as_of_bar_close_time": str(clock["as_of_bar_close_time"]),
        "generation_seq": int(clock["generation_seq"]),
        "snapshot_revision": str(clock["snapshot_revision"]),
        "rules_revision": str(clock["rules_revision"]),
    }
    cutoff = _parse_time(normalized["as_of_bar_close_time"])
    if previous_clock:
        if normalized["as_of_bar_seq"] <= int(previous_clock.get("as_of_bar_seq", -1)):
            raise ValueError("observation clock must be strictly monotonic by as_of_bar_seq")
        if normalized["generation_seq"] <= int(previous_clock.get("generation_seq", -1)):
            raise ValueError("observation clock must be strictly monotonic by generation_seq")
        if cutoff <= _parse_time(previous_clock.get("as_of_bar_close_time")):
            raise ValueError("observation clock must be strictly monotonic by close time")
    for event in events:
        source_bar_seq = event.get("source_bar_seq")
        if source_bar_seq is not None and int(source_bar_seq) > normalized["as_of_bar_seq"]:
            raise ValueError("event contains future source_bar_seq evidence")
        for key in ("structure_time", "event_time", "detected_at", "observed_at"):
            value = event.get(key)
            if not value:
                continue
            try:
                evidence_time = _parse_time(value)
            except ValueError:
                continue
            if evidence_time > cutoff:
                raise ValueError(f"event contains future {key} evidence")
        nested_time_fields = (
            (
                "locator_confirmation.confirmed_at",
                dict(event.get("locator_confirmation") or {}).get("confirmed_at"),
            ),
            (
                "trigger.triggered_at",
                dict(event.get("trigger") or {}).get("triggered_at"),
            ),
        )
        for label, value in nested_time_fields:
            if not value:
                continue
            try:
                evidence_time = _parse_time(value)
            except ValueError:
                raise ValueError(f"event contains invalid {label} evidence") from None
            if evidence_time > cutoff:
                raise ValueError(f"event contains future {label} evidence")
    return normalized


__all__ = ["REQUIRED_CLOCK_FIELDS", "validate_observation_clock"]
