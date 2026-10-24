"""Causal first-class structure anchors shared by stock and MT5 signals.

Display expiry is deliberately independent of a first point's structural
history.  Only a verified unchanged source prefix can carry these anchors
forward; a strict price break removes them.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

from chan_recursive_engine.a_share.kline_cache import parse_datetime
from chan_recursive_engine.production_api import canonical_revision


def _revision(record: Mapping[str, Any]) -> str:
    return canonical_revision({key: value for key, value in record.items()
                               if key != "anchor_revision"})


def _intact(record: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> bool:
    from .fractal_bsp import fractal_signal_verified
    try:
        event = record["event"]
        count = int(record["first_signal_prefix_rows"])
        first = parse_datetime(record["first_signal_time"])
        endpoint = parse_datetime(event.get("event_time"))
        if (record.get("anchor_revision") != _revision(record)
                or not 0 < count <= len(rows)
                or first is None or endpoint is None or endpoint > first
                or first != parse_datetime(rows[count - 1].get("closed_at")
                                           or rows[count - 1].get("time"))
                or parse_datetime(event.get("confirmation_time")) != first
                or event.get("bsp_code") not in {"1B", "1S"}
                or not fractal_signal_verified(event)):
            return False
        price = float(event["event_price"])
        for row in rows:
            when = parse_datetime(row.get("closed_at") or row.get("time"))
            if when is not None and when > endpoint:
                if (float(row["low"]) < price if event["side"] == "buy"
                        else float(row["high"]) > price):
                    return False
        return True
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def verified_first_class_anchors(
    history: Mapping[str, Any] | None, *, rows: Sequence[Mapping[str, Any]],
    prefix_verified: bool,
) -> list[dict[str, Any]]:
    """Unwrap strictly prior first signals after the caller verifies its epoch."""
    if not prefix_verified:
        return []
    anchors = []
    for record in (history or {}).values():
        if not isinstance(record, Mapping) or not _intact(record, rows):
            continue
        if int(record["first_signal_prefix_rows"]) >= len(rows):
            continue
        event = deepcopy(dict(record["event"]))
        event.update(first_signal_time=record["first_signal_time"],
                     first_signal_prefix_rows=record["first_signal_prefix_rows"],
                     anchor_source_prefix_verified=True)
        anchors.append(event)
    return anchors


def reconcile_first_class_history(
    previous: Mapping[str, Any] | None, events: Sequence[Mapping[str, Any]], *,
    rows: Sequence[Mapping[str, Any]], prefix_verified: bool,
) -> dict[str, Any]:
    from .fractal_bsp import fractal_signal_verified
    history = {str(key): deepcopy(dict(record))
               for key, record in (previous or {}).items()
               if prefix_verified and isinstance(record, Mapping)
               and _intact(record, rows)}
    if not rows:
        return history
    cutoff = str(rows[-1].get("closed_at") or rows[-1].get("time"))
    for event in events:
        if event.get("bsp_code") not in {"1B", "1S"} or not fractal_signal_verified(event):
            continue
        event_id = str(event["event_id"])
        if event_id in history:
            continue
        record = {"event": deepcopy(dict(event)), "first_signal_time": cutoff,
                  "first_signal_prefix_rows": len(rows)}
        record["anchor_revision"] = _revision(record)
        if _intact(record, rows):
            history[event_id] = record
    return history
