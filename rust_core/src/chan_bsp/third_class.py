"""Third-class BSP candidates from official same-level centers and segments."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint, stable_bsp_event_id
from .online.identity import (
    stable_center_content_fingerprint,
    stable_third_center_hypothesis_fingerprint,
)
from .semantics import engineering_semantic_mapping


def _rows(payload: Any, key: str) -> list[dict[str, Any]]:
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
    return "up" if raw in {"up", "向上"} else "down" if raw in {"down", "向下"} else ""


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


def _root_indices(row: Mapping[str, Any]) -> list[int]:
    value = row.get("source_root_l0_segment_indices") or []
    result: list[int] = []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for item in value:
            try:
                result.append(int(item))
            except (TypeError, ValueError):
                continue
    return result


def _is_confirmed(row: Mapping[str, Any]) -> bool:
    return row.get("is_sure") is True and str(row.get("unit_type") or "").lower() != "boundary_pending"


def _valid_root_group(indices: Sequence[int]) -> bool:
    roots = [int(value) for value in indices]
    return bool(roots) and len(roots) == len(set(roots)) and sorted(roots) == list(range(min(roots), max(roots) + 1))


def _valid_ordered_root_groups(groups: Sequence[Sequence[int]]) -> bool:
    normalized = [[int(value) for value in group] for group in groups]
    if not normalized or any(not _valid_root_group(group) for group in normalized):
        return False
    root_union = {root for group in normalized for root in group}
    return (
        sum(len(set(group)) for group in normalized) == len(root_union)
        and all(max(left) < min(right) for left, right in zip(normalized, normalized[1:]))
        and _valid_root_group(sorted(root_union))
    )


def _leg_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    roots = _root_indices(row)
    return {
        "segment_idx": _idx(row),
        "segment_name": str(row.get("name") or ""),
        "direction": _direction(row),
        "t1": str(row.get("t1") or ""),
        "t2": str(row.get("t2") or ""),
        "p1": round(float(row.get("p1") or 0.0), 8),
        "p2": round(float(row.get("p2") or 0.0), 8),
        "low": round(_low(row), 8),
        "high": round(_high(row), 8),
        "root_l0_segment_indices": roots,
        "root_l0_range": [min(roots), max(roots)] if roots else [],
    }


def _center_identity(center: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    start = segment_by_idx.get(int(center.get("start_seg_idx") or -1), {})
    end = segment_by_idx.get(int(center.get("end_seg_idx") or -1), {})
    return {
        "start_time": str(start.get("t1") or ""),
        "end_time": str(end.get("t2") or ""),
        "zd": round(float(center.get("zd") or 0.0), 8),
        "zg": round(float(center.get("zg") or 0.0), 8),
    }


def detect_third_class_events(
    *,
    symbol: str,
    base_level: str,
    target_level: str,
    levels: Mapping[str, Any],
    centers_by_level: Mapping[str, Any],
    as_of_root_l0_idx: int,
    input_snapshot_mode: str,
    structure_manifest_revision: str,
    algorithm_revision: str,
    level_revision: str,
    level_revisions: Mapping[str, str] | None = None,
    center_revision: str = "",
    generation_revision: str = "",
    snapshot_revision: str = "",
    require_stable_center_identity: bool = False,
) -> list[dict[str, Any]]:
    """Detect strict structural third buys/sells at ``target_level``.

    A candidate requires an official center whose terminal member segment has
    already departed the fixed center bounds, followed immediately by the
    official first non-member segment as the completed return.  The return may
    touch, but must not cross, the relevant center boundary.  This function creates structural candidates;
    it does not claim the lower-level end has been confirmed.
    """
    level = str(target_level).upper()
    segments = sorted(_rows(levels.get(level), "segments"), key=_idx)
    centers = _rows(centers_by_level.get(level), "centers")
    segment_by_idx = {_idx(row): row for row in segments}
    position_by_idx = {_idx(row): pos for pos, row in enumerate(segments)}
    l0_segments = _rows(levels.get("L0"), "segments")
    l0_by_root = {
        root: row
        for row in l0_segments
        for root in _root_indices(row)
    }
    events: list[dict[str, Any]] = []

    for center in centers:
        lifecycle_state = str(center.get("lifecycle_state") or "")
        if lifecycle_state and lifecycle_state != "LEFT_INSIDE_PARENT":
            continue
        if (
            "eligible_for_leave_based_bsp" in center
            and center.get("eligible_for_leave_based_bsp") is not True
        ):
            continue
        try:
            zd = float(center.get("zd"))
            zg = float(center.get("zg"))
            center_end_idx = int(center.get("end_seg_idx"))
            leave_idx = int(center.get("leave_seg_idx"))
        except (TypeError, ValueError):
            continue
        if zd > zg:
            continue
        center_end = segment_by_idx.get(center_end_idx)
        return_leg = segment_by_idx.get(leave_idx)
        center_end_pos = position_by_idx.get(center_end_idx)
        return_pos = position_by_idx.get(leave_idx)
        member_indices = [int(idx) for idx in (center.get("segment_indices") or center.get("core_segment_indices") or [])]
        member_segments = [segment_by_idx[idx] for idx in member_indices if idx in segment_by_idx]
        if (
            center_end is None
            or return_leg is None
            or center_end_pos is None
            or return_pos != center_end_pos + 1
            or len(member_segments) < 3
            or sorted(member_indices) != list(range(min(member_indices), max(member_indices) + 1))
            or center_end_idx != max(member_indices)
            or any(not _is_confirmed(row) for row in member_segments)
            or any(_direction(left) == _direction(right) for left, right in zip(member_segments, member_segments[1:]))
        ):
            continue
        if not _is_confirmed(center_end) or not _is_confirmed(return_leg):
            continue

        departure_direction = _direction(center_end)
        return_direction = _direction(return_leg)
        if (
            not departure_direction
            or not return_direction
            or departure_direction == return_direction
            or abs(float(center_end.get("p2") or 0.0) - float(return_leg.get("p1") or 0.0)) > 1e-12
        ):
            continue
        bsp_type = ""
        side = ""
        return_outside = False
        invalidation_price = 0.0
        evidence: dict[str, Any] = {
            "official_center_end_member_segment_idx": center_end_idx,
            "official_center_leave_segment_idx": leave_idx,
            "departure_segment_idx": center_end_idx,
            "return_segment_idx": leave_idx,
            "center_zd": round(zd, 8),
            "center_zg": round(zg, 8),
        }
        if departure_direction == "up" and return_direction == "down" and float(center_end.get("p2") or 0.0) > zg:
            pullback_low = _low(return_leg)
            return_outside = pullback_low >= zg
            bsp_type, side, invalidation_price = "third_buy", "buy", zg
            evidence["pullback_low"] = round(pullback_low, 8)
        elif departure_direction == "down" and return_direction == "up" and float(center_end.get("p2") or 0.0) < zd:
            pullback_high = _high(return_leg)
            return_outside = pullback_high <= zd
            bsp_type, side, invalidation_price = "third_sell", "sell", zd
            evidence["pullback_high"] = round(pullback_high, 8)
        if not bsp_type or not return_outside:
            continue

        roots = _root_indices(return_leg)
        center_root_groups = [_root_indices(row) for row in member_segments]
        center_roots = sorted({root for group in center_root_groups for root in group})
        departure_roots = _root_indices(center_end)
        if (
            not _valid_ordered_root_groups(center_root_groups)
            or not _valid_root_group(departure_roots)
            or not _valid_root_group(roots)
            or departure_roots != center_root_groups[-1]
            or max(departure_roots) >= min(roots)
            or not _valid_root_group([*departure_roots, *roots])
            or max(roots) > int(as_of_root_l0_idx)
        ):
            continue
        evidence["pullback_does_not_cross_center_boundary"] = True
        evidence["pullback_stays_outside_center"] = True
        evidence["first_departure_segment_idx"] = center_end_idx
        evidence["first_return_segment_idx"] = leave_idx
        evidence["first_return_ordinal"] = 1
        evidence["first_leave_first_return_only"] = True
        center_identity = _center_identity(center, segment_by_idx)
        center_atoms = [l0_by_root[root] for root in center_roots if root in l0_by_root]
        leave_atoms = [l0_by_root[root] for root in departure_roots if root in l0_by_root]
        critical_atoms = [l0_by_root[root] for root in roots if root in l0_by_root]
        if (
            len(center_atoms) != len(set(center_roots))
            or len(leave_atoms) != len(set(departure_roots))
            or len(critical_atoms) != len(set(roots))
        ):
            continue
        center_source_fp = source_fingerprint(center_atoms)
        leave_source_fp = source_fingerprint(leave_atoms)
        critical_source_fp = source_fingerprint(critical_atoms)
        core_member_indices = [
            int(value)
            for value in (
                center.get("core_segment_indices")
                or center.get("segment_indices")
                or []
            )
        ]
        core_roots = sorted(
            {
                root
                for member_idx in core_member_indices
                for root in _root_indices(segment_by_idx.get(member_idx, {}))
            }
        )
        parent_level = str(center.get("parent_level") or "").upper()
        try:
            parent_idx = int(center.get("parent_segment_idx"))
        except (TypeError, ValueError):
            parent_idx = -1
        parent_segment = next(
            (
                row
                for row in _rows(levels.get(parent_level), "segments")
                if _idx(row) == parent_idx
            ),
            None,
        )
        parent_roots = _root_indices(parent_segment or {})
        parent_atoms = [
            l0_by_root[root]
            for root in parent_roots
            if root in l0_by_root
        ]
        parent_fingerprint = (
            source_fingerprint(parent_atoms)
            if parent_roots and len(parent_atoms) == len(set(parent_roots))
            else ""
        )
        core_atoms = [
            l0_by_root[root]
            for root in core_roots
            if root in l0_by_root
        ]
        center_hypothesis_fingerprint = (
            stable_third_center_hypothesis_fingerprint(
                level=level,
                parent_level=parent_level,
                parent_anchor_fingerprint=source_fingerprint(
                    [l0_by_root[parent_roots[0]]]
                ),
                core_source_fingerprint=source_fingerprint(core_atoms),
                zd=zd,
                zg=zg,
            )
            if parent_roots
            and parent_roots[0] in l0_by_root
            and core_roots
            and len(core_atoms) == len(set(core_roots))
            else ""
        )
        center_content_fingerprint = (
            stable_center_content_fingerprint(
                level=level,
                parent_fingerprint=parent_fingerprint,
                core_root_l0_segment_indices=core_roots,
                zd=zd,
                zg=zg,
            )
            if parent_fingerprint and core_roots
            else ""
        )
        if require_stable_center_identity and not center_content_fingerprint:
            continue
        event_id = stable_bsp_event_id(
            symbol=symbol,
            base_level=base_level,
            target_level=level,
            bsp_type=bsp_type,
            center_source_fingerprint=center_source_fp,
            leave_source_fingerprint=leave_source_fp,
            critical_source_fingerprint=critical_source_fp,
        )
        target_no = int(level[1:])
        bsp_code = "3B" if side == "buy" else "3S"
        snapshot_roots = sorted(l0_by_root)
        verified_snapshot = bool(
            snapshot_roots
            and max(snapshot_roots) <= int(as_of_root_l0_idx)
        )
        analysis_state = "STRUCTURAL_CANDIDATE" if verified_snapshot else "BLOCKED_UNVERIFIED_SNAPSHOT"
        effective_level_revisions = {
            str(key).upper(): str(value)
            for key, value in dict(level_revisions or {}).items()
        }
        if level not in effective_level_revisions:
            effective_level_revisions[level] = str(level_revision)
        event = {
                "schema_version": "chan_bsp_event_v1",
                "event_id": event_id,
                "event_revision": "",
                "scope": {"symbol": str(symbol).strip().upper(), "base_level": str(base_level).strip().upper()},
                "symbol": str(symbol).strip().upper(),
                "base_level": str(base_level).strip().upper(),
                "target_level": level,
                "context_level": f"L{target_no + 1}" if f"L{target_no + 1}" in levels else "",
                "locator_level": "L0",
                "bsp_family": "third",
                "bsp_type": bsp_type,
                "bsp_code": bsp_code,
                "side": side,
                "state": analysis_state,
                "analysis_state": analysis_state,
                "event_time": str(return_leg.get("t2") or ""),
                "event_price": round(_low(return_leg) if side == "buy" else _high(return_leg), 8),
                "center": {
                    "center_id": center.get("center_id"),
                    "level": level,
                    "parent_level": parent_level,
                    "parent_fingerprint": parent_fingerprint,
                    "core_root_l0_segment_indices": core_roots,
                    "zd": round(zd, 8),
                    "zg": round(zg, 8),
                    "start_seg_idx": center.get("start_seg_idx"),
                    "end_seg_idx": center.get("end_seg_idx"),
                    "source_fingerprint": center_source_fp,
                    "content_fingerprint": center_content_fingerprint,
                    "hypothesis_fingerprint": center_hypothesis_fingerprint,
                },
                "leave_leg": {**_leg_payload(center_end), "source_fingerprint": leave_source_fp},
                "critical_leg": _leg_payload(return_leg),
                "target_critical_leg_root_l0_range": [min(roots), max(roots)],
                "invalidation": {
                    "rule": "pullback_reenters_center",
                    "price": round(invalidation_price, 8),
                    "operator": "<" if side == "buy" else ">",
                    "reference": "center.zg" if side == "buy" else "center.zd",
                    "tolerance": 0.0,
                },
                "evidence": evidence,
                "structure_evidence": {
                    "status": "MORPHOLOGY_CONFIRMED",
                    "rule": "first_leave_then_first_return_stays_outside_center",
                    "first_departure_segment_idx": center_end_idx,
                    "first_return_segment_idx": leave_idx,
                    "first_return_ordinal": 1,
                    "center_boundary_reference": (
                        "center.zg" if side == "buy" else "center.zd"
                    ),
                    "return_stays_outside_center": True,
                },
                "semantic_mapping": engineering_semantic_mapping(
                    [("departure_leg", center_end), ("first_return_leg", return_leg)],
                    target_level=level,
                    levels=levels,
                    centers_by_level=centers_by_level,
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
                "trigger": {"status": "PENDING", "level": "L0", "evidence": {}},
                "delivery": {"status": "PENDING"},
                "structure_manifest_revision": str(structure_manifest_revision),
                "algorithm_revision": str(algorithm_revision),
                "level_revision": str(level_revision),
                "revisions": {
                    "bsp_rules_revision": BSP_RULES_REVISION,
                    "structure_manifest_revision": str(structure_manifest_revision),
                    "algorithm_revision": str(algorithm_revision),
                    "target_level_revision": str(level_revision),
                    "level_revisions": effective_level_revisions,
                    "center_revision": str(center_revision),
                    "generation_revision": str(generation_revision),
                    "snapshot_revision": str(snapshot_revision),
                },
                "as_of_root_l0_idx": int(as_of_root_l0_idx),
                "input_snapshot_mode": str(input_snapshot_mode),
                    "as_of": {
                        "root_l0_idx": int(as_of_root_l0_idx),
                        "snapshot_mode": str(input_snapshot_mode),
                        "verified": verified_snapshot,
                        "snapshot_revision": str(snapshot_revision),
                    },
                "structural_candidate": {
                    "reference_center": {
                        **center_identity,
                        "center_id": center.get("center_id"),
                        "source_fingerprint": center_source_fp,
                    },
                    "leave_leg": {**_leg_payload(center_end), "source_fingerprint": leave_source_fp},
                    "return_leg": {**_leg_payload(return_leg), "source_fingerprint": critical_source_fp},
                },
            }
        event["critical_leg"]["source_fingerprint"] = critical_source_fp
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)

    return events


__all__ = ["detect_third_class_events"]
