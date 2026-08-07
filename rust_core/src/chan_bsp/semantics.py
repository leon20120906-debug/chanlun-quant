"""Explicit boundary between engineering segments and original-text movement semantics."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .movement_qualification import qualify_official_leg


def _leg_status(
    role: str,
    leg: Mapping[str, Any],
    *,
    movement_proxy_qualification: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    reasons: list[str] = []
    if leg.get("chan_movement_qualified") is not True:
        reasons.append("explicit_chan_movement_qualification_missing")
    if (
        leg.get("source_is_ggdd_single_segment_turn") is True
        or leg.get("ggdd_single_segment_turn") is True
        or leg.get("source_is_single_segment_turn") is True
        or leg.get("single_segment_turn") is True
    ):
        reasons.append("single_segment_turn_engineering_exception")
    if str(leg.get("unit_type") or "").lower() == "boundary_pending":
        reasons.append("boundary_pending_is_not_complete")
    roots = leg.get("source_root_l0_segment_indices") or []
    if not isinstance(roots, Sequence) or isinstance(roots, (str, bytes, bytearray)) or not roots:
        reasons.append("root_provenance_missing")
    row = {
        "role": str(role),
        "chan_movement_qualified": not reasons,
        "chan_movement_qualification_reasons": reasons,
    }
    if movement_proxy_qualification is not None:
        proxy = dict(movement_proxy_qualification)
        row["official_movement_proxy_qualified"] = (
            proxy.get("status") == "QUALIFIED_PROXY"
        )
        row["movement_proxy_qualification"] = proxy
    return row


def engineering_semantic_mapping(
    legs: Sequence[tuple[str, Mapping[str, Any]]],
    *,
    target_level: str = "",
    levels: Mapping[str, Any] | None = None,
    centers_by_level: Mapping[str, Any] | None = None,
    as_of_root_l0_idx: int | None = None,
) -> dict[str, Any]:
    """Never overclaim original-text interval-nesting equivalence.

    Even if a target-level leg later passes an explicit movement qualification,
    the repository has not proved that one official L0 atom is an original-text
    complete sub-level movement.  Therefore the overall status remains
    ``engineering_only`` until a separately versioned semantic audit exists.
    """
    proxy_context_ready = bool(
        target_level
        and isinstance(levels, Mapping)
        and isinstance(centers_by_level, Mapping)
        and as_of_root_l0_idx is not None
    )
    leg_rows = [
        _leg_status(
            role,
            leg,
            movement_proxy_qualification=(
                qualify_official_leg(
                    leg,
                    target_level=target_level,
                    levels=levels or {},
                    centers_by_level=centers_by_level or {},
                    as_of_root_l0_idx=int(as_of_root_l0_idx),
                )
                if proxy_context_ready
                else None
            ),
        )
        for role, leg in legs
    ]
    proxy_rows = [
        row for row in leg_rows if "official_movement_proxy_qualified" in row
    ]
    return {
        "schema_version": "chan_bsp_semantic_mapping_v1",
        "status": "engineering_only",
        "claims_original_text_equivalence": False,
        "target_legs_all_explicitly_qualified": bool(leg_rows)
        and all(row["chan_movement_qualified"] for row in leg_rows),
        "target_legs_all_official_proxy_qualified": bool(proxy_rows)
        and len(proxy_rows) == len(leg_rows)
        and all(row["official_movement_proxy_qualified"] for row in proxy_rows),
        "interval_nesting_evidence": "engineering_positioning_evidence",
        "reason": "official_segments_are_contract_valid_but_not_proven_equivalent_to_complete_original_text_movements",
        "legs": leg_rows,
    }


__all__ = ["engineering_semantic_mapping"]
