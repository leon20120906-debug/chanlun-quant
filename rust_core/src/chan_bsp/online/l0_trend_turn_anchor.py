"""Causal L0 trend-turn evidence used by the original-style second point.

This is deliberately a separate ledger from the realtime first-class ledger.
The evidence is an engineering L0/L1 turn proxy; it is never a first-class
event and it cannot seed a second-class event in the same prefix that created
it.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any, Mapping, Sequence

from ..events import (
    BSP_RULES_REVISION,
    bsp_event_revision,
    source_fingerprint,
)
from ..movement_qualification import qualify_official_leg
from ..promoter import promote_with_locator_confirmation
from .identity import stable_l0_trend_turn_anchor_id


SCHEMA_VERSION = "realtime_l0_trend_turn_anchor_v1"
ANCHOR_KIND = "causal_l0_trend_turn_evidence"
ANCHOR_SCHEMA = "chan_bsp_realtime_l0_trend_turn_anchor_v1"
EVIDENCE_SEMANTICS = (
    "engineering_l0_trend_divergence_inside_confirmed_l1_leg"
)


def _rows(payload: Any, key: str = "segments") -> list[dict[str, Any]]:
    if isinstance(payload, Mapping):
        payload = payload.get(key) or []
    if not isinstance(payload, Sequence) or isinstance(
        payload, (str, bytes, bytearray)
    ):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _idx(row: Mapping[str, Any]) -> int:
    try:
        return int(row.get("idx"))
    except (TypeError, ValueError):
        return -1


def _roots(row: Mapping[str, Any]) -> list[int]:
    value = row.get("source_root_l0_segment_indices") or []
    if not isinstance(value, Sequence) or isinstance(
        value, (str, bytes, bytearray)
    ):
        return []
    try:
        return [int(item) for item in value]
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


def _contiguous(values: Sequence[int]) -> bool:
    rows = [int(value) for value in values]
    return bool(rows) and rows == list(range(rows[0], rows[-1] + 1))


def _leg_fingerprint(
    leg: Mapping[str, Any], l0_by_root: Mapping[int, Mapping[str, Any]]
) -> str:
    roots = _roots(leg)
    if not roots or any(root not in l0_by_root for root in roots):
        return ""
    return source_fingerprint([l0_by_root[root] for root in roots])


def _stable_leg_slot(
    leg: Mapping[str, Any],
    l0_by_root: Mapping[int, Mapping[str, Any]],
    *,
    side: str,
) -> str:
    """Build a content slot independent of rolling local segment indices."""
    roots = _roots(leg)
    atoms = [l0_by_root[root] for root in roots if root in l0_by_root]
    payload = {
        "side": str(side).lower(),
        "leg_t1": str(leg.get("t1") or ""),
        "leg_t2": str(leg.get("t2") or ""),
        "first_root_t1": str(atoms[0].get("t1") or "") if atoms else "",
        "last_root_t2": str(atoms[-1].get("t2") or "") if atoms else "",
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "slot:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]


def _candidate_event(
    *,
    leg: Mapping[str, Any],
    qualification: Mapping[str, Any],
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    input_snapshot_mode: str,
    structure_manifest_revision: str,
    algorithm_revision: str,
    level_revision: str,
    center_revision: str,
    level_revisions: Mapping[str, str] | None,
    generation_revision: str,
    snapshot_revision: str,
    locator_revision: str,
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]],
) -> dict[str, Any] | None:
    roots = _roots(leg)
    l0_by_root = {
        root: row
        for row in _rows(levels.get("L0"))
        for root in _roots(row)
    }
    causal_fp = _leg_fingerprint(leg, l0_by_root)
    direction = _direction(leg)
    if not causal_fp or direction not in {"up", "down"}:
        return None
    side = "buy" if direction == "down" else "sell"
    stable_slot = _stable_leg_slot(leg, l0_by_root, side=side)
    locator_seed_fp = causal_fp
    anchor_id = stable_l0_trend_turn_anchor_id(
        symbol=symbol,
        base_level=base_level,
        target_level="L1",
        side=side,
        causal_leg_source_fingerprint=causal_fp,
        locator_source_fingerprint=locator_seed_fp,
    )
    revisions = {
        str(key).upper(): str(value)
        for key, value in dict(level_revisions or {}).items()
    }
    revisions.setdefault("L1", str(level_revision))
    event: dict[str, Any] = {
        "schema_version": ANCHOR_SCHEMA,
        "event_id": anchor_id,
        "event_revision": "",
        "scope": {
            "symbol": str(symbol).strip().upper(),
            "base_level": str(base_level).strip().upper(),
        },
        "symbol": str(symbol).strip().upper(),
        "base_level": str(base_level).strip().upper(),
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": "causal_l0_trend_turn",
        "anchor_kind": ANCHOR_KIND,
        "anchor_schema": ANCHOR_SCHEMA,
        "claims_lower_level_first_class": False,
        "evidence_semantics": EVIDENCE_SEMANTICS,
        "side": side,
        "analysis_state": "STRUCTURAL_CANDIDATE",
        "state": "STRUCTURAL_CANDIDATE",
        # ``state`` remains the structural analysis state.  This independent
        # flag is the online ledger lifecycle state and must be ACTIVE in a
        # persisted causal anchor envelope.
        "online_state": "ACTIVE",
        "formal_bsp": False,
        "is_backfilled": False,
        "structure_time": str(leg.get("t2") or ""),
        "event_time": str(leg.get("t2") or ""),
        "event_price": float(
            (leg.get("low") if side == "buy" else leg.get("high")) or 0.0
        ),
        "causal_leg": {
            "segment_idx": _idx(leg),
            "direction": direction,
            "root_l0_segment_indices": roots,
            "source_fingerprint": causal_fp,
            "stable_slot": stable_slot,
        },
        "critical_leg": {
            "segment_idx": _idx(leg),
            "direction": direction,
            "root_l0_segment_indices": roots,
            "source_fingerprint": causal_fp,
            "stable_slot": stable_slot,
        },
        "locator_leg": {
            "source_fingerprint": causal_fp,
            "root_l0_segment_indices": roots,
        },
        "qualification": deepcopy(dict(qualification)),
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
            "evidence_semantics": EVIDENCE_SEMANTICS,
        },
        "evidence": {
            "anchor_rule": "confirmed_l1_leg_with_internal_l0_trend_turn",
            "anchor_kind": ANCHOR_KIND,
            "claims_lower_level_first_class": False,
            "evidence_semantics": EVIDENCE_SEMANTICS,
        },
        "revisions": {
            "bsp_rules_revision": BSP_RULES_REVISION,
            "structure_manifest_revision": str(structure_manifest_revision),
            "algorithm_revision": str(algorithm_revision),
            "center_revision": str(center_revision),
            "level_revisions": revisions,
            "generation_revision": str(generation_revision),
            "snapshot_revision": str(snapshot_revision),
            "macd_revision": str(
                next(
                    iter(
                        (macd_metrics_by_level.get("L0") or {}).values()
                    ),
                    {},
                ).get("macd_revision")
                or ""
            ),
        },
        "as_of": {
            "root_l0_idx": int(as_of_root_l0_idx),
            "snapshot_mode": str(input_snapshot_mode),
            "snapshot_revision": str(snapshot_revision),
            "verified": True,
        },
        "as_of_root_l0_idx": int(as_of_root_l0_idx),
        "input_snapshot_mode": str(input_snapshot_mode),
    }
    event = promote_with_locator_confirmation(
        event=event,
        levels=levels,
        macd_metrics_by_level=macd_metrics_by_level,
        as_of_root_l0_idx=int(as_of_root_l0_idx),
        input_snapshot_mode=str(input_snapshot_mode),
        locator_revision=str(locator_revision),
    )
    locator = dict(event.get("locator_confirmation") or {})
    if (
        str(event.get("analysis_state") or "") != "NESTING_CONFIRMED"
        or str(locator.get("status") or "") != "CONFIRMED"
        or locator.get("is_current_snapshot_tail") is not True
        or int(locator.get("evidence_complete_at_root_l0_idx") or -1)
        != int(as_of_root_l0_idx)
    ):
        return None
    # The promoter is shared with the formal BSP lane.  Reassert the causal
    # anchor contract after promotion so it cannot be mistaken for 1B/1S.
    event.update(
        {
            "schema_version": ANCHOR_SCHEMA,
            "event_id": anchor_id,
            "anchor_kind": ANCHOR_KIND,
            "anchor_schema": ANCHOR_SCHEMA,
            "claims_lower_level_first_class": False,
            "evidence_semantics": EVIDENCE_SEMANTICS,
            "bsp_family": "causal_l0_trend_turn",
            "formal_bsp": False,
            "is_backfilled": False,
            # Keep structural ``analysis_state`` separate from the persisted
            # ledger lifecycle.  The envelope and the event are both
            # explicitly active while the locator is current.
            "state": "ACTIVE",
            "online_state": "ACTIVE",
            "semantic_mapping": {
                "status": "engineering_only",
                "claims_original_text_equivalence": False,
                "evidence_semantics": EVIDENCE_SEMANTICS,
            },
        }
    )
    event["event_revision"] = bsp_event_revision(event)
    return event


def build_realtime_l0_trend_turn_anchor_candidates(
    *,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    input_snapshot_mode: str = "prefix_recomputed",
    structure_manifest_revision: str = "",
    algorithm_revision: str = "",
    level_revision: str = "",
    center_revision: str = "",
    level_revisions: Mapping[str, str] | None = None,
    generation_revision: str = "",
    snapshot_revision: str = "",
    locator_revision: str = "",
    macd_metrics_by_level: Mapping[str, Mapping[int, Mapping[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Build only the current-cutoff causal anchors; never read future rows."""
    l1_rows = sorted(_rows(levels.get("L1")), key=_idx)
    l0_rows = _rows(levels.get("L0"))
    l0_by_root = {root: row for row in l0_rows for root in _roots(row)}
    metrics = macd_metrics_by_level or {}
    candidates: list[dict[str, Any]] = []
    for leg in l1_rows:
        roots = _roots(leg)
        if (
            not _confirmed(leg)
            or not roots
            or not _contiguous(roots)
            or max(roots) != int(as_of_root_l0_idx)
            or any(root not in l0_by_root for root in roots)
            or str(leg.get("source_level") or "").strip().upper() != "L0"
        ):
            continue
        qualification = qualify_official_leg(
            leg,
            target_level="L1",
            levels=levels,
            centers_by_level=centers_by_level,
            as_of_root_l0_idx=int(as_of_root_l0_idx),
        )
        if (
            qualification.get("status") != "QUALIFIED_PROXY"
            or qualification.get("proxy_type") != "trend"
        ):
            continue
        event = _candidate_event(
            leg=leg,
            qualification=qualification,
            levels=levels,
            centers_by_level=centers_by_level,
            symbol=symbol,
            base_level=base_level,
            as_of_root_l0_idx=as_of_root_l0_idx,
            input_snapshot_mode=input_snapshot_mode,
            structure_manifest_revision=structure_manifest_revision,
            algorithm_revision=algorithm_revision,
            level_revision=level_revision,
            center_revision=center_revision,
            level_revisions=level_revisions,
            generation_revision=generation_revision,
            snapshot_revision=snapshot_revision,
            locator_revision=locator_revision,
            macd_metrics_by_level=metrics,
        )
        if event is not None:
            candidates.append(event)
    # A single current L1 tail can only supply one causal turn per side.
    by_id: dict[str, dict[str, Any]] = {
        str(event.get("event_id")): event for event in candidates
    }
    return list(by_id.values())


