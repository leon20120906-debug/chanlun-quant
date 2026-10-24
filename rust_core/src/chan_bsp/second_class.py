"""Second-class BSP candidates anchored to a confirmed strict first-class event."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint, stable_second_class_event_id
from .semantics import engineering_semantic_mapping
from .online.l0_trend_turn_anchor import (
    ANCHOR_KIND,
    validate_realtime_l0_trend_turn_anchor_current_structure,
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


def _direction(row: Mapping[str, Any]) -> str:
    raw = str(row.get("direction") or row.get("dir") or "").strip().lower()
    return raw if raw in {"up", "down"} else ""


def _roots(row: Mapping[str, Any]) -> list[int]:
    value = row.get("source_root_l0_segment_indices") or []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    try:
        return [int(item) for item in value]
    except (TypeError, ValueError):
        return []


def _confirmed(row: Mapping[str, Any]) -> bool:
    return row.get("is_sure") is True and str(row.get("unit_type") or "").lower() != "boundary_pending"


def _low(row: Mapping[str, Any]) -> float:
    values = [float(row.get("p1") or 0.0), float(row.get("p2") or 0.0)]
    if row.get("low") is not None:
        values.append(float(row["low"]))
    return min(values)


def _high(row: Mapping[str, Any]) -> float:
    values = [float(row.get("p1") or 0.0), float(row.get("p2") or 0.0)]
    if row.get("high") is not None:
        values.append(float(row["high"]))
    return max(values)


def _finite_number(value: Any) -> float | None:
    """Return one finite price, keeping missing/NaN evidence fail-closed."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _second_class_first_extreme(
    anchor: Mapping[str, Any],
    anchor_leg: Mapping[str, Any],
    side: str,
) -> float | None:
    """Resolve the first-point anchor from evidence, then authoritative geometry."""
    candidate = dict(anchor.get("structural_candidate") or {})
    if "first_extreme" in candidate:
        return _finite_number(candidate.get("first_extreme"))
    keys = ["p1", "p2"]
    envelope_key = "low" if side == "buy" else "high"
    if envelope_key in anchor_leg:
        keys.append(envelope_key)
    values = [_finite_number(anchor_leg.get(key)) for key in keys]
    if any(value is None for value in values):
        return None
    return min(values) if side == "buy" else max(values)


def _second_class_extreme_gate(
    *,
    side: str,
    first_extreme: Any,
    return_extreme: Any,
) -> dict[str, Any]:
    """Enforce the defining 2B/2S anchor: equality holds, a strict break fails."""
    first = _finite_number(first_extreme)
    returned = _finite_number(return_extreme)
    if side not in {"buy", "sell"} or first is None or returned is None:
        return {
            "passed": False,
            "reason": "second_class_anchor_extreme_evidence_missing_or_non_finite",
            "first_extreme": first,
            "return_extreme": returned,
        }
    broken = returned < first if side == "buy" else returned > first
    return {
        "passed": not broken,
        "reason": "" if not broken else "second_class_first_extreme_strictly_broken",
        "first_extreme": first,
        "return_extreme": returned,
        "operator": ">=" if side == "buy" else "<=",
    }


def _valid_three_leg_roots(groups: Sequence[Sequence[int]], cutoff: int) -> bool:
    normalized = [[int(root) for root in group] for group in groups]
    if len(normalized) != 3 or any(not group for group in normalized):
        return False
    if any(group != list(range(min(group), max(group) + 1)) for group in normalized):
        return False
    if any(max(group) > cutoff for group in normalized):
        return False
    return all(max(left) + 1 == min(right) for left, right in zip(normalized, normalized[1:]))


def _legs_are_continuous(legs: Sequence[Mapping[str, Any]]) -> bool:
    """Require exact endpoint/time hand-off for one completed target-level sequence."""
    for left, right in zip(legs, legs[1:]):
        try:
            if abs(float(left.get("p2")) - float(right.get("p1"))) > 1e-10:
                return False
        except (TypeError, ValueError):
            return False
        left_t2 = str(left.get("t2") or "")
        right_t1 = str(right.get("t1") or "")
        if not left_t2 or not right_t1 or left_t2 != right_t1:
            return False
    return True


