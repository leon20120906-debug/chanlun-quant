"""Read-only projection of the unresolved official L0 suffix into an L1 tail."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence

from ..events import BSP_RULES_REVISION, source_fingerprint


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


def _number(value: Any) -> float:
    return float(0.0 if value is None else value)


def _stable_digest(prefix: str, payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"


def _l0_analysis_payload(bundle: Mapping[str, Any]) -> dict[str, Any]:
    report = bundle.get("analysis_report") or {}
    if not isinstance(report, Mapping):
        return {}
    for row in report.get("levels") or []:
        if isinstance(row, Mapping) and str(row.get("level") or "").upper() == "L0":
            payload = row.get("payload") or {}
            return dict(payload) if isinstance(payload, Mapping) else {}
    return {}


def evaluate_tail_l0_movement_watch_eligibility(
    *,
    bundle: Mapping[str, Any],
    tail: Mapping[str, Any],
) -> dict[str, Any]:
    """Gate the public WATCH stage on an official L0 movement core.

    The accepted same-level classifier defines a movement only after an L0
    center core exists.  A lone ``boundary_pending`` L0 segment is therefore a
    pre-watch research tail, not a buy/sell-point observation.
    """
    try:
        local_indices = [
            int(value)
            for value in (tail.get("source_level_local_indices") or [])
        ]
    except (TypeError, ValueError):
        local_indices = []
    base = {
        "schema_version": "chan_bsp_watch_stage_eligibility_v1",
        "tail_l0_segment_count": len(local_indices),
        "tail_l0_segment_indices": local_indices,
    }
    if not local_indices or len(local_indices) != len(set(local_indices)):
        return {
            **base,
            "status": "BLOCKED",
            "reason": "tail_l0_segment_identity_invalid",
        }

    payload = _l0_analysis_payload(bundle)
    centers = _rows(payload, "centers")
    movements = _rows(payload, "movements")
    if not payload:
        return {
            **base,
            "status": "BLOCKED",
            "reason": "official_l0_movement_analysis_unavailable",
        }

    local_set = set(local_indices)
    accepted_centers: list[dict[str, Any]] = []
    for center in centers:
        try:
            core = [
                int(value)
                for value in (
                    center.get("core_segment_indices")
                    or center.get("segment_indices")
                    or []
                )
            ]
        except (TypeError, ValueError):
            continue
        if (
            len(core) < 3
            or len(core) != len(set(core))
            or core != list(range(core[0], core[-1] + 1))
            or not set(core).issubset(local_set)
        ):
            continue
        accepted_centers.append(
            {
                "center_id": center.get("center_id"),
                "movement_id": center.get("movement_id"),
                "core_segment_indices": core,
                "zd": center.get("zd"),
                "zg": center.get("zg"),
            }
        )

    if not accepted_centers:
        return {
            **base,
            "status": "PREWATCH",
            "reason": "official_l0_movement_not_formed",
            "official_l0_center_count_inside_tail": 0,
        }

    accepted_movement_ids = {
        int(center["movement_id"])
        for center in accepted_centers
        if center.get("movement_id") is not None
    }
    movement_evidence = [
        {
            "movement_id": movement.get("movement_id"),
            "movement_type": (
                movement.get("movement_type")
                or movement.get("walk_type")
                or movement.get("type")
                or ""
            ),
            "is_closed": movement.get("is_closed"),
            "center_ids": list(movement.get("center_ids") or []),
        }
        for movement in movements
        if movement.get("movement_id") is not None
        and int(movement["movement_id"]) in accepted_movement_ids
    ]
    return {
        **base,
        "status": "READY",
        "reason": "",
        "basis": "official_l0_movement_center_inside_tail",
        "official_l0_center_count_inside_tail": len(accepted_centers),
        "centers": accepted_centers,
        "movements": movement_evidence,
    }


def project_active_l1_tail(
    *,
    bundle: Mapping[str, Any],
    as_of_root_l0_idx: int,
) -> dict[str, Any] | None:
    """Project only the classifier's suffix ``boundary_pending`` fragment."""
    levels = bundle.get("levels") or {}
    if not isinstance(levels, Mapping):
        return None
    l0 = sorted(_rows(levels.get("L0")), key=_idx)
    l1 = sorted(_rows(levels.get("L1")), key=_idx)
    if not l0 or not l1:
        return None
    confirmed_l1 = [
        row
        for row in l1
        if row.get("is_sure") is True
        and str(row.get("unit_type") or "").lower() != "boundary_pending"
        and _roots(row)
    ]
    if not confirmed_l1:
        return None
    last_l1 = max(confirmed_l1, key=lambda row: max(_roots(row)))
    last_confirmed_root = max(_roots(last_l1))
    pending = [
        dict(row)
        for row in (_l0_analysis_payload(bundle).get("final_boundary_pending_units") or [])
        if isinstance(row, Mapping)
        and str(row.get("unit_type") or "") == "boundary_pending"
        and str(row.get("boundary_pending_side") or "") in {"suffix", "both"}
    ]
    if len(pending) != 1:
        return None
    unit = pending[0]
    try:
        local_indices = [int(value) for value in (unit.get("segment_indices") or [])]
    except (TypeError, ValueError):
        return None
    l0_by_idx = {_idx(row): row for row in l0}
    atoms = [l0_by_idx[value] for value in local_indices if value in l0_by_idx]
    if not local_indices or len(atoms) != len(local_indices):
        return None
    atom_roots = [_roots(row) for row in atoms]
    if any(len(group) != 1 for group in atom_roots):
        return None
    roots = [group[0] for group in atom_roots]
    if (
        roots != list(range(roots[0], roots[-1] + 1))
        or roots[0] != last_confirmed_root + 1
        or roots[-1] > int(as_of_root_l0_idx)
    ):
        return None
    direction = _direction(unit)
    if direction not in {"up", "down"}:
        return None
    first, last = atoms[0], atoms[-1]
    if str(last_l1.get("t2") or "") != str(first.get("t1") or ""):
        return None
    if abs(_number(last_l1.get("p2")) - _number(first.get("p1"))) > 1e-10:
        return None
    lows = [
        min(_number(row.get("p1")), _number(row.get("p2")), _number(row.get("low")))
        if row.get("low") is not None
        else min(_number(row.get("p1")), _number(row.get("p2")))
        for row in atoms
    ]
    highs = [
        max(_number(row.get("p1")), _number(row.get("p2")), _number(row.get("high")))
        if row.get("high") is not None
        else max(_number(row.get("p1")), _number(row.get("p2")))
        for row in atoms
    ]
    frozen_identity = {
        "target_level": "L1",
        "start_after_root_l0_idx": last_confirmed_root,
        "start_time": str(first.get("t1") or ""),
        "start_price": format(_number(first.get("p1")), ".12g"),
        "direction": direction,
        "rules_revision": BSP_RULES_REVISION,
    }
    revision_identity = {
        **frozen_identity,
        "root_l0_segment_indices": roots,
        "end_time": str(last.get("t2") or ""),
        "end_price": format(_number(last.get("p2")), ".12g"),
    }
    return {
        "schema_version": "chan_bsp_prospective_tail_v1",
        "projection_layer": "prospective_tail",
        "tail_id": _stable_digest("tail", frozen_identity),
        "tail_revision": _stable_digest("tailrev", revision_identity),
        "target_level": "L1",
        "source_level": "L0",
        "direction": direction,
        "t1": str(first.get("t1") or ""),
        "t2": str(last.get("t2") or ""),
        "p1": round(_number(first.get("p1")), 8),
        "p2": round(_number(last.get("p2")), 8),
        "low": round(min(lows), 8),
        "high": round(max(highs), 8),
        "source_level_local_indices": local_indices,
        "root_l0_segment_indices": roots,
        "source_fingerprint": source_fingerprint(atoms),
        "last_confirmed_l1_segment_idx": _idx(last_l1),
        "last_confirmed_l1_root_l0_idx": last_confirmed_root,
        "as_of_root_l0_idx": int(as_of_root_l0_idx),
        "chan_movement_qualified": False,
        "chan_movement_qualification_reasons": [
            "official_l0_boundary_pending_is_not_a_complete_l1_movement",
            "prospective_tail_is_read_only_and_revocable",
        ],
        "official_structure_mutated": False,
    }


__all__ = [
    "evaluate_tail_l0_movement_watch_eligibility",
    "project_active_l1_tail",
]