def validate_realtime_l0_trend_turn_anchor(
    record: Mapping[str, Any],
    *,
    current_cutoff: int | None = None,
    require_current_locator: bool = True,
) -> tuple[bool, str]:
    """Validate a persisted envelope before it can seed a later 2B/2S."""
    if str(record.get("schema_version") or "") != SCHEMA_VERSION:
        return False, "schema_mismatch"
    if str(record.get("anchor_kind") or "") != ANCHOR_KIND:
        return False, "record_anchor_kind_mismatch"
    if str(record.get("anchor_schema") or "") != ANCHOR_SCHEMA:
        return False, "record_anchor_schema_mismatch"
    if record.get("is_backfilled") is not False:
        return False, "backfilled_anchor_forbidden"
    if (
        str(record.get("state") or "").upper() != "ACTIVE"
        or str(record.get("status") or "").upper() != "ACTIVE"
    ):
        return False, "inactive_anchor"
    event = record.get("event")
    if not isinstance(event, Mapping):
        return False, "event_missing"
    if str(event.get("schema_version") or "") != ANCHOR_SCHEMA:
        return False, "event_schema_mismatch"
    if str(event.get("anchor_kind") or "") != ANCHOR_KIND:
        return False, "anchor_kind_mismatch"
    if str(event.get("anchor_schema") or "") != ANCHOR_SCHEMA:
        return False, "anchor_schema_mismatch"
    if event.get("claims_lower_level_first_class") is not False:
        return False, "lower_level_first_class_claim_forbidden"
    if event.get("is_backfilled") is not False:
        return False, "event_backfilled_anchor_forbidden"
    if str(
        event.get("online_state")
        or event.get("status")
        or (event.get("state") if str(event.get("state") or "").upper() == "ACTIVE" else "")
        or ""
    ).upper() != "ACTIVE":
        return False, "event_inactive"
    if str(event.get("evidence_semantics") or "") != EVIDENCE_SEMANTICS:
        return False, "evidence_semantics_mismatch"
    qualification = dict(event.get("qualification") or {})
    if (
        str(qualification.get("status") or "") != "QUALIFIED_PROXY"
        or str(qualification.get("proxy_type") or "") != "trend"
    ):
        return False, "trend_proxy_qualification_missing"
    event_revisions = dict(event.get("revisions") or {})
    if str(event_revisions.get("bsp_rules_revision") or "") != BSP_RULES_REVISION:
        return False, "rules_revision_mismatch"
    record_revisions = dict(record.get("revisions") or {})
    if (
        record_revisions
        and str(record_revisions.get("bsp_rules_revision") or "")
        != BSP_RULES_REVISION
    ):
        return False, "record_rules_revision_mismatch"
    event_id = str(record.get("event_id") or "")
    if not event_id or event_id != str(event.get("event_id") or ""):
        return False, "event_identity_mismatch"
    revision = str(record.get("event_revision") or "")
    if not revision or revision != str(event.get("event_revision") or ""):
        return False, "event_revision_mismatch"
    if revision != bsp_event_revision(event):
        return False, "event_revision_invalid"
    locator = dict(event.get("locator_confirmation") or {})
    if (
        str(event.get("analysis_state") or "") != "NESTING_CONFIRMED"
        or str(locator.get("status") or "") != "CONFIRMED"
        or (
            require_current_locator
            and locator.get("is_current_snapshot_tail") is not True
        )
    ):
        return False, "locator_not_current_confirmed"
    as_of = dict(event.get("as_of") or {})
    try:
        event_cutoff = int(as_of.get("root_l0_idx"))
        evidence_root = int(locator.get("evidence_complete_at_root_l0_idx"))
    except (TypeError, ValueError):
        return False, "cutoff_missing"
    try:
        event_top_cutoff = int(event.get("as_of_root_l0_idx"))
    except (TypeError, ValueError):
        return False, "top_level_cutoff_missing"
    if (
        as_of.get("verified") is not True
        or evidence_root != event_cutoff
        or event_top_cutoff != event_cutoff
    ):
        return False, "cutoff_not_verified"
    if current_cutoff is not None and event_cutoff > int(current_cutoff):
        return False, "future_anchor_evidence"
    causal = dict(event.get("causal_leg") or {})
    roots = causal.get("root_l0_segment_indices") or []
    if not roots:
        return False, "causal_roots_missing"
    try:
        causal_roots = [int(root) for root in roots]
    except (TypeError, ValueError):
        return False, "causal_roots_invalid"
    if causal_roots != list(range(min(causal_roots), max(causal_roots) + 1)):
        return False, "causal_roots_noncontiguous"
    if max(causal_roots) != event_cutoff:
        return False, "causal_roots_cutoff_mismatch"
    critical = dict(event.get("critical_leg") or {})
    critical_roots = critical.get("root_l0_segment_indices") or []
    try:
        critical_roots = [int(root) for root in critical_roots]
    except (TypeError, ValueError):
        return False, "critical_roots_invalid"
    if critical_roots != causal_roots:
        return False, "critical_causal_roots_mismatch"
    causal_slot = str(causal.get("stable_slot") or "")
    critical_slot = str(critical.get("stable_slot") or "")
    if not causal_slot or critical_slot != causal_slot:
        return False, "critical_causal_slot_mismatch"
    locator_leg = dict(event.get("locator_leg") or {})
    locator_roots = locator_leg.get("root_l0_segment_indices") or []
    try:
        locator_roots = [int(root) for root in locator_roots]
    except (TypeError, ValueError):
        return False, "locator_roots_invalid"
    if locator_roots != causal_roots:
        return False, "locator_causal_roots_mismatch"
    causal_fp = str(causal.get("source_fingerprint") or "")
    critical_fp = str(critical.get("source_fingerprint") or "")
    if not causal_fp or critical_fp != causal_fp:
        return False, "critical_causal_fingerprint_mismatch"
    locator_fp = str(locator_leg.get("source_fingerprint") or "")
    if not locator_fp or locator_fp != causal_fp:
        return False, "locator_causal_fingerprint_mismatch"
    record_fp = str(record.get("causal_leg_source_fingerprint") or "")
    if record_fp and record_fp != causal_fp:
        return False, "record_causal_fingerprint_mismatch"
    expected_id = stable_l0_trend_turn_anchor_id(
        symbol=str(event.get("symbol") or ""),
        base_level=str(event.get("base_level") or ""),
        target_level=str(event.get("target_level") or "L1"),
        side=str(event.get("side") or ""),
        causal_leg_source_fingerprint=causal_fp,
        locator_source_fingerprint=str(
            dict(event.get("locator_leg") or {}).get("source_fingerprint")
            or causal_fp
        ),
    )
    if expected_id != event_id:
        return False, "stable_anchor_id_mismatch"
    return True, ""