def _validated_realtime_first_event(
    raw: Mapping[str, Any],
    *,
    symbol: str,
    base_level: str,
    current_cutoff: int,
) -> dict[str, Any] | None:
    """Unwrap one *validated* realtime first-class ledger row.

    Only a complete persisted envelope is accepted.  A final historical event
    or a naked event mapping cannot silently enter the realtime priority set.
    """
    if str(raw.get("schema_version") or "") != "realtime_first_class_anchor_v1":
        return None
    record_rules_revision = str(
        dict(raw.get("revisions") or {}).get("bsp_rules_revision") or ""
    )
    if (
        str(raw.get("state") or "").upper() != "ACTIVE"
        or str(raw.get("status") or "").upper() != "ACTIVE"
        or raw.get("is_backfilled") is not False
        or record_rules_revision != BSP_RULES_REVISION
        or not str(raw.get("signal_id") or "")
        or not str(raw.get("signal_time") or "")
        or str(raw.get("signal_time") or "")
        != str(raw.get("decision_cutoff_time") or "")
    ):
        return None
    nested = raw.get("event")
    if not isinstance(nested, Mapping):
        return None
    if (
        str(raw.get("event_id") or "") != str(nested.get("event_id") or "")
        or str(raw.get("event_revision") or "") != str(nested.get("event_revision") or "")
    ):
        return None
    event = dict(nested)
    if str(event.get("bsp_family") or "") != "first":
        return None
    record_scope = dict(raw.get("scope") or {})
    scope = dict(event.get("scope") or {})
    if (
        str(event.get("symbol") or scope.get("symbol") or "").strip().upper()
        != str(symbol).strip().upper()
        or str(record_scope.get("symbol") or "").strip().upper()
        != str(symbol).strip().upper()
        or str(event.get("base_level") or scope.get("base_level") or "").strip().upper()
        != str(base_level).strip().upper()
        or str(record_scope.get("base_level") or "").strip().upper()
        != str(base_level).strip().upper()
        or str(event.get("target_level") or "").strip().upper() != "L1"
    ):
        return None
    if str(event.get("event_revision") or "") != bsp_event_revision(event):
        return None
    if event.get("is_backfilled") is not False:
        return None
    event_rules = str(dict(event.get("revisions") or {}).get("bsp_rules_revision") or "")
    if event_rules != BSP_RULES_REVISION:
        return None
    as_of = dict(event.get("as_of") or {})
    locator = dict(event.get("locator_confirmation") or {})
    readiness = dict(event.get("readiness") or {})
    try:
        event_cutoff = int(as_of.get("root_l0_idx"))
        top_cutoff = int(event.get("as_of_root_l0_idx"))
    except (TypeError, ValueError):
        return None
    if (
        as_of.get("verified") is not True
        or event_cutoff != top_cutoff
        or event_cutoff > int(current_cutoff)
        or str(locator.get("status") or "") != "CONFIRMED"
        or locator.get("is_current_snapshot_tail") is not True
        or str(readiness.get("status") or "") != "NESTING_CONFIRMED"
    ):
        return None
    return event


