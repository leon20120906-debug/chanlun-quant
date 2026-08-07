"""Provenance-safe interval-nesting paths over official same-level segments."""
from __future__ import annotations

from typing import Any, Mapping, Sequence


def _level_number(level: str) -> int:
    text = str(level or "").strip().upper()
    if not text.startswith("L"):
        raise ValueError(f"invalid level: {level!r}")
    try:
        return int(text[1:])
    except ValueError as exc:
        raise ValueError(f"invalid level: {level!r}") from exc


def _segments_at(levels: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    payload = levels.get(level) or []
    if isinstance(payload, Mapping):
        payload = payload.get("segments") or []
    if not isinstance(payload, Sequence) or isinstance(payload, (str, bytes, bytearray)):
        return []
    return [dict(row) for row in payload if isinstance(row, Mapping)]


def _segment_idx(segment: Mapping[str, Any]) -> int:
    try:
        return int(segment.get("idx"))
    except (TypeError, ValueError) as exc:
        raise ValueError("segment is missing an integer idx") from exc


def _integer_indices(value: Any) -> list[int]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    result: list[int] = []
    for item in value:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result


def _root_indices(segment: Mapping[str, Any]) -> list[int]:
    return _integer_indices(segment.get("source_root_l0_segment_indices"))


def _direction(segment: Mapping[str, Any]) -> str:
    raw = str(segment.get("direction") or segment.get("dir") or "").strip().lower()
    return "up" if raw in {"up", "向上"} else "down" if raw in {"down", "向下"} else ""


def _roots_are_contiguous(indices: Sequence[int]) -> bool:
    unique = sorted(set(int(idx) for idx in indices))
    return bool(unique) and unique == list(range(unique[0], unique[-1] + 1))


def _path_step(
    *,
    level: str,
    segment: Mapping[str, Any],
    role: str,
    parent_level: str = "",
    parent_segment_idx: int | None = None,
) -> dict[str, Any]:
    step = {
        "level": level,
        "role": role,
        "segment_idx": _segment_idx(segment),
        "segment_name": str(segment.get("name") or ""),
        "direction": _direction(segment),
        "root_l0_segment_indices": _root_indices(segment),
        "sure_state": (
            "explicitly_confirmed"
            if segment.get("is_sure") is True
            else "explicitly_unconfirmed"
            if segment.get("is_sure") is False
            else "unspecified"
        ),
    }
    if parent_level:
        step["parent_level"] = parent_level
    if parent_segment_idx is not None:
        step["parent_segment_idx"] = int(parent_segment_idx)
    return step


def build_terminal_interval_nesting_path(
    *,
    levels: Mapping[str, Any],
    target_level: str,
    target_segment_idx: int,
    side: str,
    locator_level: str = "L0",
    as_of_root_l0_idx: int | None = None,
    input_snapshot_mode: str = "",
) -> dict[str, Any]:
    """Follow the terminal child leg from a target segment down to a locator.

    The target segment is the critical leg whose end a BSP detector wants to
    locate.  At every lower level, official ``source_level_local_indices``
    identifies the complete direct-child scope; the last direct child is the
    terminal leg used by interval nesting.  Root-L0 provenance is a hard
    containment check, not a timestamp heuristic.
    """
    target = str(target_level).upper()
    locator = str(locator_level).upper()
    target_no = _level_number(target)
    locator_no = _level_number(locator)
    if target_no <= locator_no:
        raise ValueError("target_level must be above locator_level")
    normalized_side = str(side or "").strip().lower()
    if normalized_side not in {"buy", "sell"}:
        raise ValueError("side must be buy or sell")

    target_segments = {_segment_idx(row): row for row in _segments_at(levels, target)}
    current = target_segments.get(int(target_segment_idx))
    if current is None:
        raise ValueError(f"target segment L{target_no}:{target_segment_idx} not found")

    snapshot_mode = str(input_snapshot_mode or "").strip().lower()
    accepted_snapshot_modes = {"prefix_recomputed", "current_live_snapshot"}
    l0_snapshot_roots = [
        idx
        for segment in _segments_at(levels, "L0")
        for idx in _root_indices(segment)
    ]
    snapshot_max_root = max(l0_snapshot_roots, default=None)
    snapshot_as_of_verified = (
        snapshot_mode in accepted_snapshot_modes
        and as_of_root_l0_idx is not None
        and snapshot_max_root is not None
        and int(snapshot_max_root) == int(as_of_root_l0_idx)
    )

    path = [_path_step(level=target, segment=current, role="target_critical_leg")]
    failure_level = ""
    cutoff_violation_level = ""
    if as_of_root_l0_idx is not None and any(idx > int(as_of_root_l0_idx) for idx in _root_indices(current)):
        cutoff_violation_level = target
    for child_no in range(target_no - 1, locator_no - 1, -1):
        if cutoff_violation_level:
            break
        child_level = f"L{child_no}"
        expected_indices = _integer_indices(current.get("source_level_local_indices"))
        parent_roots = set(_root_indices(current))
        child_by_idx = {_segment_idx(row): row for row in _segments_at(levels, child_level)}
        direct_children = [child_by_idx[idx] for idx in expected_indices if idx in child_by_idx]
        declared_source_level = str(current.get("source_level") or "").upper()
        complete = (
            bool(expected_indices)
            and len(direct_children) == len(expected_indices)
            and bool(parent_roots)
            and _roots_are_contiguous(parent_roots)
            and (not declared_source_level or declared_source_level == child_level)
        )
        child_root_union: set[int] = set()
        child_root_groups: list[list[int]] = []
        if complete:
            for child in direct_children:
                child_roots = _root_indices(child)
                if not child_roots or not set(child_roots).issubset(parent_roots) or not _roots_are_contiguous(child_roots):
                    complete = False
                    break
                if as_of_root_l0_idx is not None and any(idx > int(as_of_root_l0_idx) for idx in child_roots):
                    cutoff_violation_level = child_level
                    complete = False
                    break
                child_root_union.update(child_roots)
                child_root_groups.append(child_roots)
        if complete:
            non_overlapping = sum(len(set(group)) for group in child_root_groups) == len(child_root_union)
            monotonic = all(
                max(left) < min(right)
                for left, right in zip(child_root_groups, child_root_groups[1:])
            )
            complete = child_root_union == parent_roots and non_overlapping and monotonic
        if cutoff_violation_level:
            break
        if not complete:
            failure_level = child_level
            break

        terminal_child = direct_children[-1]
        path.append(
            _path_step(
                level=child_level,
                segment=terminal_child,
                role="terminal_child_leg",
                parent_level=f"L{child_no + 1}",
                parent_segment_idx=_segment_idx(current),
            )
        )
        current = terminal_child

    expected_direction = "down" if normalized_side == "buy" else "up"
    side_aligned = all(step["direction"] == expected_direction for step in path)
    unconfirmed_levels = [
        str(step["level"])
        for step in path
        if step["sure_state"] == "explicitly_unconfirmed"
    ]
    reached_locator = bool(path and path[-1]["level"] == locator)
    if as_of_root_l0_idx is None:
        status = "missing_as_of_cutoff"
    elif not snapshot_as_of_verified:
        status = "unverified_as_of_snapshot"
    elif cutoff_violation_level:
        status = "after_as_of_cutoff"
    elif failure_level or not reached_locator:
        status = "incomplete_provenance"
    elif unconfirmed_levels:
        status = "unconfirmed_structure"
    elif not side_aligned:
        status = "side_mismatch"
    else:
        status = "ready_for_confirmation"

    return {
        "schema_version": "chan_interval_nesting_terminal_path_v1",
        "target_level": target,
        "locator_level": locator,
        "side": normalized_side,
        "expected_terminal_direction": expected_direction,
        "status": status,
        "ready_for_confirmation": status == "ready_for_confirmation",
        "side_aligned": side_aligned,
        "failure_level": failure_level,
        "cutoff_violation_level": cutoff_violation_level,
        "as_of_root_l0_idx": as_of_root_l0_idx,
        "as_of_limited": as_of_root_l0_idx is not None,
        "input_snapshot_mode": snapshot_mode,
        "snapshot_max_root_l0_idx": snapshot_max_root,
        "snapshot_as_of_verified": snapshot_as_of_verified,
        "explicitly_unconfirmed_levels": unconfirmed_levels,
        "confirmation_path": path,
    }


__all__ = ["build_terminal_interval_nesting_path"]
