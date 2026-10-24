from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..analysis.complex_group_split_classifier import classify_complex_group_split
from .refinement_overlap_repair import (
    _build_same_direction_overlap_repair_group,
    _select_same_direction_overlap_repair_boundaries,
)
from .refinement_projections import _merge_projection_same_direction_chain
from .refinement_stage1 import (
    _build_stage1_features,
    _build_upgrade_review_for_groups,
    _summarize_group_complexity_for_groups,
)
from .refinement_utils import (
    _direction_sequence_is_valid,
    _int,
    _opposite_direction,
    _projection_chain_label_base,
    _projection_chain_labels,
    _same_direction_group_pair,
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


def _repair_same_direction_overlap_chain(
    *,
    chain_groups: Sequence[Mapping[str, Any]],
    previous_group: Mapping[str, Any] | None,
    next_group: Mapping[str, Any] | None,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    repair_scope: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    chain = [dict(item) for item in chain_groups]
    if len(chain) < 2:
        return None
    direction = str(chain[0].get("direction") or "").strip().lower()
    if direction not in {"up", "down"}:
        return None
    for left_group, right_group in zip(chain, chain[1:]):
        if not _same_direction_group_pair(left_group=left_group, right_group=right_group):
            return None

    baseline_complex_group_count = _complex_group_count_for_groups(
        groups=chain,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    merged = _merge_projection_same_direction_chain(
        groups=chain,
        seg_by_idx=seg_by_idx,
    )
    merged_complex_group_count = _complex_group_count_for_groups(
        groups=[merged],
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    merged_review = _build_upgrade_review_for_groups(
        groups=[merged],
        seg_by_idx=seg_by_idx,
        min_segment_count=max(1, int(min_segment_count)),
    )
    review_item = next(iter(merged_review.get("review_candidates") or []), None)
    if review_item is None:
        return None
    features = _build_stage1_features(raw_group=merged, review_item=review_item)
    prediction = classify_complex_group_split(features)
    matched_rule_ids = {
        str(item.get("rule_id") or "")
        for item in list(prediction.get("matched_rules") or [])
    }
    if str(prediction.get("predicted_decision") or "") != "split":
        return None
    repairable_rules = {"S1_large_expanded_center", "S2_any_two_center_overlap"}
    if not (matched_rule_ids & repairable_rules):
        return None

    boundaries = _select_same_direction_overlap_repair_boundaries(
        direction=direction,
        merged_group=merged,
        centers=list(review_item.get("overlap_centers") or []),
        matched_rule_ids=matched_rule_ids,
        seg_by_idx=seg_by_idx,
    )
    if boundaries is None:
        return None

    start_seg_idx = _int(merged.get("start_seg_idx"))
    end_seg_idx = _int(merged.get("end_seg_idx"))
    first_boundary = int(boundaries["first_boundary"])
    second_boundary = int(boundaries["second_boundary"])
    parent_labels: list[str] = []
    for group in chain:
        parent_labels.extend(_projection_chain_labels(group))
    label_base = _projection_chain_label_base(merged)
    specs = [
        (start_seg_idx, first_boundary, direction, "entry"),
        (first_boundary + 1, second_boundary, _opposite_direction(direction), "counter_swing"),
        (second_boundary + 1, end_seg_idx, direction, "exit"),
    ]
    repaired_groups: list[dict[str, Any]] = []
    for part_index, (part_start, part_end, part_direction, role) in enumerate(specs, start=1):
        repaired = _build_same_direction_overlap_repair_group(
            base_group=merged,
            label=f"{label_base}_SDR_{start_seg_idx}_{end_seg_idx}_P{part_index}",
            direction=part_direction,
            start_seg_idx=part_start,
            end_seg_idx=part_end,
            seg_by_idx=seg_by_idx,
            parent_labels=parent_labels,
            role=role,
        )
        if repaired is None:
            return None
        repaired_groups.append(repaired)

    if not _direction_sequence_is_valid(groups=repaired_groups):
        return None
    if previous_group is not None and not _direction_sequence_is_valid(groups=[previous_group, *repaired_groups]):
        return None
    if next_group is not None and not _direction_sequence_is_valid(groups=[*repaired_groups, next_group]):
        return None

    repair_complex_group_count = _complex_group_count_for_groups(
        groups=repaired_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    complex_budget_count = baseline_complex_group_count
    if repair_complex_group_count > complex_budget_count:
        return None

    event = {
        "left_label": str(chain[0].get("label") or ""),
        "right_label": str(chain[-1].get("label") or ""),
        "run_labels": [str(item.get("label") or "") for item in chain],
        "run_group_count": int(len(chain)),
        "direction": str(direction),
        "merged_label": str(merged.get("label") or ""),
        "merged_start_seg_idx": int(start_seg_idx),
        "merged_end_seg_idx": int(end_seg_idx),
        "repaired_labels": [str(item.get("label") or "") for item in repaired_groups],
        "repaired_ranges": [
            [_int(item.get("start_seg_idx")), _int(item.get("end_seg_idx"))]
            for item in repaired_groups
        ],
        "repaired_directions": [str(item.get("direction") or "") for item in repaired_groups],
        "first_boundary": int(first_boundary),
        "second_boundary": int(second_boundary),
        "first_anchor": dict(boundaries.get("first_anchor") or {}),
        "second_anchor": dict(boundaries.get("second_anchor") or {}),
        "center_selection_rule": str(boundaries.get("center_selection_rule") or ""),
        "selected_centers": list(boundaries.get("selected_centers") or []),
        "center_span": list(boundaries.get("center_span") or []),
        "anchor_gain": float(boundaries.get("anchor_gain") or 0.0),
        "matched_rules": list(prediction.get("matched_rules") or []),
        "features": dict(prediction.get("features") or {}),
        "baseline_complex_group_count": int(baseline_complex_group_count),
        "merged_complex_group_count": int(merged_complex_group_count),
        "repair_complex_group_count": int(repair_complex_group_count),
        "complex_budget_count": int(complex_budget_count),
        "repair_scope": str(repair_scope),
    }
    return repaired_groups, event

def _repair_same_direction_overlap_pair(
    *,
    left_group: Mapping[str, Any],
    right_group: Mapping[str, Any],
    previous_group: Mapping[str, Any] | None,
    next_group: Mapping[str, Any] | None,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    return _repair_same_direction_overlap_chain(
        chain_groups=[left_group, right_group],
        previous_group=previous_group,
        next_group=next_group,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        repair_scope="same_direction_pair",
    )

def _repair_same_direction_overlap_run(
    *,
    run_groups: Sequence[Mapping[str, Any]],
    previous_group: Mapping[str, Any] | None,
    next_group: Mapping[str, Any] | None,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    return _repair_same_direction_overlap_chain(
        chain_groups=run_groups,
        previous_group=previous_group,
        next_group=next_group,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
        repair_scope="same_direction_run",
    )

def _repair_same_direction_overlap_projection_groups_fixpoint(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    events: list[dict[str, Any]] = []
    changed = True
    pass_index = 0
    while changed:
        pass_index += 1
        changed = False
        cursor = 0
        while cursor < len(ordered) - 1:
            run = [dict(ordered[cursor])]
            while cursor + len(run) < len(ordered):
                candidate = dict(ordered[cursor + len(run)])
                if not _same_direction_group_pair(left_group=run[-1], right_group=candidate):
                    break
                run.append(candidate)
            if len(run) >= 2:
                repaired_run = _repair_same_direction_overlap_run(
                    run_groups=run,
                    previous_group=ordered[cursor - 1] if cursor > 0 else None,
                    next_group=ordered[cursor + len(run)] if cursor + len(run) < len(ordered) else None,
                    seg_by_idx=seg_by_idx,
                    min_segment_count=min_segment_count,
                )
                if repaired_run is not None:
                    repaired_groups, event = repaired_run
                    event["pass_index"] = int(pass_index)
                    ordered[cursor:cursor + len(run)] = repaired_groups
                    events.append(event)
                    changed = True
                    cursor = max(cursor - 1, 0)
                    continue
                if len(run) > 2:
                    cursor += len(run)
                    continue
            repaired = _repair_same_direction_overlap_pair(
                left_group=ordered[cursor],
                right_group=ordered[cursor + 1],
                previous_group=ordered[cursor - 1] if cursor > 0 else None,
                next_group=ordered[cursor + 2] if cursor + 2 < len(ordered) else None,
                seg_by_idx=seg_by_idx,
                min_segment_count=min_segment_count,
            )
            if repaired is None:
                cursor += 1
                continue
            repaired_groups, event = repaired
            event["pass_index"] = int(pass_index)
            ordered[cursor:cursor + 2] = repaired_groups
            events.append(event)
            changed = True
            cursor = max(cursor - 1, 0)
        if pass_index >= 10:
            break
    return ordered, events

def _apply_projection_overlap_repair_with_complex_guard(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    baseline_groups = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    baseline_complex_group_count = _complex_group_count_for_groups(
        groups=baseline_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    repaired_groups, events = _repair_same_direction_overlap_projection_groups_fixpoint(
        groups=baseline_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    repaired_complex_group_count = _complex_group_count_for_groups(
        groups=repaired_groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    guard = {
        "baseline_complex_group_count": int(baseline_complex_group_count),
        "repaired_complex_group_count": int(repaired_complex_group_count),
        "reverted_due_to_complex_reintroduced": False,
        "reverted_event_count": 0,
        "reverted_events": [],
    }
    if int(repaired_complex_group_count) > int(baseline_complex_group_count):
        guard["reverted_due_to_complex_reintroduced"] = True
        guard["reverted_event_count"] = int(len(events))
        guard["reverted_events"] = events
        return baseline_groups, [], guard
    return repaired_groups, events, guard
