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


def _authority_cross_owner_return_proof(
    *,
    scope: Mapping[str, Any],
    raw_event: Mapping[str, Any],
    scope_roots: Sequence[int],
    center_roots: Sequence[int],
    leave_roots: Sequence[int],
    return_roots: Sequence[int],
    return_leg: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Verify the sole V40 exception to the owner-root containment rule."""
    try:
        source_indices = [int(value) for value in scope["source_level_local_indices"]]
        leave_idx = int(raw_event["leave_global_idx"])
        return_idx = int(raw_event["confirm_global_idx"])
    except (KeyError, TypeError, ValueError):
        return None
    if (
        raw_event.get("confirmation_outside_candidate") is not True
        or not source_indices
        or leave_idx != source_indices[-1]
        or return_idx != leave_idx + 1
        or _idx(return_leg) != return_idx
        or any(root not in scope_roots for root in [*center_roots, *leave_roots])
        or any(root in scope_roots for root in return_roots)
        or not _valid_ordered_root_groups([leave_roots, return_roots])
    ):
        return None
    for raw_proof in scope.get("cross_owner_return_proofs") or []:
        if not isinstance(raw_proof, Mapping):
            continue
        proof = dict(raw_proof)
        binding = proof.get("event_binding") or {}
        stored_binding = proof.get("stored_authority_event_binding") or {}
        try:
            proof_return_roots = [
                int(root) for root in proof["return_root_l0_segment_indices"]
            ]
            next_indices = [
                int(value) for value in proof["next_owner_source_level_local_indices"]
            ]
            proof_owner_end_idx = int(proof.get("owner_end_seg_idx", -1))
            proof_return_idx = int(proof.get("return_seg_idx", -1))
            next_owner_match_count = int(proof.get("next_owner_match_count", 0))
        except (KeyError, TypeError, ValueError):
            continue
        if (
            proof.get("binding") != "authoritative_v40_adjacent_return_provenance"
            or proof.get("verified") is not True
            or dict(binding) != dict(raw_event)
            or dict(stored_binding) != dict(raw_event)
            or proof_owner_end_idx != leave_idx
            or proof_return_idx != return_idx
            or proof_return_roots != list(return_roots)
            or str(proof.get("return_source_fingerprint") or "")
            != source_fingerprint([return_leg])
            or proof.get("return_source_confirmed") is not True
            or proof.get("owner_return_source_contiguous_exact_once") is not True
            or next_owner_match_count != 1
            or not next_indices
            or next_indices != list(range(next_indices[0], next_indices[-1] + 1))
            or len(next_indices) != len(set(next_indices))
            or set(next_indices).intersection(source_indices)
            or next_indices[0] != return_idx
            or proof.get("next_owner_starts_at_return") is not True
            or proof.get("next_owner_nonblocked") is not True
            or proof.get("next_owner_hard_conflict_free") is not True
            or proof.get("dependency_scope")
            != "owner_plus_single_confirmed_adjacent_return_only"
        ):
            continue
        return proof
    return None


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
    authority_unit_scope: Mapping[str, Any] | None = None,
    authority_role_events: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Detect strict structural third buys/sells at ``target_level``.

    A candidate requires the first confirmed non-member segment after an
    official center to depart its fixed bounds, followed immediately by the
    first confirmed reverse segment as the return. A final parent boundary
    does not terminate this same-level sequence. The return may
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

    # V40 may confirm a completed A from a real third-BSP whose first return
    # sits in the adjacent physical pending B.  The authority already stores
    # that exact role event; project it without inventing a final L1 parent or
    # rerunning movement classification.
    if authority_unit_scope is not None:
        scope = dict(authority_unit_scope)
        try:
            scope_roots = [int(root) for root in scope["root_l0_segment_indices"]]
        except (KeyError, TypeError, ValueError):
            scope_roots = []
        scope_valid = (
            scope.get("binding") == "authoritative_v40_unit_role_provenance"
            and bool(scope_roots)
            and scope_roots == list(range(scope_roots[0], scope_roots[-1] + 1))
            and len(scope_roots) == len(set(scope_roots))
            and all(root in l0_by_root for root in scope_roots)
            and str(scope.get("completion_state") or "") in {"complete", "forming"}
            and bool(str(scope.get("source_fingerprint") or ""))
        )
        for raw in authority_role_events or []:
            if not scope_valid:
                break
            try:
                event_type = str(raw["event_type"])
                member_indices = [int(value) for value in raw["center_member_global_indices"]]
                core_indices = [int(value) for value in raw["center_core_global_indices"]]
                leave_idx = int(raw["leave_global_idx"])
                return_idx = int(raw["confirm_global_idx"])
                zd, zg = float(raw["center_zd"]), float(raw["center_zg"])
                confirmation_price = float(raw["confirmation_price"])
            except (KeyError, TypeError, ValueError):
                continue
            if (
                event_type not in {"third_buy", "third_sell"}
                or not member_indices or len(core_indices) != 3
                or member_indices != list(range(member_indices[0], member_indices[-1] + 1))
                or any(idx not in segment_by_idx for idx in [*member_indices, leave_idx, return_idx])
                or return_idx != leave_idx + 1
                or any(not _is_confirmed(segment_by_idx[idx]) for idx in set([*member_indices, leave_idx, return_idx]))
            ):
                continue
            member_segments = [segment_by_idx[idx] for idx in member_indices]
            leave_leg, return_leg = segment_by_idx[leave_idx], segment_by_idx[return_idx]
            center_roots = [root for row in member_segments for root in _root_indices(row)]
            leave_roots, return_roots = _root_indices(leave_leg), _root_indices(return_leg)
            cross_owner_return_proof = _authority_cross_owner_return_proof(
                scope=scope,
                raw_event=raw,
                scope_roots=scope_roots,
                center_roots=center_roots,
                leave_roots=leave_roots,
                return_roots=return_roots,
                return_leg=return_leg,
            )
            if (
                not _valid_ordered_root_groups([_root_indices(row) for row in member_segments])
                or not _valid_root_group(leave_roots)
                or not _valid_root_group(return_roots)
                or any(root not in scope_roots for root in set(center_roots + leave_roots))
                or (
                    any(root not in scope_roots for root in return_roots)
                    and cross_owner_return_proof is None
                )
                or max(return_roots) > int(as_of_root_l0_idx)
            ):
                continue
            side = "buy" if event_type == "third_buy" else "sell"
            bsp_code = "3B" if side == "buy" else "3S"
            center_fp = source_fingerprint([l0_by_root[root] for root in sorted(set(center_roots))])
            leave_fp = source_fingerprint([l0_by_root[root] for root in leave_roots])
            critical_fp = source_fingerprint([l0_by_root[root] for root in return_roots])
            event_id = stable_bsp_event_id(
                symbol=symbol, base_level=base_level, target_level=level,
                bsp_type=event_type, center_source_fingerprint=center_fp,
                leave_source_fingerprint=leave_fp, critical_source_fingerprint=critical_fp,
            )
            effective_revisions = {str(k).upper(): str(v) for k, v in dict(level_revisions or {}).items()}
            effective_revisions.setdefault(level, str(level_revision))
            event = {
                "schema_version": "chan_bsp_event_v1",
                "event_id": event_id,
                "event_revision": "",
                "scope": {"symbol": str(symbol).strip().upper(), "base_level": str(base_level).strip().upper()},
                "symbol": str(symbol).strip().upper(), "base_level": str(base_level).strip().upper(),
                "target_level": level, "context_level": "", "locator_level": "L0",
                "bsp_family": "third", "bsp_type": event_type, "bsp_code": bsp_code,
                "side": side, "state": "STRUCTURAL_CANDIDATE", "analysis_state": "STRUCTURAL_CANDIDATE",
                "event_time": str(return_leg.get("t2") or ""),
                "event_price": round(confirmation_price, 8),
                "center": {
                    "center_id": raw.get("center_id"), "level": level,
                    "parent_level": str(scope.get("level") or "L1"),
                    "parent_fingerprint": scope.get("source_fingerprint"),
                    "core_root_l0_segment_indices": sorted({root for idx in core_indices for root in _root_indices(segment_by_idx[idx])}),
                    "zd": round(zd, 8), "zg": round(zg, 8),
                    "start_seg_idx": member_indices[0], "end_seg_idx": member_indices[-1],
                    "source_fingerprint": center_fp, "content_fingerprint": "", "hypothesis_fingerprint": "",
                    "parent_scope": scope,
                },
                "leave_leg": {**_leg_payload(leave_leg), "source_fingerprint": leave_fp},
                "critical_leg": {**_leg_payload(return_leg), "source_fingerprint": critical_fp},
                "target_critical_leg_root_l0_range": [min(return_roots), max(return_roots)],
                "invalidation": {
                    "rule": "pullback_reenters_center", "price": round(zg if side == "buy" else zd, 8),
                    "operator": "<=" if side == "buy" else ">=",
                    "reference": "center.zg" if side == "buy" else "center.zd", "tolerance": 0.0,
                },
                "evidence": {
                    "source": "authoritative_v40_role_event",
                    "authority_role_event": dict(raw),
                    "first_leave_first_return_only": True,
                    "pullback_stays_outside_center": True,
                    "cross_owner_return_proof": cross_owner_return_proof,
                },
                "structure_evidence": {
                    "status": "MORPHOLOGY_CONFIRMED",
                    "rule": "authoritative_v40_first_leave_first_return_role_event",
                    "return_stays_outside_center": True,
                },
                "semantic_mapping": engineering_semantic_mapping(
                    [("departure_leg", leave_leg), ("first_return_leg", return_leg)],
                    target_level=level, levels=levels, centers_by_level=centers_by_level,
                    as_of_root_l0_idx=as_of_root_l0_idx,
                ),
                "interval_nesting": {"status": "NOT_EVALUATED", "ready_for_confirmation": False,
                                     "snapshot_as_of_verified": True},
                "confirmation_path": [],
                "readiness": {"status": "MORPHOLOGY_CONFIRMED", "blocker": ""},
                "actionability": {"status": "ANALYSIS_ONLY", "reason": "stock_projection_requires_freshness"},
                "trigger": {"status": "PENDING", "level": "L0", "evidence": {}},
                "delivery": {"status": "PENDING"},
                "structure_manifest_revision": str(structure_manifest_revision),
                "algorithm_revision": str(algorithm_revision), "level_revision": str(level_revision),
                "revisions": {
                    "bsp_rules_revision": BSP_RULES_REVISION,
                    "structure_manifest_revision": str(structure_manifest_revision),
                    "algorithm_revision": str(algorithm_revision),
                    "target_level_revision": str(level_revision),
                    "level_revisions": effective_revisions,
                    "center_revision": str(center_revision),
                    "generation_revision": str(generation_revision),
                    "snapshot_revision": str(snapshot_revision),
                },
                "as_of_root_l0_idx": int(as_of_root_l0_idx), "input_snapshot_mode": str(input_snapshot_mode),
                "as_of": {"root_l0_idx": int(as_of_root_l0_idx), "snapshot_mode": str(input_snapshot_mode),
                          "verified": True, "snapshot_revision": str(snapshot_revision)},
                "structural_candidate": {
                    "parent_scope": scope,
                    "reference_center": {"center_id": raw.get("center_id"), "source_fingerprint": center_fp,
                                         "zd": round(zd, 8), "zg": round(zg, 8)},
                    "leave_leg": {**_leg_payload(leave_leg), "source_fingerprint": leave_fp},
                    "return_leg": {**_leg_payload(return_leg), "source_fingerprint": critical_fp},
                },
            }
            event["event_revision"] = bsp_event_revision(event)
            events.append(event)

    for center in centers:
        lifecycle_state = str(center.get("lifecycle_state") or "")
        if lifecycle_state == "LIVE_TAIL_OPEN" or center.get("is_sure") is False:
            continue
        if authority_unit_scope is None and center.get("parent_pending") is True:
            continue
        try:
            zd = float(center.get("zd"))
            zg = float(center.get("zg"))
            center_end_idx = int(center.get("end_seg_idx"))
        except (TypeError, ValueError):
            continue
        if zd > zg:
            continue
        center_end = segment_by_idx.get(center_end_idx)
        center_end_pos = position_by_idx.get(center_end_idx)
        if center_end_pos is None or center_end_pos + 2 >= len(segments):
            continue
        departure = segments[center_end_pos + 1]
        return_leg = segments[center_end_pos + 2]
        leave_idx, return_idx = _idx(departure), _idx(return_leg)
        declared_leave = center.get("leave_seg_idx")
        if declared_leave is not None:
            try:
                if int(declared_leave) != leave_idx:
                    continue
            except (TypeError, ValueError):
                continue
        member_indices = [int(idx) for idx in (center.get("segment_indices") or center.get("core_segment_indices") or [])]
        member_segments = [segment_by_idx[idx] for idx in member_indices if idx in segment_by_idx]
        if (
            center_end is None
            or return_leg is None
            or center_end_pos is None
            or leave_idx != center_end_idx + 1
            or return_idx != leave_idx + 1
            or len(member_segments) < 3
            or sorted(member_indices) != list(range(min(member_indices), max(member_indices) + 1))
            or center_end_idx != max(member_indices)
            or any(not _is_confirmed(row) for row in member_segments)
            or any(_direction(left) == _direction(right) for left, right in zip(member_segments, member_segments[1:]))
        ):
            continue
        if not _is_confirmed(departure) or not _is_confirmed(return_leg):
            continue

        departure_direction = _direction(departure)
        return_direction = _direction(return_leg)
        if (
            not departure_direction
            or not return_direction
            or departure_direction == _direction(center_end)
            or departure_direction == return_direction
            or not str(center_end.get("t2") or "")
            or not str(departure.get("t2") or "")
            or str(center_end.get("t2") or "") != str(departure.get("t1") or "")
            or str(departure.get("t2") or "") != str(return_leg.get("t1") or "")
            or abs(float(center_end.get("p2") or 0.0) - float(departure.get("p1") or 0.0)) > 1e-12
            or abs(float(departure.get("p2") or 0.0) - float(return_leg.get("p1") or 0.0)) > 1e-12
        ):
            continue
        bsp_type = ""
        side = ""
        return_outside = False
        invalidation_price = 0.0
        evidence: dict[str, Any] = {
            "official_center_end_member_segment_idx": center_end_idx,
            "official_center_leave_segment_idx": leave_idx,
            "departure_segment_idx": leave_idx,
            "return_segment_idx": return_idx,
            "center_zd": round(zd, 8),
            "center_zg": round(zg, 8),
        }
        if departure_direction == "up" and return_direction == "down" and float(departure.get("p2") or 0.0) > zg:
            pullback_low = _low(return_leg)
            return_outside = pullback_low > zg
            bsp_type, side, invalidation_price = "third_buy", "buy", zg
            evidence["pullback_low"] = round(pullback_low, 8)
        elif departure_direction == "down" and return_direction == "up" and float(departure.get("p2") or 0.0) < zd:
            pullback_high = _high(return_leg)
            return_outside = pullback_high < zd
            bsp_type, side, invalidation_price = "third_sell", "sell", zd
            evidence["pullback_high"] = round(pullback_high, 8)
        if not bsp_type or not return_outside:
            continue

        roots = _root_indices(return_leg)
        center_root_groups = [_root_indices(row) for row in member_segments]
        center_roots = sorted({root for group in center_root_groups for root in group})
        departure_roots = _root_indices(departure)
        if (
            not _valid_ordered_root_groups(center_root_groups)
            or not _valid_root_group(departure_roots)
            or not _valid_root_group(roots)
            or not _valid_ordered_root_groups([*center_root_groups, departure_roots, roots])
            or max(departure_roots) >= min(roots)
            or not _valid_root_group([*departure_roots, *roots])
            or max(roots) > int(as_of_root_l0_idx)
        ):
            continue
        evidence["pullback_does_not_cross_center_boundary"] = True
        evidence["pullback_stays_outside_center"] = True
        evidence["first_departure_segment_idx"] = leave_idx
        evidence["first_return_segment_idx"] = return_idx
        evidence["departure_role"] = "first_nonmember_after_center"
        evidence["return_role"] = "first_reverse_segment_after_departure"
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
        if authority_unit_scope is not None:
            scope = dict(authority_unit_scope)
            try:
                parent_roots = [int(root) for root in scope["root_l0_segment_indices"]]
            except (KeyError, TypeError, ValueError):
                continue
            if (
                scope.get("binding") != "authoritative_v40_unit_role_provenance"
                or not parent_roots
                or parent_roots != list(range(parent_roots[0], parent_roots[-1] + 1))
                or len(parent_roots) != len(set(parent_roots))
                or any(root not in l0_by_root for root in parent_roots)
                or str(scope.get("completion_state") or "") not in {"complete", "forming"}
                or not str(scope.get("source_fingerprint") or "")
            ):
                continue
            parent_level = str(scope.get("level") or parent_level or "L1").upper()
            parent_fingerprint = str(scope["source_fingerprint"])
        else:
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
        evidence["departure_crosses_parent_boundary"] = not set(departure_roots).issubset(parent_roots) if parent_roots else None
        evidence["return_crosses_parent_boundary"] = not set(roots).issubset(parent_roots) if parent_roots else None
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
                    "parent_scope": (
                        dict(authority_unit_scope)
                        if authority_unit_scope is not None
                        else {
                            "binding": "final_parent_provenance" if parent_fingerprint else "unresolved",
                            "level": parent_level,
                            "source_fingerprint": parent_fingerprint,
                            "root_l0_segment_indices": parent_roots,
                        }
                    ),
                },
                "leave_leg": {**_leg_payload(departure), "source_fingerprint": leave_source_fp},
                "critical_leg": _leg_payload(return_leg),
                "target_critical_leg_root_l0_range": [min(roots), max(roots)],
                "invalidation": {
                    "rule": "pullback_reenters_center",
                    "price": round(invalidation_price, 8),
                    "operator": "<=" if side == "buy" else ">=",
                    "reference": "center.zg" if side == "buy" else "center.zd",
                    "tolerance": 0.0,
                },
                "evidence": evidence,
                "structure_evidence": {
                    "status": "MORPHOLOGY_CONFIRMED",
                    "rule": "first_leave_then_first_return_stays_outside_center",
                    "first_departure_segment_idx": leave_idx,
                    "first_return_segment_idx": return_idx,
                    "first_return_ordinal": 1,
                    "center_boundary_reference": (
                        "center.zg" if side == "buy" else "center.zd"
                    ),
                    "return_stays_outside_center": True,
                },
                "semantic_mapping": engineering_semantic_mapping(
                    [("departure_leg", departure), ("first_return_leg", return_leg)],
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
                    "parent_scope": (
                        dict(authority_unit_scope)
                        if authority_unit_scope is not None
                        else {
                            "binding": "final_parent_provenance" if parent_fingerprint else "unresolved",
                            "level": parent_level,
                            "source_fingerprint": parent_fingerprint,
                            "root_l0_segment_indices": parent_roots,
                        }
                    ),
                    "reference_center": {
                        **center_identity,
                        "center_id": center.get("center_id"),
                        "source_fingerprint": center_source_fp,
                    },
                    "leave_leg": {**_leg_payload(departure), "source_fingerprint": leave_source_fp},
                    "return_leg": {**_leg_payload(return_leg), "source_fingerprint": critical_source_fp},
                },
            }
        event["critical_leg"]["source_fingerprint"] = critical_source_fp
        event["event_revision"] = bsp_event_revision(event)
        events.append(event)

    return events


__all__ = ["detect_third_class_events"]
