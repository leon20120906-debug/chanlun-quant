from __future__ import annotations

from typing import Any, Mapping


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def is_terminal_candidate_l2_item(
    item: Mapping[str, Any],
    *,
    is_last_item: bool,
    min_source_l1_count: int = 3,
) -> bool:
    if not bool(is_last_item):
        return False
    if bool(item.get("l2_candidate")) or str(item.get("l2_status") or "").strip().lower() == "candidate":
        return True
    if "is_sure" in item and not bool(item.get("is_sure")):
        return True
    if "source_group_segment_count" in item:
        return _as_int(item.get("source_group_segment_count")) < int(min_source_l1_count)
    return False


def is_terminal_candidate_l2_mapping(
    mapping: Mapping[str, Any],
    *,
    is_last_mapping: bool,
    min_source_l1_count: int = 3,
) -> bool:
    geometry = dict(mapping.get("target_geometry") or {})
    flattened = {
        **dict(mapping),
        "is_sure": geometry.get("is_sure", mapping.get("is_sure")),
    }
    return is_terminal_candidate_l2_item(
        flattened,
        is_last_item=bool(is_last_mapping),
        min_source_l1_count=int(min_source_l1_count),
    )