def validate_realtime_l0_trend_turn_anchor_current_structure(
    record: Mapping[str, Any],
    *,
    bundle: Mapping[str, Any],
    symbol: str,
    base_level: str,
    as_of_root_l0_idx: int,
    target_level: str = "L1",
) -> tuple[bool, str]:
    """Rebind one prior-prefix anchor to the current official structure.

    The persisted locator describes the prefix in which the evidence was
    confirmed.  It is not a promise that the same leg is still the current
    tail.  This helper therefore validates the immutable envelope first, then
    locates the causal source fingerprint in the current official L1 rows and
    re-runs the movement-proxy qualification against those rows.  Unrelated
    revision changes and a locator that is historical in the *new* snapshot
    are intentionally ignored.
    """
    valid, reason = validate_realtime_l0_trend_turn_anchor(
        record,
        current_cutoff=int(as_of_root_l0_idx),
        require_current_locator=False,
    )
    if not valid:
        return False, reason
    event = record.get("event")
    if not isinstance(event, Mapping):
        return False, "event_missing"
    expected_symbol = str(symbol).strip().upper()
    expected_base = str(base_level).strip().upper()
    expected_level = str(target_level).strip().upper()
    scope = dict(event.get("scope") or {})
    if (
        str(event.get("symbol") or scope.get("symbol") or "").strip().upper()
        != expected_symbol
        or str(event.get("base_level") or scope.get("base_level") or "")
        .strip()
        .upper()
        != expected_base
        or str(event.get("target_level") or "").strip().upper()
        != expected_level
    ):
        return False, "scope_mismatch"

    levels = bundle.get("levels") or {}
    centers_by_level = bundle.get("centers_by_level") or {}
    if not isinstance(levels, Mapping) or not isinstance(centers_by_level, Mapping):
        return False, "official_structure_missing"
    l0_rows = _rows(levels.get("L0"))
    l1_rows = _rows(levels.get(expected_level))
    if not l0_rows or not l1_rows:
        return False, "official_source_level_missing"
    root_owners: dict[int, int] = {}
    l0_by_root: dict[int, dict[str, Any]] = {}
    for row in l0_rows:
        for root in _roots(row):
            root_owners[root] = root_owners.get(root, 0) + 1
            l0_by_root[root] = row
    if any(count != 1 for count in root_owners.values()):
        return False, "official_root_identity_not_unique"
    causal = dict(event.get("causal_leg") or {})
    source_fp = str(causal.get("source_fingerprint") or "")
    direction = _direction(causal)
    if direction not in {"up", "down"}:
        direction = _direction(dict(event.get("critical_leg") or {}))
    side = str(event.get("side") or "").strip().lower()
    if side not in {"buy", "sell"}:
        return False, "causal_side_missing"
    expected_direction = "down" if side == "buy" else "up"
    if not source_fp or direction != expected_direction:
        return False, "causal_direction_or_fingerprint_missing"
    matches: list[dict[str, Any]] = []
    for leg in l1_rows:
        roots = _roots(leg)
        if (
            not _confirmed(leg)
            or not roots
            or not _contiguous(roots)
            or max(roots) > int(as_of_root_l0_idx)
            or str(leg.get("source_level") or "").strip().upper() != "L0"
            or any(root not in l0_by_root for root in roots)
        ):
            continue
        if _leg_fingerprint(leg, l0_by_root) == source_fp:
            matches.append(leg)
    if len(matches) != 1:
        return False, "causal_source_fingerprint_not_unique_in_current_structure"
    leg = matches[0]
    if _direction(leg) != expected_direction:
        return False, "causal_leg_direction_changed"
    qualification = qualify_official_leg(
        leg,
        target_level=expected_level,
        levels=levels,
        centers_by_level=centers_by_level,
        as_of_root_l0_idx=int(as_of_root_l0_idx),
    )
    if (
        str(qualification.get("status") or "") != "QUALIFIED_PROXY"
        or str(qualification.get("proxy_type") or "") != "trend"
    ):
        return False, "causal_leg_trend_qualification_lost"
    return True, ""


