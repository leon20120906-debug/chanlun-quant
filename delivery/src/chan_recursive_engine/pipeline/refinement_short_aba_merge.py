from __future__ import annotations

from typing import Any, Mapping, Sequence

from .refinement_projections import _rebuild_group_for_range
from .refinement_stage1 import _summarize_group_complexity_for_groups
from .refinement_utils import (
    _has_directional_extreme_extension,
    _int,
    _is_expanded_singleton_rebalance_group,
    _net_displacement_direction_for_indices,
    _projection_chain_label_base,
)


def _complex_group_count_for_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> int:
    complex_groups, _ = _summarize_group_complexity_for_groups(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    return int(len(complex_groups))


def _merge_short_three_segment_aba_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    normalize_merged_direction_to_net_displacement: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    merged_groups: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    cursor = 0
    while cursor < len(ordered):
        if cursor + 2 >= len(ordered):
            merged_groups.append(dict(ordered[cursor]))
            cursor += 1
            continue

        first = dict(ordered[cursor])
        middle = dict(ordered[cursor + 1])
        third = dict(ordered[cursor + 2])
        first_dir = str(first.get("direction") or "").strip().lower()
        middle_dir = str(middle.get("direction") or "").strip().lower()
        third_dir = str(third.get("direction") or "").strip().lower()
        first_count = _int(first.get("segment_count"))
        middle_count = _int(middle.get("segment_count"))
        third_count = _int(third.get("segment_count"))

        if any(_is_expanded_singleton_rebalance_group(group) for group in (first, middle, third)):
            merged_groups.append(first)
            cursor += 1
            continue

        is_aba_three_segment_window = (
            first_count == 3
            and middle_count == 3
            and third_count == 3
            and first_dir in {"up", "down"}
            and first_dir == third_dir
            and middle_dir in {"up", "down"}
            and middle_dir != first_dir
            and _int(first.get("end_seg_idx")) + 1 == _int(middle.get("start_seg_idx"))
            and _int(middle.get("end_seg_idx")) + 1 == _int(third.get("start_seg_idx"))
        )
        if not is_aba_three_segment_window:
            merged_groups.append(first)
            cursor += 1
            continue

        if not _has_directional_extreme_extension(
            left_group=first,
            right_group=third,
            seg_by_idx=seg_by_idx,
            direction=first_dir,
        ):
            merged_groups.append(first)
            cursor += 1
            continue

        merged = _rebuild_group_for_range(
            base_group=first,
            start_seg_idx=_int(first.get("start_seg_idx")),
            end_seg_idx=_int(third.get("end_seg_idx")),
            seg_by_idx=seg_by_idx,
        )
        if merged is None:
            merged_groups.append(first)
            cursor += 1
            continue

        if bool(normalize_merged_direction_to_net_displacement):
            merged["direction"] = _net_displacement_direction_for_indices(
                seg_by_idx=seg_by_idx,
                segment_indices=[int(v) for v in list(merged.get("segment_indices") or [])],
                fallback=first_dir,
            )
        merged["label"] = (
            f"{_projection_chain_label_base(first)}"
            f"_SC_{_int(merged.get('start_seg_idx'))}_{_int(merged.get('end_seg_idx'))}"
        )
        merged_labels = [str(item.get("label") or "") for item in (first, middle, third)]
        merged["source_labels"] = list(
            dict.fromkeys(
                [
                    *[str(v) for v in list(first.get("source_labels") or [])],
                    *[str(v) for v in list(middle.get("source_labels") or [])],
                    *[str(v) for v in list(third.get("source_labels") or [])],
                ]
            )
        )
        merged["absorbed_singletons"] = sorted(
            set(
                [
                    *[int(v) for v in list(first.get("absorbed_singletons") or [])],
                    *[int(v) for v in list(middle.get("absorbed_singletons") or [])],
                    *[int(v) for v in list(third.get("absorbed_singletons") or [])],
                ]
            )
        )
        merged["stage2_completion_reason"] = "post_merge_short_aba_three_segment_groups"
        merged["post_merge_short_aba_three_segment_groups"] = True
        merged["merged_short_aba_group_count"] = 3
        merged["merged_short_aba_group_labels"] = merged_labels

        if _complex_group_count_for_groups(
            groups=[merged],
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
        ) > 0:
            merged_groups.append(first)
            cursor += 1
            continue

        merged_groups.append(merged)
        events.append(
            {
                "label": str(merged.get("label") or ""),
                "direction": str(merged.get("direction") or ""),
                "start_seg_idx": _int(merged.get("start_seg_idx")),
                "end_seg_idx": _int(merged.get("end_seg_idx")),
                "segment_count": _int(merged.get("segment_count")),
                "merged_group_labels": merged_labels,
                "rule": "short_3_3_3_aba_directional_extreme_without_complex_center",
            }
        )
        cursor += 3
    return merged_groups, events


