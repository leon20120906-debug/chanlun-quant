"""Neutral confirmation predicates shared by repair and recursive projection.

This module intentionally has no dependency on either the L0 classifier or
the recursive pipeline.  It captures only the formal projector's lifecycle
contract for one same-level walk.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence


def source_is_sure(source: Mapping[str, Any]) -> bool:
    """Return source confirmation with a strict, non-materialized default.

    Historical source rows omitted ``is_sure`` when they were confirmed.  The
    omission therefore means ``True``.  An explicitly supplied value must be
    a real boolean so values such as ``None`` or ``1`` cannot silently acquire
    confirmation semantics.
    """
    if "is_sure" not in source:
        return True
    value = source.get("is_sure")
    if not isinstance(value, bool):
        raise ValueError(
            f"source_is_sure_must_be_bool:{source.get('idx')}:{value!r}"
        )
    return value


def assess_formal_walk_confirmation(
    walk: Mapping[str, Any],
    source_rows: Sequence[Mapping[str, Any]],
    *,
    direct_suffix_pending: bool = False,
) -> dict[str, Any]:
    """Return the shared formal confirmation facts for one walk.

    Source atoms use the strict shared predicate: an omitted field means
    confirmed, explicit booleans retain their value, and other explicit values
    are rejected.  A walk which names an atom absent from the supplied source
    snapshot is not formally confirmable.  Unit-level lifecycle flags remain
    outside this shared eligibility predicate.  Edge semantics are supplied
    by ``direct_suffix_pending`` from the caller's current snapshot.
    """
    source_indices = [
        int(row.get("idx"))
        for row in source_rows
        if isinstance(row, Mapping) and row.get("idx") is not None
    ]
    expected_indices = [int(value) for value in walk.get("segment_indices") or []]
    source_index_set = set(source_indices)
    missing_indices = [value for value in expected_indices if value not in source_index_set]
    unconfirmed_indices = [
        int(row.get("idx"))
        for row in source_rows
        if row.get("idx") is not None and not source_is_sure(row)
    ]
    source_atoms_all_confirmed = not unconfirmed_indices

    first = source_rows[0] if source_rows else None
    last = source_rows[-1] if source_rows else None
    geometry_direction = ""
    if first is not None and last is not None:
        geometry_direction = (
            "up" if float(last.get("p2", 0.0)) >= float(first.get("p1", 0.0)) else "down"
        )
    declared_direction = str(walk.get("direction") or "")
    direction_matches_geometry = bool(
        declared_direction
        and geometry_direction
        and declared_direction == geometry_direction
    )
    not_blocked = not bool(walk.get("recursive_projection_blocked"))
    confirmed = bool(
        str(walk.get("unit_type") or "") == "walk"
        and not_blocked
        and source_atoms_all_confirmed
        and not missing_indices
        and direction_matches_geometry
        and not bool(direct_suffix_pending)
    )
    return {
        "confirmed": confirmed,
        "not_blocked": not_blocked,
        "source_atoms_all_confirmed": source_atoms_all_confirmed,
        "source_atom_unconfirmed_indices": unconfirmed_indices,
        "source_atom_missing_indices": missing_indices,
        "geometry_direction": geometry_direction,
        "declared_direction": declared_direction,
        "direction_matches_geometry": direction_matches_geometry,
        "direct_suffix_pending": bool(direct_suffix_pending),
    }


def confirmed_reverse_successor(
    walk: Mapping[str, Any], pending: Mapping[str, Any] | None,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> bool:
    """A confirmed next atom can finish its predecessor while its own walk forms.

    This only supplies the boundary evidence. Callers independently validate the
    complete predecessor's roles, prices, source confirmation and hard rules.
    """
    if not pending or pending.get("unit_type") != "boundary_pending":
        return False
    next_idx = int(walk.get("end_seg_idx", -1)) + 1
    if next_idx != int(pending.get("start_seg_idx", -1)):
        return False
    successor = segment_by_idx.get(next_idx)
    if not successor or not source_is_sure(successor):
        return False
    direction = "up" if float(successor["p2"]) > float(successor["p1"]) else "down"
    return direction != str(walk.get("direction") or "")


def physical_suffix_pending_chain(
    units: Sequence[Mapping[str, Any]],
    *,
    max_input_idx: int,
) -> tuple[list[dict[str, Any]], int | None]:
    """Return the contiguous pending chain ending at the physical input tail.

    This is intentionally neutral so the recursive projector and L0 repair
    guard cannot drift into different definitions of a provisional suffix.
    """
    pending_by_end = {
        int(row.get("end_seg_idx", -1)): dict(row)
        for row in units
        if str(row.get("unit_type") or "") == "boundary_pending"
        and int(row.get("end_seg_idx", -1)) <= int(max_input_idx)
    }
    chain: list[dict[str, Any]] = []
    cursor = int(max_input_idx)
    while cursor in pending_by_end:
        row = pending_by_end[cursor]
        chain.append(row)
        cursor = int(row.get("start_seg_idx", cursor)) - 1
    if not chain:
        return [], None
    chain.reverse()
    return chain, int(cursor + 1)


__all__ = [
    "assess_formal_walk_confirmation",
    "physical_suffix_pending_chain",
    "confirmed_reverse_successor",
    "source_is_sure",
]