def append_realtime_l0_trend_turn_anchor(
    ledger: Sequence[Mapping[str, Any]],
    *,
    event: Mapping[str, Any],
    clock: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Append one newly observed causal anchor, idempotently and fail closed."""
    candidate = dict(event)
    if candidate.get("is_backfilled") is not False:
        return [deepcopy(dict(row)) for row in ledger]
    try:
        generation_seq = int(clock.get("generation_seq") or 0)
    except (TypeError, ValueError):
        generation_seq = 0
    if not str(clock.get("as_of_bar_close_time") or "") or generation_seq <= 0:
        return [deepcopy(dict(row)) for row in ledger]
    candidate_as_of = dict(candidate.get("as_of") or {})
    cutoff_raw = clock.get("as_of_root_l0_idx")
    if cutoff_raw in (None, ""):
        cutoff_raw = candidate.get(
            "as_of_root_l0_idx", candidate_as_of.get("root_l0_idx", -1)
        )
    try:
        cutoff = int(cutoff_raw)
    except (TypeError, ValueError):
        return [deepcopy(dict(row)) for row in ledger]
    record_probe = {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(candidate.get("event_id") or ""),
        "event_revision": str(candidate.get("event_revision") or ""),
        "anchor_kind": ANCHOR_KIND,
        "anchor_schema": ANCHOR_SCHEMA,
        "is_backfilled": False,
        "state": "ACTIVE",
        "status": "ACTIVE",
        "causal_leg_source_fingerprint": str(
            dict(candidate.get("causal_leg") or {}).get("source_fingerprint")
            or ""
        ),
        "event": candidate,
    }
    valid, _ = validate_realtime_l0_trend_turn_anchor(
        record_probe,
        current_cutoff=cutoff,
    )
    if not valid:
        return [deepcopy(dict(row)) for row in ledger]
    rows = [deepcopy(dict(row)) for row in ledger if isinstance(row, Mapping)]
    event_id = str(candidate.get("event_id") or "")
    candidate_causal = dict(candidate.get("causal_leg") or {})
    candidate_fp = str(candidate_causal.get("source_fingerprint") or "")
    candidate_side = str(candidate.get("side") or "").lower()
    candidate_roots = tuple(
        int(root)
        for root in (candidate_causal.get("root_l0_segment_indices") or [])
    )
    candidate_slot = str(
        candidate_causal.get("stable_slot")
        or candidate.get("causal_leg_stable_slot")
        or ""
    )
    for row in rows:
        if str(row.get("state") or row.get("status") or "ACTIVE").upper() == "ACTIVE":
            prior_event = row.get("event")
            if isinstance(prior_event, Mapping):
                prior_causal = dict(prior_event.get("causal_leg") or {})
                prior_fp = str(prior_causal.get("source_fingerprint") or "")
                try:
                    prior_roots = tuple(
                        int(root)
                        for root in (
                            prior_causal.get("root_l0_segment_indices") or []
                        )
                    )
                except (TypeError, ValueError):
                    prior_roots = ()
                prior_slot = str(
                    prior_causal.get("stable_slot")
                    or row.get("causal_leg_stable_slot")
                    or ""
                )
                same_stable_slot = bool(
                    candidate_slot and prior_slot and candidate_slot == prior_slot
                )
                same_root_provenance = bool(
                    candidate_roots and prior_roots and candidate_roots == prior_roots
                )
                if (
                    str(prior_event.get("side") or "").lower() == candidate_side
                    and prior_fp != candidate_fp
                    and (same_stable_slot or same_root_provenance)
                ):
                    row["state"] = "SUPERSEDED"
                    row["status"] = "SUPERSEDED"
                    row["supersede_reason"] = "causal_leg_fingerprint_revised"
        if str(row.get("event_id") or "") != event_id:
            continue
        if str(row.get("event_revision") or "") == str(candidate.get("event_revision") or ""):
            return rows
        # A rolling window may renumber the same content.  The stable slot,
        # roots and source fingerprint are the identity; a revision caused
        # solely by local ``segment_idx`` churn is therefore idempotent rather
        # than a real supersession.
        prior_event = row.get("event")
        if isinstance(prior_event, Mapping):
            prior_causal = dict(prior_event.get("causal_leg") or {})
            prior_fp = str(prior_causal.get("source_fingerprint") or "")
            try:
                prior_roots = tuple(
                    int(root)
                    for root in (prior_causal.get("root_l0_segment_indices") or [])
                )
            except (TypeError, ValueError):
                prior_roots = ()
            prior_slot = str(prior_causal.get("stable_slot") or "")
            if (
                prior_fp == candidate_fp
                and candidate_fp
                and (
                    (candidate_slot and prior_slot == candidate_slot)
                    or (candidate_roots and prior_roots == candidate_roots)
                )
            ):
                return rows
        row["state"] = "SUPERSEDED"
        row["status"] = "SUPERSEDED"
        row["superseded_by_revision"] = str(candidate.get("event_revision") or "")
        return rows
    locator = dict(candidate.get("locator_confirmation") or {})
    close_time = str(clock.get("as_of_bar_close_time") or "")
    rows.append(
        {
            "schema_version": SCHEMA_VERSION,
            "event_id": event_id,
            "event_revision": str(candidate.get("event_revision") or ""),
            "anchor_kind": ANCHOR_KIND,
            "anchor_schema": ANCHOR_SCHEMA,
            "side": str(candidate.get("side") or ""),
            "target_level": str(candidate.get("target_level") or "L1"),
            "anchor_time": str(candidate.get("structure_time") or candidate.get("event_time") or ""),
            "first_seen_time": close_time,
            "evidence_complete_time": str(locator.get("confirmed_at") or candidate.get("detected_at") or ""),
            "signal_time": "",
            "decision_cutoff_time": close_time,
            "first_seen_generation": generation_seq,
            "is_backfilled": False,
            "state": "ACTIVE",
            "status": "ACTIVE",
            "causal_leg_source_fingerprint": str(dict(candidate.get("causal_leg") or {}).get("source_fingerprint") or ""),
            "causal_leg_stable_slot": candidate_slot,
            "revisions": deepcopy(dict(candidate.get("revisions") or {})),
            "structure_revision": str(
                dict(candidate.get("revisions") or {}).get(
                    "structure_manifest_revision"
                )
                or ""
            ),
            "macd_revision": str(
                dict(candidate.get("revisions") or {}).get("macd_revision")
                or ""
            ),
            "center_revision": str(
                dict(candidate.get("revisions") or {}).get("center_revision")
                or ""
            ),
            "event": deepcopy(candidate),
        }
    )
    return rows


__all__ = [
    "ANCHOR_KIND",
    "ANCHOR_SCHEMA",
    "EVIDENCE_SEMANTICS",
    "SCHEMA_VERSION",
    "append_realtime_l0_trend_turn_anchor",
    "build_realtime_l0_trend_turn_anchor_candidates",
    "validate_realtime_l0_trend_turn_anchor",
    "validate_realtime_l0_trend_turn_anchor_current_structure",
]
