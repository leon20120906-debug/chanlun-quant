"""Second-class BSP candidates anchored to a confirmed strict first-class event."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint, stable_second_class_event_id
from .semantics import engineering_semantic_mapping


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


def detect_second_class_events(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    levels: Mapping[str, Any],
    first_class_events: Sequence[Mapping[str, Any]],
    as_of_root_l0_idx: int,
    input_snapshot_mode: str,
    structure_manifest_revision: str,
    algorithm_revision: str,
    level_revision: str,
    level_revisions: Mapping[str, str] | None = None,
    generation_revision: str = "",
    snapshot_revision: str = "",
    centers_by_level: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Detect the first same-level return after an eligible first-class anchor."""
    level = str(target_level).strip().upper()
    if not level.startswith("L") or int(level[1:]) < 1:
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

    for raw_anchor in first_class_events:
        anchor = dict(raw_anchor)
        scope = dict(anchor.get("scope") or {})
        side = str(anchor.get("side") or "").lower()
        anchor_as_of = dict(anchor.get("as_of") or {})
        if (
            str(scope.get("symbol") or anchor.get("symbol") or "").strip().upper() != normalized_symbol
            or str(scope.get("base_level") or anchor.get("base_level") or "").strip().upper() != normalized_base
            or str(anchor.get("target_level") or "").upper() != level
            or str(anchor.get("bsp_family") or "") != "first"
            or str(anchor.get("analysis_state") or "") not in {
                "STRUCTURAL_CANDIDATE",
                "MORPHOLOGY_CONFIRMED",
                "NESTING_CONFIRMED",
                "TRIGGERED",
            }
            or side not in {"buy", "sell"}
            or not str(anchor.get("event_id") or "")
            or not str(anchor.get("event_revision") or "")
            or str(anchor.get("event_revision")) != bsp_event_revision(anchor)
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
        try:
            first_extreme = float(dict(anchor.get("structural_candidate") or {})["first_extreme"])
        except (KeyError, TypeError, ValueError):
            continue
        return_extreme = _low(return_leg) if side == "buy" else _high(return_leg)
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
            },
            "quality": {
                "holds_first_extreme": holds_first_extreme,
                "classification_effect": "quality_only_not_structural_validity",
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
    return events


__all__ = ["detect_second_class_events"]
