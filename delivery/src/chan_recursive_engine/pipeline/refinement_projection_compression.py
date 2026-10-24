from __future__ import annotations

from typing import Any, Mapping, Sequence

from .refinement_projections import (
    _merge_projection_same_direction_chain,
    _merge_projection_same_direction_pair,
)
from .refinement_stage1 import _summarize_group_complexity_for_groups
from .refinement_utils import _int, _same_direction_group_pair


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


def _compress_same_direction_projection_groups_fixpoint(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    if not ordered:
        return [], []
    events: list[dict[str, Any]] = []
    pass_index = 0
    changed = True
    while changed:
        pass_index += 1
        changed = False
        cursor = 0
        while cursor < len(ordered):
            run = [dict(ordered[cursor])]
            while cursor + len(run) < len(ordered):
                candidate = dict(ordered[cursor + len(run)])
                if not _same_direction_group_pair(left_group=run[-1], right_group=candidate):
                    break
                run.append(candidate)
            if len(run) == 1:
                cursor += 1
                continue
            baseline_complex_group_count = _complex_group_count_for_groups(
                groups=run,
                seg_by_idx=seg_by_idx,
                min_segment_count=min_segment_count,
            )
            merged = _merge_projection_same_direction_chain(
                groups=run,
                seg_by_idx=seg_by_idx,
            )
            merged_complex_group_count = _complex_group_count_for_groups(
                groups=[merged],
                seg_by_idx=seg_by_idx,
                min_segment_count=min_segment_count,
            )
            if merged_complex_group_count <= baseline_complex_group_count:
                ordered[cursor:cursor + len(run)] = [merged]
                changed = True
                events.append(
                    {
                        "pass_index": int(pass_index),
                        "label": str(merged.get("label") or ""),
                        "direction": str(merged.get("direction") or ""),
                        "start_seg_idx": _int(merged.get("start_seg_idx")),
                        "end_seg_idx": _int(merged.get("end_seg_idx")),
                        "merged_group_count": int(merged.get("resolved_same_direction_chain_group_count") or len(run)),
                        "merged_labels": list(merged.get("resolved_same_direction_chain_labels") or []),
                        "source_labels": [str(v) for v in list(merged.get("source_labels") or [])],
                        "baseline_complex_group_count": int(baseline_complex_group_count),
                        "merged_complex_group_count": int(merged_complex_group_count),
                    }
                )
                if cursor > 0:
                    cursor -= 1
                continue
            local_merged = False
            local_cursor = cursor
            while local_cursor < cursor + len(run) - 1:
                left_group = dict(ordered[local_cursor])
                right_group = dict(ordered[local_cursor + 1])
                baseline_complex_group_count = _complex_group_count_for_groups(
                    groups=[left_group, right_group],
                    seg_by_idx=seg_by_idx,
                    min_segment_count=min_segment_count,
                )
                merged = _merge_projection_same_direction_pair(
                    left_group=left_group,
                    right_group=right_group,
                    seg_by_idx=seg_by_idx,
                )
                merged_complex_group_count = _complex_group_count_for_groups(
                    groups=[merged],
                    seg_by_idx=seg_by_idx,
                    min_segment_count=min_segment_count,
                )
                if merged_complex_group_count <= baseline_complex_group_count:
                    ordered[local_cursor:local_cursor + 2] = [merged]
                    changed = True
                    local_merged = True
                    events.append(
                        {
                            "pass_index": int(pass_index),
                            "label": str(merged.get("label") or ""),
                            "direction": str(merged.get("direction") or ""),
                            "start_seg_idx": _int(merged.get("start_seg_idx")),
                            "end_seg_idx": _int(merged.get("end_seg_idx")),
                            "merged_group_count": int(merged.get("resolved_same_direction_chain_group_count") or 2),
                            "merged_labels": list(merged.get("resolved_same_direction_chain_labels") or []),
                            "source_labels": [str(v) for v in list(merged.get("source_labels") or [])],
                            "baseline_complex_group_count": int(baseline_complex_group_count),
                            "merged_complex_group_count": int(merged_complex_group_count),
                        }
                    )
                    cursor = max(local_cursor - 1, 0)
                    break
                local_cursor += 1
            if local_merged:
                continue
            cursor += len(run)
    return ordered, events


