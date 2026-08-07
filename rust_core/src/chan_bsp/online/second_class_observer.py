"""Prospective second-class WATCH observations anchored to first-class shapes."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
from .tail_locator import strict_tail_l0_divergence_evidence
from .tail_projection import project_active_l1_tail


def _rows(payload: Any, key: str = "segments") -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get(key) or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _roots(row: Mapping[str, Any]) -> list[int]:
    try:
        return [int(value) for value in (row.get("source_root_l0_segment_indices") or [])]
    except (TypeError, ValueError):
        return []


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def observe_prospective_second_class_setups(
    *,
    bundle: Mapping[str, Any],
    first_class_events: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Watch the first unresolved return after an official first-class shape."""
    tail = project_active_l1_tail(bundle=bundle, as_of_root_l0_idx=as_of_root_l0_idx)
    if tail is None:
        return []
    levels = bundle.get("levels") or {}
    if not isinstance(levels, Mapping):
        return []
    l0 = _rows(levels.get("L0"))
    l1 = sorted(_rows(levels.get("L1")), key=lambda row: min(_roots(row), default=10**18))
    l0_by_root = {root: row for row in l0 for root in _roots(row)}
    fingerprints = {
        _idx(row): source_fingerprint([l0_by_root[root] for root in _roots(row)])
        for row in l1
        if _roots(row) and all(root in l0_by_root for root in _roots(row))
    }
    events: list[dict[str, Any]] = []
    for raw_anchor in first_class_events:
        anchor = dict(raw_anchor)
        side = str(anchor.get("side") or "").lower()
        if (
            side not in {"buy", "sell"}
            or str(anchor.get("bsp_family") or "") != "first"
            or str(anchor.get("target_level") or "").upper() != "L1"
        ):
            continue
        anchor_fp = str(dict(anchor.get("critical_leg") or {}).get("source_fingerprint") or "")
        matches = [
            (position, row)
            for position, row in enumerate(l1)
            if fingerprints.get(_idx(row)) == anchor_fp
        ]
        if len(matches) != 1:
            continue
        anchor_pos, anchor_leg = matches[0]
        if anchor_pos + 1 >= len(l1):
            continue
        departure = l1[anchor_pos + 1]
        expected_anchor_direction = "down" if side == "buy" else "up"
        expected_departure_direction = "up" if side == "buy" else "down"
        tail_roots = list(tail.get("root_l0_segment_indices") or [])
        departure_roots = _roots(departure)
        if (
            anchor_leg.get("is_sure") is not True
            or departure.get("is_sure") is not True
            or _direction(anchor_leg) != expected_anchor_direction
            or _direction(departure) != expected_departure_direction
            or str(tail.get("direction") or "") != expected_anchor_direction
            or not departure_roots
            or not tail_roots
            or max(departure_roots) + 1 != min(tail_roots)
            or str(anchor_leg.get("t2") or "") != str(departure.get("t1") or "")
            or str(departure.get("t2") or "") != str(tail.get("t1") or "")
            or abs(float(anchor_leg.get("p2") or 0.0) - float(departure.get("p1") or 0.0)) > 1e-10
            or abs(float(departure.get("p2") or 0.0) - float(tail.get("p1") or 0.0)) > 1e-10
        ):
            continue
        departure_fp = fingerprints.get(_idx(departure), "")
        if not departure_fp:
            continue
        locator = (
            strict_tail_l0_divergence_evidence(
                tail=tail,
                l0_rows=l0,
                l0_macd_metrics_by_idx=l0_macd_metrics_by_idx or {},
                side=side,
                as_of_root_l0_idx=as_of_root_l0_idx,
            )
            if l0_macd_metrics_by_idx
            else {
                "status": "BLOCKED",
                "reason": "l0_macd_metrics_unavailable_for_early_positioning",
                "is_current_snapshot_tail": True,
            }
        )
        positioning_ready = str(locator.get("status") or "") == "CONFIRMED"
        positioning_wait = str(locator.get("status") or "") == "PENDING"
        readiness_status = (
            "PROVISIONAL_L0_READY"
            if positioning_ready
            else "WAIT_L0_POSITIONING"
            if positioning_wait
            else "PROSPECTIVE_TAIL_WATCH"
        )
        event = {
            "schema_version": "chan_bsp_prospective_setup_v1",
            "event_id": str(tail["tail_id"]),
            "event_revision": str(tail["tail_revision"]),
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
            "target_level": "L1",
            "locator_level": "L0",
            "bsp_family": "second",
            "bsp_type": "second_buy" if side == "buy" else "second_sell",
            "bsp_code": "2B" if side == "buy" else "2S",
            "side": side,
            "analysis_state": "PROSPECTIVE_TAIL_RESEARCH",
            "state": "PROSPECTIVE_TAIL_RESEARCH",
            "structure_time": str(tail.get("t1") or ""),
            "event_time": str(tail.get("t2") or ""),
            "event_price": float(tail.get("low") if side == "buy" else tail.get("high")),
            "formal_bsp": False,
            "is_prospective": True,
            "projection_layer": "prospective_tail",
            "anchor_first_event": {
                "event_id": str(anchor.get("event_id") or ""),
                "event_revision": str(anchor.get("event_revision") or ""),
                "bsp_code": str(anchor.get("bsp_code") or ""),
                "critical_source_fingerprint": anchor_fp,
            },
            "departure_leg": {
                "segment_idx": _idx(departure),
                "direction": expected_departure_direction,
                "root_l0_segment_indices": departure_roots,
                "source_fingerprint": departure_fp,
            },
            "critical_leg": {
                "segment_idx": None,
                "direction": expected_anchor_direction,
                "root_l0_segment_indices": tail_roots,
                "source_fingerprint": str(tail.get("source_fingerprint") or ""),
            },
            "prospective_tail": tail,
            "structural_candidate": {"first_return_ordinal": 1},
            "readiness": {
                "status": readiness_status,
                "blocker": (
                    ""
                    if positioning_ready
                    else str(locator.get("reason") or "")
                    or "official_l1_first_return_not_confirmed"
                ),
            },
            "locator_confirmation": locator,
            "early_positioning": {
                "status": "READY" if positioning_ready else "PENDING",
                "semantic_status": "engineering_only",
                "formal_second_class_qualified": False,
                "readiness_basis": (
                    "STRICT_L0_DIVERGENCE" if positioning_ready else ""
                ),
                "terminal_leg_state": str(
                    locator.get("terminal_leg_state") or ""
                ),
                "revocable": True,
                "reason": (
                    "current_first_return_internal_l0_divergence_visible"
                    if positioning_ready
                    else str(locator.get("reason") or "")
                ),
            },
            "actionability": {
                "status": "RESEARCH_ONLY" if positioning_ready else "WATCH_ONLY",
                "reason": (
                    "early_l0_positioning_requires_confirmed_official_l1_first_return"
                    if positioning_ready
                    else "revocable_first_return"
                ),
            },
            "trigger": {"status": "BLOCKED", "reason": "prospective_tail_may_only_watch_or_wait"},
            "delivery": {"status": "BLOCKED", "reason": "prospective_setup_not_formal"},
            "chan_movement_qualified": False,
            "chan_movement_qualification_reasons": list(
                tail.get("chan_movement_qualification_reasons") or []
            ),
            "revisions": {
                "bsp_rules_revision": BSP_RULES_REVISION,
                "anchor_event_revision": str(anchor.get("event_revision") or ""),
                "snapshot_revision": str(snapshot_revision),
            },
            "as_of": {
                "root_l0_idx": int(as_of_root_l0_idx),
                "snapshot_mode": "current_live_snapshot",
                "verified": True,
                "snapshot_revision": str(snapshot_revision),
            },
            "as_of_root_l0_idx": int(as_of_root_l0_idx),
            "input_snapshot_mode": "current_live_snapshot",
        }
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)
    return events


__all__ = ["observe_prospective_second_class_setups"]