def detect_second_class_events(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    levels: Mapping[str, Any],
    first_class_events: Sequence[Mapping[str, Any]],
    realtime_first_class_events: Sequence[Mapping[str, Any]] | None = None,
    as_of_root_l0_idx: int,
    input_snapshot_mode: str,
    structure_manifest_revision: str,
    algorithm_revision: str,
    level_revision: str,
    level_revisions: Mapping[str, str] | None = None,
    generation_revision: str = "",
    snapshot_revision: str = "",
    centers_by_level: Mapping[str, Any] | None = None,
    l0_trend_turn_anchor_ledger: Sequence[Mapping[str, Any]] | None = None,
    l0_trend_turn_anchors: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Detect the first return after a persisted same-level or causal anchor.

    Causal L0 turn evidence is read from its independent ledger only.  The
    builder passes the ledger from the previous prefix, so a newly constructed
    candidate cannot feed a second-class event in the same prefix.
    """
    level = str(target_level).strip().upper()
    if not level.startswith("L") or int(level[1:]) < 0:
        return []
    normalized_symbol = str(symbol).strip().upper()
    normalized_base = str(base_level).strip().upper()
    segments = sorted(_rows(levels.get(level)), key=lambda row: min(_roots(row), default=10**18))
    l0_segments = _rows(levels.get("L0"))
    all_l0_roots = [root for row in l0_segments for root in _roots(row)]
    if len(all_l0_roots) != len(set(all_l0_roots)):
        return []
    l0_by_root = {root: row for row in l0_segments for root in _roots(row)}

    segment_fingerprints: dict[int, str] = {}
    for row in segments:
        roots = _roots(row)
        if roots and all(root in l0_by_root for root in roots):
            segment_fingerprints[_idx(row)] = source_fingerprint([l0_by_root[root] for root in roots])
    events: list[dict[str, Any]] = []
    # Historical/final structural events are still accepted as a morphology
    # lane, but they are not proof that a same-level first anchor was observed
    # online.  Causal L0-turn evidence may only be deduplicated against the
    # validated realtime first-class ledger supplied separately by the caller.
    # Keeping this set empty by default is intentional: direct callers cannot
    # smuggle a final-snapshot shape into the realtime priority gate.
    realtime_first_events = [
        event
        for raw in (realtime_first_class_events or ())
        if isinstance(raw, Mapping)
        for event in [
            _validated_realtime_first_event(
                raw,
                symbol=normalized_symbol,
                base_level=normalized_base,
                current_cutoff=int(as_of_root_l0_idx),
            )
        ]
        if event is not None
    ]
    same_level_anchor_fingerprints = {
        str(dict(dict(raw).get("critical_leg") or {}).get("source_fingerprint") or "")
        for raw in realtime_first_events
        if isinstance(raw, Mapping)
    }
    anchor_sources: list[tuple[dict[str, Any], bool]] = [
        (dict(raw), False)
        for raw in first_class_events
        if isinstance(raw, Mapping)
    ]
    seen_causal_anchor_keys: set[tuple[str, str]] = set()
    for raw_record in [
        *(l0_trend_turn_anchor_ledger or ()),
        *(l0_trend_turn_anchors or ()),
    ]:
        if not isinstance(raw_record, Mapping):
            continue
        # Causal anchors are written only after the current prefix has been
        # analysed.  A direct detector call must therefore consume a
        # *strictly prior* ledger prefix; accepting ``== current_cutoff``
        # would allow an anchor produced by this same prefix to seed its own
        # second-class event (future-data/causal leakage).  Keep both legacy
        # ledger parameter names on the same rule so compatibility callers
        # cannot bypass the boundary.
        try:
            anchor_event = dict(raw_record.get("event") or {})
            anchor_as_of = dict(anchor_event.get("as_of") or {})
            record_as_of = dict(raw_record.get("as_of") or {})
            anchor_cutoff = int(
                anchor_as_of.get("root_l0_idx")
                if anchor_as_of.get("root_l0_idx") is not None
                else anchor_event.get("as_of_root_l0_idx")
                if anchor_event.get("as_of_root_l0_idx") is not None
                else record_as_of.get("root_l0_idx")
                if record_as_of.get("root_l0_idx") is not None
                else raw_record.get("as_of_root_l0_idx")
            )
        except (TypeError, ValueError):
            continue
        if anchor_cutoff >= int(as_of_root_l0_idx):
            continue
        valid, _ = validate_realtime_l0_trend_turn_anchor_current_structure(
            raw_record,
            bundle={
                "levels": levels,
                "centers_by_level": centers_by_level or {},
            },
            symbol=normalized_symbol,
            base_level=normalized_base,
            as_of_root_l0_idx=int(as_of_root_l0_idx),
            target_level=level,
        )
        if not valid:
            continue
        anchor = dict(raw_record.get("event") or {})
        causal_key = (
            str(anchor.get("event_id") or ""),
            str(anchor.get("event_revision") or ""),
        )
        if causal_key in seen_causal_anchor_keys:
            continue
        seen_causal_anchor_keys.add(causal_key)
        causal_fp = str(
            dict(anchor.get("causal_leg") or {}).get("source_fingerprint") or ""
        )
        if causal_fp and causal_fp in same_level_anchor_fingerprints:
            continue
        anchor_sources.append((anchor, True))

    for raw_anchor, is_causal_anchor in anchor_sources:
        anchor = dict(raw_anchor)
        scope = dict(anchor.get("scope") or {})
        side = str(anchor.get("side") or "").lower()
        anchor_as_of = dict(anchor.get("as_of") or {})
        same_level_anchor_valid = (
            str(anchor.get("bsp_family") or "") == "first"
            and str(anchor.get("analysis_state") or "") in {
                "STRUCTURAL_CANDIDATE",
                "MORPHOLOGY_CONFIRMED",
                "NESTING_CONFIRMED",
                "TRIGGERED",
            }
            and str(anchor.get("event_revision") or "")
            == bsp_event_revision(anchor)
        )
        causal_anchor_valid = (
            str(anchor.get("anchor_kind") or "") == ANCHOR_KIND
            and str(anchor.get("bsp_family") or "") == "causal_l0_trend_turn"
            and anchor.get("claims_lower_level_first_class") is False
            and str(anchor.get("analysis_state") or "") == "NESTING_CONFIRMED"
        )
        if (
            str(scope.get("symbol") or anchor.get("symbol") or "").strip().upper() != normalized_symbol
            or str(scope.get("base_level") or anchor.get("base_level") or "").strip().upper() != normalized_base
            or str(anchor.get("target_level") or "").upper() != level
            or (is_causal_anchor and not causal_anchor_valid)
            or (not is_causal_anchor and not same_level_anchor_valid)
            or side not in {"buy", "sell"}
            or not str(anchor.get("event_id") or "")
            or not str(anchor.get("event_revision") or "")
            or anchor_as_of.get("verified") is not True
            or str(anchor_as_of.get("snapshot_mode") or "").lower() not in {"prefix_recomputed", "current_live_snapshot"}
        ):
            continue
        critical = dict(anchor.get("critical_leg") or {})
        anchor_fp = str(critical.get("source_fingerprint") or "")
        matches = [
            (pos, row)
            for pos, row in enumerate(segments)
            if segment_fingerprints.get(_idx(row)) == anchor_fp
        ]
        if len(matches) != 1:
            continue
        anchor_pos, anchor_leg = matches[0]
        anchor_roots = _roots(anchor_leg)
        if anchor_pos + 2 >= len(segments):
            continue
        departure, return_leg = segments[anchor_pos + 1], segments[anchor_pos + 2]
        expected_anchor_direction = "down" if side == "buy" else "up"
        expected_departure_direction = "up" if side == "buy" else "down"
        if (
            not _confirmed(anchor_leg) or not _confirmed(departure) or not _confirmed(return_leg)
            or _direction(anchor_leg) != expected_anchor_direction
            or _direction(departure) != expected_departure_direction
            or _direction(return_leg) != expected_anchor_direction
            or not _legs_are_continuous([anchor_leg, departure, return_leg])
        ):
            continue
        departure_roots, return_roots = _roots(departure), _roots(return_leg)
        if not _valid_three_leg_roots([anchor_roots, departure_roots, return_roots], int(as_of_root_l0_idx)):
            continue
        first_extreme = _second_class_first_extreme(anchor, anchor_leg, side)
        try:
            return_extreme = _low(return_leg) if side == "buy" else _high(return_leg)
        except (TypeError, ValueError):
            continue
        extreme_gate = _second_class_extreme_gate(
            side=side,
            first_extreme=first_extreme,
            return_extreme=return_extreme,
        )
        # A second point ceases to exist when its first-point anchor is
        # strictly broken.  Equality remains a valid hold.  Do not emit a
        # lower-quality 2B/2S that downstream code could later trigger.
        if extreme_gate["passed"] is not True:
            continue
        first_extreme = float(extreme_gate["first_extreme"])
        return_extreme = float(extreme_gate["return_extreme"])
        if return_extreme > first_extreme:
            relative_to_first_extreme = "above"
        elif return_extreme < first_extreme:
            relative_to_first_extreme = "below"
        else:
            relative_to_first_extreme = "equal"
        holds_first_extreme = return_extreme >= first_extreme if side == "buy" else return_extreme <= first_extreme
        departure_fp = segment_fingerprints.get(_idx(departure), "")
        return_fp = segment_fingerprints.get(_idx(return_leg), "")
        if not departure_fp or not return_fp:
            continue
        bsp_type = "second_buy" if side == "buy" else "second_sell"
        event_id = stable_second_class_event_id(
            symbol=normalized_symbol, base_level=normalized_base, target_level=level,
            bsp_type=bsp_type, first_event_id=str(anchor["event_id"]),
            departure_source_fingerprint=departure_fp, return_source_fingerprint=return_fp,
        )
        snapshot_roots = sorted(l0_by_root)
        verified_snapshot = bool(
            snapshot_roots
            and max(snapshot_roots) <= int(as_of_root_l0_idx)
        )
        analysis_state = "STRUCTURAL_CANDIDATE" if verified_snapshot else "BLOCKED_UNVERIFIED_SNAPSHOT"
        revisions = {str(k).upper(): str(v) for k, v in dict(level_revisions or {}).items()}
        revisions.setdefault(level, str(level_revision))
        event = {
            "schema_version": "chan_bsp_event_v1", "event_id": event_id, "event_revision": "",
            "scope": {"symbol": normalized_symbol, "base_level": normalized_base},
            "symbol": normalized_symbol, "base_level": normalized_base, "target_level": level, "locator_level": "L0",
            "bsp_family": "second", "bsp_type": bsp_type, "bsp_code": "2B" if side == "buy" else "2S", "side": side,
            "state": analysis_state, "analysis_state": analysis_state,
            "event_time": str(return_leg.get("t2") or ""), "event_price": round(return_extreme, 8),
            "anchor_first_event": {
                "event_id": str(anchor["event_id"]), "event_revision": str(anchor["event_revision"]),
                "bsp_code": str(anchor.get("bsp_code") or ""), "analysis_state": str(anchor.get("analysis_state") or ""),
                "first_extreme": round(first_extreme, 8), "critical_source_fingerprint": anchor_fp,
                "anchor_kind": ANCHOR_KIND if is_causal_anchor else "realtime_first_class",
                "anchor_schema": str(anchor.get("anchor_schema") or ""),
                "claims_lower_level_first_class": False if is_causal_anchor else None,
                "evidence_semantics": str(anchor.get("evidence_semantics") or "")
                if is_causal_anchor
                else "",
            },
            # Make the causal path explicit in the public event rather than
            # relying on consumers to infer it from ``small_to_large``.
            # ``causal_l0_trend_turn_evidence`` is engineering evidence only;
            # it never claims that a lower-level first-class BSP existed.
            "second_class_path": (
                "small_level_to_large_level_engineering_anchor"
                if is_causal_anchor
                else "same_level_realtime_first_anchor"
            ),
            "anchor_reference": {
                "event_id": str(anchor["event_id"]),
                "event_revision": str(anchor["event_revision"]),
                "kind": ANCHOR_KIND if is_causal_anchor else "realtime_first_class",
                "schema": str(anchor.get("anchor_schema") or "")
                if is_causal_anchor
                else "realtime_first_class_anchor_v1",
                "claims_lower_level_first_class": False
                if is_causal_anchor
                else None,
                "evidence_semantics": str(anchor.get("evidence_semantics") or "")
                if is_causal_anchor
                else "",
            },
            "departure_leg": {"segment_idx": _idx(departure), "root_l0_segment_indices": departure_roots, "source_fingerprint": departure_fp},
            "critical_leg": {"segment_idx": _idx(return_leg), "direction": expected_anchor_direction, "root_l0_segment_indices": return_roots, "source_fingerprint": return_fp},
            "return_leg": {"segment_idx": _idx(return_leg), "root_l0_segment_indices": return_roots, "source_fingerprint": return_fp},
            "structural_candidate": {
                "first_return_ordinal": 1,
                "first_extreme": round(first_extreme, 8),
                "return_extreme": round(return_extreme, 8),
                "relative_to_first_extreme": relative_to_first_extreme,
                "extreme_not_broken": holds_first_extreme,
            },
            "structure_evidence": {
                "status": "MORPHOLOGY_CONFIRMED",
                "rule": "first_departure_then_first_same_level_return_after_first_class_anchor",
                "first_return_ordinal": 1,
                "anchor_first_event_id": str(anchor["event_id"]),
                "departure_segment_idx": _idx(departure),
                "first_return_segment_idx": _idx(return_leg),
                "anchor_kind": ANCHOR_KIND if is_causal_anchor else "realtime_first_class",
                "small_to_large": bool(is_causal_anchor),
            },
            "quality": {
                "holds_first_extreme": holds_first_extreme,
                "classification_effect": "hard_structural_validity_gate",
            },
            "semantic_mapping": engineering_semantic_mapping(
                [("departure_leg", departure), ("first_return_leg", return_leg)],
                target_level=level,
                levels=levels,
                centers_by_level=centers_by_level or {},
                as_of_root_l0_idx=as_of_root_l0_idx,
            ),
            "interval_nesting": {
                "status": "NOT_EVALUATED",
                "reason": "structural_morphology_detection_does_not_require_interval_nesting",
                "ready_for_confirmation": False,
                "snapshot_as_of_verified": verified_snapshot,
            },
            "confirmation_path": [],
            "readiness": {
                "status": (
                    "MORPHOLOGY_CONFIRMED"
                    if verified_snapshot
                    else "BLOCKED_UNVERIFIED_SNAPSHOT"
                ),
                "blocker": (
                    ""
                    if verified_snapshot
                    else "snapshot_contains_roots_after_as_of_cutoff"
                ),
            },
            "actionability": {"status": "ANALYSIS_ONLY", "reason": "lowest_level_trigger_not_confirmed"},
            "trigger": {"status": "PENDING", "level": "L0", "evidence": {}}, "delivery": {"status": "PENDING"},
            "invalidation": {"rule": "confirmed_return_leg_extreme_broken", "price": round(return_extreme, 8), "operator": "<" if side == "buy" else ">", "tolerance": 0.0},
            "revisions": {"bsp_rules_revision": BSP_RULES_REVISION, "anchor_event_revision": str(anchor["event_revision"]), "structure_manifest_revision": str(structure_manifest_revision), "algorithm_revision": str(algorithm_revision), "level_revisions": revisions, "generation_revision": str(generation_revision), "snapshot_revision": str(snapshot_revision)},
            "as_of": {"root_l0_idx": int(as_of_root_l0_idx), "snapshot_mode": str(input_snapshot_mode), "snapshot_revision": str(snapshot_revision), "verified": verified_snapshot},
            "as_of_root_l0_idx": int(as_of_root_l0_idx), "input_snapshot_mode": str(input_snapshot_mode),
        }
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)
    # A restart or a caller passing both compatibility ledger aliases must not
    # duplicate one causal second event.  Keep the first deterministic result
    # for an event identity; distinct anchors remain distinct hypotheses.
    by_event_id: dict[str, dict[str, Any]] = {}
    for event in events:
        event_id = str(event.get("event_id") or "")
        if event_id and event_id not in by_event_id:
            by_event_id[event_id] = event
    return list(by_event_id.values())


__all__ = ["detect_second_class_events"]
