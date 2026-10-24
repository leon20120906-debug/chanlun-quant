"""Stable event contract for official same-level BSP analysis."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence


# v13 invalidates advisory state whose first/second-class evidence predates
# complete V33 A/C binding, all-member DD/GG gates, or the second-class anchor
# hard gate.  The orchestrator's mandatory warmup handles persisted old state.
BSP_RULES_REVISION = "chan-l1-bsp-complete-ac-ddgg-second-anchor-v13"


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canonical_decimal(value: Any) -> str:
    """Preserve the supplied decimal value without binary-float rounding."""
    try:
        decimal = Decimal(str(0 if value is None else value))
    except (InvalidOperation, ValueError):
        decimal = Decimal(0)
    if not decimal.is_finite():
        raise ValueError("price fingerprint values must be finite")
    text = format(decimal.normalize(), "f")
    return "0" if text in {"-0", ""} else text


def stable_bsp_event_id(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    bsp_type: str,
    center_source_fingerprint: str,
    leave_source_fingerprint: str,
    critical_source_fingerprint: str,
) -> str:
    """Build an ID stable across local segment renumbering.

    Times and price boundaries identify the economic structure.  Local array
    indices and center IDs are intentionally excluded because a rolling input
    window may renumber them without changing the event.
    """
    identity = {
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
        "target_level": str(target_level).upper(),
        "bsp_type": str(bsp_type),
        "center_source_fingerprint": str(center_source_fingerprint),
        "leave_source_fingerprint": str(leave_source_fingerprint),
        "critical_source_fingerprint": str(critical_source_fingerprint),
    }
    digest = hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()
    return f"bsp_{digest[:32]}"


def source_fingerprint(l0_atoms: Sequence[Mapping[str, Any]]) -> str:
    """Fingerprint L0 content without relying on rolling-window indices."""
    rows = [
        {
            "t1": str(row.get("t1") or ""),
            "t2": str(row.get("t2") or ""),
            "p1": _canonical_decimal(row.get("p1")),
            "p2": _canonical_decimal(row.get("p2")),
            "dir": str(row.get("direction") or row.get("dir") or "").strip().lower(),
        }
        for row in l0_atoms
    ]
    return "sha256:" + hashlib.sha256(_canonical(rows).encode("utf-8")).hexdigest()


_DISPLAY_REVISION_KEYS = frozenset({
    "source_final_unit_label",
    "source_final_unit_labels",
})


def business_revision_payload(value: Any) -> Any:
    """Return the business-semantic revision view of a payload.

    The two ``source_final_unit*`` fields are presentation labels.  They may
    change when a caller chooses a different display vocabulary while the
    underlying event/snapshot is unchanged.  Do not strip any revision fields
    here: revision values are part of the contract and must remain visible to
    comparators and downstream consumers.
    """
    if isinstance(value, Mapping):
        return {
            key: business_revision_payload(item)
            for key, item in value.items()
            if key not in _DISPLAY_REVISION_KEYS
        }
    if isinstance(value, list):
        return [business_revision_payload(item) for item in value]
    if isinstance(value, tuple):
        return [business_revision_payload(item) for item in value]
    return value


def stable_second_class_event_id(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    bsp_type: str,
    first_event_id: str,
    departure_source_fingerprint: str,
    return_source_fingerprint: str,
) -> str:
    identity = {
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
        "target_level": str(target_level).strip().upper(),
        "bsp_type": str(bsp_type),
        "first_event_id": str(first_event_id),
        "departure_source_fingerprint": str(departure_source_fingerprint),
        "return_source_fingerprint": str(return_source_fingerprint),
    }
    digest = hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()
    return f"bsp_{digest[:32]}"


def bsp_event_revision(event: Mapping[str, Any]) -> str:
    payload = {
        key: value
        for key, value in dict(event).items()
        if key not in {"event_revision", "delivery", "generated_at"}
    }
    payload = business_revision_payload(payload)
    return "sha256:" + hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


__all__ = [
    "BSP_RULES_REVISION",
    "bsp_event_revision",
    "business_revision_payload",
    "source_fingerprint",
    "stable_bsp_event_id",
    "stable_second_class_event_id",
]
