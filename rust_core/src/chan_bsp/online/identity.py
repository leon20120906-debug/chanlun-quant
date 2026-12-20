"""Stable online hypothesis and center identities."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence


def _digest(prefix: str, payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"


def stable_center_content_fingerprint(
    *,
    level: str,
    parent_fingerprint: str,
    core_root_l0_segment_indices: Sequence[int],
    zd: float,
    zg: float,
) -> str:
    """Do not persist rolling ``center_id``; bind stable content instead."""
    return _digest(
        "center",
        {
            "level": str(level).upper(),
            "parent_fingerprint": str(parent_fingerprint),
            "core_root_l0_segment_indices": [int(value) for value in core_root_l0_segment_indices],
            "zd": format(float(zd), ".12g"),
            "zg": format(float(zg), ".12g"),
        },
    )


def stable_third_center_hypothesis_fingerprint(
    *,
    level: str,
    parent_level: str,
    parent_anchor_fingerprint: str,
    core_source_fingerprint: str,
    zd: float,
    zg: float,
) -> str:
    """Freeze the parent *anchor*, not an extendable live parent tail.

    The full parent content fingerprint remains an audit field and is required
    once the parent is final.  A prospective setup, however, must retain one
    identity while that same live parent appends roots.  The first parent atom
    plus the center-core atom content is immutable unless the parent assignment
    or the center itself is actually revised.
    """
    return _digest(
        "third_center_hypothesis",
        {
            "level": str(level).upper(),
            "parent_level": str(parent_level).upper(),
            "parent_anchor_fingerprint": str(parent_anchor_fingerprint),
            "core_source_fingerprint": str(core_source_fingerprint),
            "zd": format(float(zd), ".12g"),
            "zg": format(float(zg), ".12g"),
        },
    )


def stable_hypothesis_id(event: Mapping[str, Any], *, rules_revision: str) -> str:
    """Freeze setup context without binding an extendable terminal-leg fingerprint."""
    family = str(event.get("bsp_family") or "").lower()
    center = dict(event.get("center") or {})
    structural = dict(event.get("structural_candidate") or {})
    anchor = dict(event.get("anchor_first_event") or {})
    if family == "second":
        frozen_reference = str(anchor.get("event_id") or "")
    elif family == "first":
        # The previous-center/run context is frozen while the active terminal
        # leg may extend.  Fall back to event_id only for legacy payloads that
        # do not expose that stable context.
        frozen_reference = (
            str(structural.get("reference_center_context_fingerprint") or "")
            or
            str(structural.get("reference_center_source_fingerprint") or "")
            or str(dict(structural.get("entry_leg") or {}).get("source_fingerprint") or "")
            or str(event.get("event_id") or "")
        )
    elif family == "third":
        departure = dict(event.get("leave_leg") or {})
        critical = dict(event.get("critical_leg") or {})
        tail = dict(event.get("prospective_tail") or {})
        return_roots = [
            int(value)
            for value in (
                critical.get("root_l0_segment_indices")
                or tail.get("root_l0_segment_indices")
                or []
            )
        ]
        return_start_time = str(critical.get("t1") or tail.get("t1") or "")
        frozen_reference = {
            "center_content_fingerprint": (
                str(center.get("hypothesis_fingerprint") or "")
                or str(center.get("content_fingerprint") or "")
                or str(center.get("source_fingerprint") or "")
            ),
            "departure_source_fingerprint": str(
                departure.get("source_fingerprint") or ""
            ),
            "return_start_time": return_start_time,
            "return_start_price": str(
                critical.get("p1")
                if critical.get("p1") is not None
                else tail.get("p1")
                if tail.get("p1") is not None
                else ""
            ),
        }
        if not return_start_time or not frozen_reference["return_start_price"]:
            # Legacy observations may lack source coordinates.
            frozen_reference["return_start_root_l0_idx"] = min(return_roots) if return_roots else None
    else:
        frozen_reference = (
            str(center.get("content_fingerprint") or "")
            or
            str(center.get("source_fingerprint") or "")
            or str(dict(structural.get("reference_center") or {}).get("source_fingerprint") or "")
            or str(event.get("event_id") or "")
        )
    return _digest(
        "setup",
        {
            "symbol": str(event.get("symbol") or "").upper(),
            "base_level": str(event.get("base_level") or "").upper(),
            "target_level": str(event.get("target_level") or "").upper(),
            "family": family,
            "side": str(event.get("side") or "").lower(),
            "frozen_reference": frozen_reference,
            "rules_revision": str(rules_revision),
        },
    )


def stable_signal_id(hypothesis_id: str, event: Mapping[str, Any]) -> str:
    return _digest(
        "signal",
        {
            "hypothesis_id": str(hypothesis_id),
            "bsp_code": str(event.get("bsp_code") or ""),
            "anchor_time": str(event.get("structure_time") or event.get("event_time") or ""),
        },
    )


def stable_l0_trend_turn_anchor_id(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    side: str,
    causal_leg_source_fingerprint: str,
    locator_source_fingerprint: str,
) -> str:
    """Stable identity for the causal lower-level turn evidence ledger.

    The identity is content based.  It intentionally excludes rolling local
    segment indices and all observation clocks so a restart or a window
    renumbering cannot manufacture a second anchor.
    """
    return _digest(
        "l0turn",
        {
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
            "target_level": str(target_level).strip().upper(),
            "side": str(side).strip().lower(),
            "causal_leg_source_fingerprint": str(causal_leg_source_fingerprint),
            "locator_source_fingerprint": str(locator_source_fingerprint),
        },
    )


__all__ = [
    "stable_center_content_fingerprint",
    "stable_third_center_hypothesis_fingerprint",
    "stable_hypothesis_id",
    "stable_signal_id",
    "stable_l0_trend_turn_anchor_id",
]
