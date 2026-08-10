"""Realtime first-class anchor ledger helpers."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence


def append_realtime_first_class_anchor(
    ledger: Sequence[Mapping[str, Any]],
    *,
    event: Mapping[str, Any],
    signal: Mapping[str, Any],
) -> list[dict[str, Any]]:
    rows = [deepcopy(dict(row)) for row in ledger]
    if str(event.get("bsp_family") or "") != "first" or signal.get("is_backfilled") is not False:
        return rows
    event_id = str(event.get("event_id") or "")
    if not event_id or any(str(row.get("event_id") or "") == event_id for row in rows):
        return rows
    rows.append(
        {
            "schema_version": "realtime_first_class_anchor_v1",
            "event_id": event_id,
            "event_revision": str(event.get("event_revision") or ""),
            "signal_id": str(signal.get("signal_id") or ""),
            "bsp_code": str(event.get("bsp_code") or ""),
            "side": str(event.get("side") or ""),
            "target_level": str(event.get("target_level") or ""),
            "state": "ACTIVE",
            "status": "ACTIVE",
            "scope": deepcopy(dict(event.get("scope") or {
                "symbol": event.get("symbol") or "",
                "base_level": event.get("base_level") or "",
            })),
            "anchor_time": str(signal.get("anchor_time") or ""),
            "first_seen_time": str(signal.get("first_seen_time") or ""),
            "evidence_complete_time": str(signal.get("evidence_complete_time") or ""),
            "signal_time": str(signal.get("signal_time") or ""),
            "decision_cutoff_time": str(signal.get("decision_cutoff_time") or ""),
            "first_seen_generation": int(signal.get("first_seen_generation") or 0),
            "is_backfilled": False,
            "critical_source_fingerprint": str(
                dict(event.get("critical_leg") or {}).get("source_fingerprint") or ""
            ),
            "revisions": deepcopy(dict(event.get("revisions") or {})),
            "event": deepcopy(dict(event)),
        }
    )
    return rows


__all__ = ["append_realtime_first_class_anchor"]
