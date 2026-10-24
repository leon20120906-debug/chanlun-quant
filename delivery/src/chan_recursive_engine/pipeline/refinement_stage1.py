from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..analysis.complex_group_split_classifier import classify_complex_group_split
from ..analysis.complex_group_stage2 import L0TrendBlock, Stage2GroupResult
from .group_box_flow import GroupBoxFlowGroup, inspect_upgrade_review_groups
from .refinement_utils import _float, _independent_overlap_pair_count, _int


def _build_stage1_features(
    *,
    raw_group: Mapping[str, Any],
    review_item: Mapping[str, Any] | None,
) -> dict[str, Any]:
    centers = list((review_item or {}).get("overlap_centers") or [])
    independent_overlap_pair_count = _independent_overlap_pair_count(centers)
    return {
        "group_label": str(raw_group.get("label") or ""),
        "segment_count": _int(raw_group.get("segment_count")),
        "overlap_center_count": _int((review_item or {}).get("overlap_center_count"), len(centers)),
        "max_overlap_center_length": max([_int(item.get("segment_count")) for item in centers] or [0]),
        "full_overlap_chain_length": _int((review_item or {}).get("full_overlap_chain_length")),
        "independent_overlap_pair_count": int(independent_overlap_pair_count),
    }

def _default_stage1_prediction(raw_group: Mapping[str, Any], *, reason: str) -> dict[str, Any]:
    return {
        "group_label": str(raw_group.get("label") or ""),
        "predicted_decision": "no_split",
        "confidence": 1.0,
        "matched_rules": [],
        "features": {
            "segment_count": _int(raw_group.get("segment_count")),
            "overlap_center_count": 0,
            "max_overlap_center_length": 0,
            "full_overlap_chain_length": 0,
            "independent_overlap_pair_count": 0,
        },
        "detail_reason": reason,
    }

def _make_forced_stage2_result(
    *,
    base_result: Stage2GroupResult,
    blocks: Sequence[L0TrendBlock],
    method: str,
) -> Stage2GroupResult:
    flags = dict(base_result.stage2_flags)
    flags["clear_release_method"] = method
    tags = list(flags.get("tags") or [])
    tag = "RF" if str(method) == "recursive_force" else "AR"
    if tag not in tags:
        tags.append(tag)
    flags["tags"] = tags
    return Stage2GroupResult(
        group_label=base_result.group_label,
        stage1_decision=base_result.stage1_decision,
        stage2_case=base_result.stage2_case,
        stage2_flags=flags,
        start_seg_idx=base_result.start_seg_idx,
        end_seg_idx=base_result.end_seg_idx,
        segment_count=base_result.segment_count,
        overlap_center_count=base_result.overlap_center_count,
        blocks=tuple(blocks),
        completion_signals=(),
        remaining_open_block=False,
        centers=base_result.centers,
    )

def _summarize_group_complexity(
    *,
    groups: Sequence[Mapping[str, Any]],
    review_by_label: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    complex_groups: list[dict[str, Any]] = []
    simple_center_groups: list[dict[str, Any]] = []
    for raw_group in groups:
        label = str(raw_group.get("label") or "")
        review_item = review_by_label.get(label)
        if review_item is None:
            continue
        features = _build_stage1_features(raw_group=raw_group, review_item=review_item)
        prediction = classify_complex_group_split(features)
        row = {
            "label": label,
            "start_seg_idx": _int(raw_group.get("start_seg_idx")),
            "end_seg_idx": _int(raw_group.get("end_seg_idx")),
            "segment_count": _int(raw_group.get("segment_count")),
            "overlap_center_count": _int(review_item.get("overlap_center_count")),
            "matched_rules": list(prediction.get("matched_rules") or []),
            "features": dict(prediction.get("features") or {}),
        }
        if str(prediction.get("predicted_decision") or "") == "split":
            complex_groups.append(row)
        elif int(review_item.get("overlap_center_count") or 0) > 0:
            simple_center_groups.append(row)
    return complex_groups, simple_center_groups

def _review_index(upgrade_review: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("label") or "").strip(): dict(item)
        for item in list((upgrade_review or {}).get("review_candidates") or [])
        if str(item.get("label") or "").strip()
    }

def _build_upgrade_review_for_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> dict[str, Any]:
    flow_groups: list[GroupBoxFlowGroup] = []
    for raw_group in groups:
        segment_indices = [int(v) for v in list(raw_group.get("segment_indices") or []) if int(v) in seg_by_idx]
        if not segment_indices:
            continue
        direction = str(raw_group.get("direction") or "").strip().lower()
        if direction not in {"up", "down"}:
            first_seg = seg_by_idx.get(segment_indices[0]) or {}
            direction = _segment_direction(first_seg, "up")
        flow_group = GroupBoxFlowGroup(
            label=str(raw_group.get("label") or ""),
            direction=direction,
            segment_indices=segment_indices,
            source_labels=[str(v) for v in list(raw_group.get("source_labels") or [])],
            absorbed_singletons=[int(v) for v in list(raw_group.get("absorbed_singletons") or [])],
            same_level_type=str(raw_group.get("same_level_type") or ""),
            center_count=_int(raw_group.get("center_count")),
            center_ids=[int(v) for v in list(raw_group.get("center_ids") or [])],
            center_relations=[str(v) for v in list(raw_group.get("center_relations") or [])],
            classification_rule=str(raw_group.get("classification_rule") or ""),
            start_seg_idx=_int(raw_group.get("start_seg_idx")),
            end_seg_idx=_int(raw_group.get("end_seg_idx")),
            segment_count=_int(raw_group.get("segment_count")),
            price_low=_float(raw_group.get("price_low")),
            price_high=_float(raw_group.get("price_high")),
        ).finalize(seg_by_idx)
        flow_groups.append(flow_group)
    return inspect_upgrade_review_groups(
        flow_groups,
        seg_by_idx,
        min_segment_count=max(int(min_segment_count), 1),
    )

def _summarize_group_complexity_for_groups(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    upgrade_review = _build_upgrade_review_for_groups(
        groups=groups,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    return _summarize_group_complexity(
        groups=groups,
        review_by_label=_review_index(upgrade_review),
    )
