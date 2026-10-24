"""Prospective first-class WATCH observations from a live second center."""
from __future__ import annotations

from typing import Any, Mapping

from ..events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
from ..outer_intervals import center_range_violations
from ..first_class import (
    _center_relation,
    _center_source_roots,
    _confirmed_center_members,
    _confirmed,
    _contiguous_legs,
    _idx,
    _parent_scope,
    _rows,
    _roots,
)
from .tail_projection import project_active_l1_tail
from .tail_locator import strict_tail_l0_divergence_evidence


def _direction(row: Mapping[str, Any]) -> str:
    value = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return value if value in {"up", "down"} else ""


def observe_prospective_first_class_setups(
    *,
    bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Watch a possible terminal trend leg without promoting the live tail."""
    tail = project_active_l1_tail(bundle=bundle, as_of_root_l0_idx=as_of_root_l0_idx)
    if tail is None:
        return []
    levels = bundle.get("levels") or {}
    centers_by_level = bundle.get("centers_by_level") or {}
    if not isinstance(levels, Mapping) or not isinstance(centers_by_level, Mapping):
        return []
    l0 = _rows(levels.get("L0"), "segments")
    l1 = sorted(_rows(levels.get("L1"), "segments"), key=_idx)
    centers = sorted(_rows(centers_by_level.get("L1"), "centers"), key=lambda row: int(row.get("start_seg_idx") or -1))
    l0_by_root = {root: row for row in l0 for root in _roots(row)}
    l1_by_idx = {_idx(row): row for row in l1}
    by_parent: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    scopes: dict[tuple[str, ...], dict[str, Any]] = {}
    for center in centers:
        parent_key, scope = _parent_scope(
            center,
            target_level="L1",
            levels=levels,
            l0_by_root=l0_by_root,
        )
        if scope.get("binding") not in {
            "final_parent_provenance",
            "official_boundary_pending_parent_provenance",
        }:
            continue
        by_parent.setdefault(parent_key, []).append(center)
        scopes[parent_key] = scope
    events: list[dict[str, Any]] = []
    for parent_key, group in by_parent.items():
        if len(group) < 2:
            continue
        if center_range_violations(group, l1_by_idx):
            # A prospective terminal leg cannot revive a parent whose
            # authoritative center members already overlap or touch in DD/GG.
            continue
        previous_center, current_center = group[-2:]
        scope_binding = str(scopes[parent_key].get("binding") or "")
        previous_lifecycle = str(
            previous_center.get("lifecycle_state") or ""
        )
        current_lifecycle = str(current_center.get("lifecycle_state") or "")
        if scope_binding == "final_parent_provenance":
            valid_lifecycle_pair = (
                previous_lifecycle != "LIVE_TAIL_OPEN"
                and current_lifecycle == "LIVE_TAIL_OPEN"
            )
        else:
            valid_lifecycle_pair = (
                previous_lifecycle == "LIVE_TAIL_OPEN"
                and current_lifecycle == "LIVE_TAIL_OPEN"
            )
        if not valid_lifecycle_pair:
            continue
        trend = _center_relation(previous_center, current_center)
        if (
            trend not in {"up", "down"}
            or str(current_center.get("parent_direction") or "").lower() != trend
            or str(tail.get("direction") or "") != trend
        ):
            continue
        previous_members = _confirmed_center_members(previous_center, l1_by_idx)
        current_members = _confirmed_center_members(current_center, l1_by_idx)
        if not previous_members or not current_members:
            continue
        try:
            current_core_start_idx = int(current_center.get("core_start_seg_idx"))
        except (TypeError, ValueError):
            continue
        current_core_position = next(
            (
                position
                for position, row in enumerate(l1)
                if _idx(row) == current_core_start_idx
            ),
            None,
        )
        if current_core_position is None or current_core_position <= 0:
            continue
        reference_leg = l1[current_core_position - 1]
        current_first = l1_by_idx.get(current_core_start_idx)
        current_end = l1_by_idx.get(int(current_center.get("end_seg_idx") or -1))
        if (
            current_first is None
            or current_end is None
            or not _confirmed(reference_leg)
            or _direction(reference_leg) != trend
            or _direction(current_end) == trend
            or not _contiguous_legs(reference_leg, current_first)
        ):
            continue
        tail_roots = list(tail.get("root_l0_segment_indices") or [])
        current_end_roots = _roots(current_end)
        if (
            not tail_roots
            or not current_end_roots
            or max(current_end_roots) + 1 != min(tail_roots)
            or str(current_end.get("t2") or "") != str(tail.get("t1") or "")
            or abs(float(current_end.get("p2") or 0.0) - float(tail.get("p1") or 0.0)) > 1e-10
        ):
            continue
        previous_extreme = (
            max(float(reference_leg.get("p1") or 0.0), float(reference_leg.get("p2") or 0.0))
            if trend == "up"
            else min(float(reference_leg.get("p1") or 0.0), float(reference_leg.get("p2") or 0.0))
        )
        current_extreme = float(tail.get("high") if trend == "up" else tail.get("low"))
        if not (
            current_extreme > previous_extreme
            if trend == "up"
            else current_extreme < previous_extreme
        ):
            continue
        previous_core = {
            **dict(previous_center),
            "segment_indices": list(
                previous_center.get("core_segment_indices")
                or previous_center.get("segment_indices")
                or []
            ),
        }
        current_core = {
            **dict(current_center),
            "segment_indices": list(
                current_center.get("core_segment_indices")
                or current_center.get("segment_indices")
                or []
            ),
        }
        context_roots = sorted(
            set(
                _center_source_roots(previous_core, l1_by_idx)
                + _center_source_roots(current_core, l1_by_idx)
            )
        )
        if not context_roots or any(root not in l0_by_root for root in context_roots):
            continue
        context_fp = source_fingerprint([l0_by_root[root] for root in context_roots])
        side = "sell" if trend == "up" else "buy"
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
            "bsp_family": "first",
            "bsp_type": "first_sell" if side == "sell" else "first_buy",
            "bsp_code": "1S" if side == "sell" else "1B",
            "side": side,
            "analysis_state": "PROSPECTIVE_TAIL_RESEARCH",
            "state": "PROSPECTIVE_TAIL_RESEARCH",
            "structure_time": str(tail.get("t1") or ""),
            "event_time": str(tail.get("t2") or ""),
            "event_price": current_extreme,
            "formal_bsp": False,
            "is_prospective": True,
            "projection_layer": "prospective_tail",
            "critical_leg": {
                "segment_idx": None,
                "direction": trend,
                "root_l0_segment_indices": tail_roots,
                "source_fingerprint": str(tail.get("source_fingerprint") or ""),
            },
            "prospective_tail": tail,
            "structural_candidate": {
                "trend_direction": trend,
                "center_count_minimum": 2,
                "parent_scope": scopes[parent_key],
                "center_lifecycle_states": [
                    previous_lifecycle,
                    current_lifecycle,
                ],
                "reference_center_context_fingerprint": context_fp,
                "previous_price_extreme": previous_extreme,
                "current_price_extreme": current_extreme,
                "price_extreme_break": True,
            },
            "readiness": {
                "status": readiness_status,
                "blocker": (
                    ""
                    if positioning_ready
                    else str(locator.get("reason") or "")
                    or (
                        "boundary_pending_parent_and_terminal_l1_movement_not_confirmed"
                        if scope_binding
                        == "official_boundary_pending_parent_provenance"
                        else "live_center_terminal_l1_movement_not_confirmed"
                    )
                ),
            },
            "locator_confirmation": locator,
            "early_positioning": {
                "status": "READY" if positioning_ready else "PENDING",
                "semantic_status": "engineering_only",
                "formal_first_class_qualified": False,
                "readiness_basis": (
                    "STRICT_L0_DIVERGENCE" if positioning_ready else ""
                ),
                "terminal_leg_state": str(
                    locator.get("terminal_leg_state") or ""
                ),
                "revocable": True,
                "reason": (
                    "current_terminal_l1_tail_internal_l0_divergence_visible"
                    if positioning_ready
                    else str(locator.get("reason") or "")
                ),
            },
            "actionability": {
                "status": "RESEARCH_ONLY" if positioning_ready else "WATCH_ONLY",
                "reason": (
                    "early_l0_positioning_requires_formal_l1_trend_and_terminal_leg"
                    if positioning_ready
                    else "revocable_live_center_tail"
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


__all__ = ["observe_prospective_first_class_setups"]
