"""Prospective second-class WATCH observations anchored to first-class shapes."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
from .l0_trend_turn_anchor import (
    ANCHOR_KIND,
    ANCHOR_SCHEMA,
    EVIDENCE_SEMANTICS,
    validate_realtime_l0_trend_turn_anchor_current_structure,
)
from .tail_locator import strict_tail_l0_divergence_evidence
from .tail_projection import (
    evaluate_tail_l0_movement_watch_eligibility,
    project_active_l1_tail,
)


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


def _confirmed(row: Mapping[str, Any]) -> bool:
    return (
        row.get("is_sure") is True
        and str(row.get("unit_type") or "").strip().lower()
        != "boundary_pending"
    )


def _causal_anchor_reference(anchor: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "event_id": str(anchor.get("event_id") or ""),
        "event_revision": str(anchor.get("event_revision") or ""),
        "kind": ANCHOR_KIND,
        "schema": str(anchor.get("anchor_schema") or ANCHOR_SCHEMA),
        "claims_lower_level_first_class": False,
        "evidence_semantics": str(
            anchor.get("evidence_semantics") or EVIDENCE_SEMANTICS
        ),
    }


def _same_level_anchor_event(
    raw: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
) -> dict[str, Any] | None:
    """Unwrap one complete, validated realtime-first ledger envelope.

    A final-snapshot event or a naked event mapping is not evidence that the
    first point was observed online.  Keep this gate fail-closed here as well
    as in the bundle ledger merger because callers can invoke the observer
    directly.
    """
    if str(raw.get("schema_version") or "") != "realtime_first_class_anchor_v1":
        return None
    record_revisions = dict(raw.get("revisions") or {})
    if (
        raw.get("is_backfilled") is not False
        or str(raw.get("state") or "").upper() != "ACTIVE"
        or str(raw.get("status") or "").upper() != "ACTIVE"
        or str(record_revisions.get("bsp_rules_revision") or "")
        != BSP_RULES_REVISION
        or not str(raw.get("signal_id") or "")
        or not str(raw.get("signal_time") or "")
        or str(raw.get("signal_time") or "")
        != str(raw.get("decision_cutoff_time") or "")
    ):
        return None
    nested = raw.get("event")
    if not isinstance(nested, Mapping):
        return None
    event = dict(nested)
    record_scope = dict(raw.get("scope") or {})
    event_scope = dict(event.get("scope") or {})
    event_revisions = dict(event.get("revisions") or {})
    event_as_of = dict(event.get("as_of") or {})
    locator = dict(event.get("locator_confirmation") or {})
    readiness = dict(event.get("readiness") or {})
    try:
        event_cutoff = int(event_as_of.get("root_l0_idx"))
        top_cutoff = int(event.get("as_of_root_l0_idx"))
    except (TypeError, ValueError):
        return None
    if (
        str(raw.get("event_id") or "") != str(event.get("event_id") or "")
        or str(raw.get("event_revision") or "")
        != str(event.get("event_revision") or "")
        or str(event.get("event_revision") or "") != bsp_event_revision(event)
        or str(event.get("bsp_family") or "") != "first"
        or str(event.get("target_level") or "").upper() != "L1"
        or str(event.get("symbol") or event_scope.get("symbol") or "")
        .strip()
        .upper()
        != str(symbol).strip().upper()
        or str(record_scope.get("symbol") or "").strip().upper()
        != str(symbol).strip().upper()
        or str(event.get("base_level") or event_scope.get("base_level") or "")
        .strip()
        .upper()
        != str(base_level).strip().upper()
        or str(record_scope.get("base_level") or "").strip().upper()
        != str(base_level).strip().upper()
        or event.get("is_backfilled") is not False
        or str(event_revisions.get("bsp_rules_revision") or "")
        != BSP_RULES_REVISION
        or event_as_of.get("verified") is not True
        or event_cutoff != top_cutoff
        or event_cutoff > int(as_of_root_l0_idx)
        or str(locator.get("status") or "") != "CONFIRMED"
        or locator.get("is_current_snapshot_tail") is not True
        or str(readiness.get("status") or "") != "NESTING_CONFIRMED"
    ):
        return None
    return event


def observe_prospective_second_class_setups(
    *,
    bundle: Mapping[str, Any],
    first_class_events: Sequence[Mapping[str, Any]],
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    snapshot_revision: str,
    l0_macd_metrics_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    l0_trend_turn_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Watch the first unresolved return after a causal or formal anchor.

    ``first_class_events`` is the already validated same-level realtime lane.
    Causal L0-turn evidence is read only from ``l0_trend_turn_anchor_ledger``;
    the bundle builder supplies the ledger from the previous prefix and never
    the candidates created by the current prefix.
    """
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
    confirmed_l1 = [row for row in l1 if _confirmed(row) and _roots(row)]
    last_confirmed_l1 = (
        max(confirmed_l1, key=lambda row: max(_roots(row)))
        if confirmed_l1
        else None
    )

    # Same-level realtime anchors are intentionally considered first.  A
    # causal L0-turn anchor may coexist with one and must not create a second
    # hypothesis for the same prospective tail.
    anchor_sources: list[tuple[dict[str, Any], str]] = []
    for raw_anchor in first_class_events:
        if not isinstance(raw_anchor, Mapping):
            continue
        anchor = _same_level_anchor_event(
            raw_anchor,
            symbol=symbol,
            base_level=base_level,
            as_of_root_l0_idx=int(as_of_root_l0_idx),
        )
        if anchor is None:
            continue
        side = str(anchor.get("side") or "").lower()
        if (
            side in {"buy", "sell"}
            and str(anchor.get("bsp_family") or "") == "first"
            and str(anchor.get("target_level") or "").upper() == "L1"
        ):
            anchor_sources.append((anchor, "same_level_realtime_first"))

    causal_seen: set[tuple[str, str]] = set()
    for raw_record in l0_trend_turn_anchor_ledger or ():
        if not isinstance(raw_record, Mapping):
            continue
        valid, _ = validate_realtime_l0_trend_turn_anchor_current_structure(
            raw_record,
            bundle=bundle,
            symbol=symbol,
            base_level=base_level,
            as_of_root_l0_idx=int(as_of_root_l0_idx),
            target_level="L1",
        )
        if not valid:
            continue
        anchor = raw_record.get("event")
        if not isinstance(anchor, Mapping):
            continue
        anchor = dict(anchor)
        anchor_as_of = dict(anchor.get("as_of") or {})
        try:
            anchor_cutoff = int(anchor_as_of.get("root_l0_idx"))
        except (TypeError, ValueError):
            continue
        # Prior-prefix isolation is strict.  An anchor observed on this
        # cutoff cannot feed this observer until the next prefix.
        if anchor_cutoff >= int(as_of_root_l0_idx):
            continue
        key = (
            str(anchor.get("event_id") or ""),
            str(anchor.get("event_revision") or ""),
        )
        if not key[0] or key in causal_seen:
            continue
        causal_seen.add(key)
        anchor_sources.append((anchor, "small_level_to_large_level_engineering"))

    events: list[dict[str, Any]] = []
    emitted_tail_keys: set[tuple[str, str]] = set()
    for anchor, anchor_path in anchor_sources:
        side = str(anchor.get("side") or "").lower()
        is_causal = anchor_path.startswith("small_level")
        if side not in {"buy", "sell"}:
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
        if is_causal:
            # The first reverse departure must be the current last confirmed
            # L1 leg.  If another confirmed leg already follows it, the
            # historical anchor is no longer the active setup.
            if (
                last_confirmed_l1 is None
                or _idx(departure) != _idx(last_confirmed_l1)
            ):
                continue
        departure_fp = fingerprints.get(_idx(departure), "")
        if not departure_fp:
            continue
        # Reuse the formal detector's hard anchor rule before any L0 locator
        # work.  The projected tail's full high/low catches an intratail break
        # that an endpoint-only comparison would miss.
        from ..second_class import (
            _second_class_extreme_gate,
            _second_class_first_extreme,
        )

        first_extreme = _second_class_first_extreme(anchor, anchor_leg, side)
        return_extreme = tail.get("low" if side == "buy" else "high")
        extreme_gate = _second_class_extreme_gate(
            side=side,
            first_extreme=first_extreme,
            return_extreme=return_extreme,
        )
        if extreme_gate["passed"] is not True:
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
        watch_eligibility = (
            evaluate_tail_l0_movement_watch_eligibility(
                bundle=bundle,
                tail=tail,
            )
            if is_causal
            else {}
        )
        if is_causal and str(watch_eligibility.get("status") or "") == "PREWATCH":
            readiness_status = "WAIT_L0_MOVEMENT_CORE"
        tail_key = (str(tail.get("tail_id") or ""), side)
        if tail_key in emitted_tail_keys:
            continue
        emitted_tail_keys.add(tail_key)
        anchor_reference = (
            _causal_anchor_reference(anchor)
            if is_causal
            else {
                "event_id": str(anchor.get("event_id") or ""),
                "event_revision": str(anchor.get("event_revision") or ""),
                "kind": "realtime_first_class",
                "schema": "realtime_first_class_anchor_v1",
                "claims_lower_level_first_class": None,
                "evidence_semantics": "",
            }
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
                "anchor_kind": ANCHOR_KIND if is_causal else "realtime_first_class",
                "anchor_schema": str(anchor.get("anchor_schema") or "")
                if is_causal
                else "realtime_first_class_anchor_v1",
                "claims_lower_level_first_class": False if is_causal else None,
                "evidence_semantics": str(anchor.get("evidence_semantics") or "")
                if is_causal
                else "",
            },
            "second_class_path": (
                "small_level_to_large_level_engineering_anchor"
                if is_causal
                else "same_level_realtime_first_anchor"
            ),
            "anchor_reference": anchor_reference,
            "claims_lower_level_first_class": False if is_causal else None,
            "evidence_semantics": (
                str(anchor.get("evidence_semantics") or EVIDENCE_SEMANTICS)
                if is_causal
                else ""
            ),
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
                    and not (
                        is_causal
                        and str(watch_eligibility.get("status") or "") == "PREWATCH"
                    )
                    else "official_l0_movement_core_not_formed"
                    if is_causal
                    and str(watch_eligibility.get("status") or "") == "PREWATCH"
                    else str(locator.get("reason") or "")
                    or "official_l1_first_return_not_confirmed"
                ),
            },
            "watch_stage_eligibility": watch_eligibility,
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
                "status": (
                    "WATCH_ONLY"
                    if is_causal
                    and str(watch_eligibility.get("status") or "") == "PREWATCH"
                    else "RESEARCH_ONLY"
                    if positioning_ready
                    else "WATCH_ONLY"
                ),
                "reason": (
                    "official_l0_movement_core_not_formed"
                    if is_causal
                    and str(watch_eligibility.get("status") or "") == "PREWATCH"
                    else "early_l0_positioning_requires_confirmed_official_l1_first_return"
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
        if is_causal and str(watch_eligibility.get("status") or "") == "PREWATCH":
            event["analysis_lane"] = "current_prewatch"
            event["analysis_state"] = event["state"] = "PREWATCH"
            event["readiness"]["blocker"] = "official_l0_movement_core_not_formed"
        else:
            event["analysis_lane"] = "current_growth"
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)
    return events


__all__ = ["observe_prospective_second_class_setups"]
