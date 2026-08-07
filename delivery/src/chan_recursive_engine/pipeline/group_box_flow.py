from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Mapping

from .same_level_group_parser import detect_distinct_centers


def _segment_price_range(seg_by_idx: Mapping[int, Mapping[str, Any]], indices: list[int]) -> tuple[float, float]:
    ordered = [int(idx) for idx in indices if int(idx) in seg_by_idx]
    if not ordered:
        raise ValueError("segment indices are empty")
    low = min(float(seg_by_idx[idx]["low"]) for idx in ordered)
    high = max(float(seg_by_idx[idx]["high"]) for idx in ordered)
    return float(low), float(high)


def _center_core_indices(center: Mapping[str, Any]) -> tuple[int, ...]:
    raw = list(center.get("core_segment_indices") or [])
    if raw:
        return tuple(int(item) for item in raw)
    start_seg_idx = int(center.get("core_start_seg_idx") or center.get("start_seg_idx") or 0)
    end_seg_idx = int(center.get("core_end_seg_idx") or center.get("end_seg_idx") or start_seg_idx)
    return tuple(range(start_seg_idx, end_seg_idx + 1))


def _center_segment_indices(center: Mapping[str, Any]) -> tuple[int, ...]:
    raw = list(center.get("segment_indices") or center.get("evolution_segment_indices") or [])
    if raw:
        return tuple(int(item) for item in raw)
    return _center_core_indices(center)


def _centers_can_form_overlap_chain(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return set(_center_segment_indices(left)).isdisjoint(_center_segment_indices(right))


def _compute_full_overlap_chain_length(centers: list[Mapping[str, Any]]) -> tuple[int, list[float]]:
    full_overlap_chain_length = 1 if centers else 0
    running_chain_length = 1 if centers else 0
    adjacent_overlap_widths: list[float] = []
    for left, right in zip(centers, centers[1:]):
        if not _centers_can_form_overlap_chain(left, right):
            adjacent_overlap_widths.append(0.0)
            running_chain_length = 1
            continue
        overlap_low = max(float(left["full_low"]), float(right["full_low"]))
        overlap_high = min(float(left["full_high"]), float(right["full_high"]))
        overlap_width = max(0.0, overlap_high - overlap_low)
        adjacent_overlap_widths.append(overlap_width)
        if overlap_width > 0:
            running_chain_length += 1
            full_overlap_chain_length = max(full_overlap_chain_length, running_chain_length)
        else:
            running_chain_length = 1
    return full_overlap_chain_length, adjacent_overlap_widths


def _detect_overlap_centers(
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    indices: list[int],
    *,
    anchor_direction: str | None = None,
) -> list[dict[str, Any]]:
    ordered = [seg_by_idx[int(idx)] for idx in sorted({int(idx) for idx in indices}) if int(idx) in seg_by_idx]
    if not ordered:
        return []
    normalized_anchor = str(anchor_direction or "").lower().strip()
    if normalized_anchor not in {"up", "down"}:
        normalized_anchor = None
    return detect_distinct_centers(ordered, anchor_direction=normalized_anchor)


def inspect_upgrade_review_groups(
    groups: list["GroupBoxFlowGroup"],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    *,
    min_segment_count: int,
) -> dict[str, Any]:
    review_candidates: list[dict[str, Any]] = []
    overlap_groups: list[dict[str, Any]] = []

    for group in groups:
        finalized = group.clone().finalize(seg_by_idx)
        if int(finalized.segment_count) < int(min_segment_count):
            continue
        overlap_centers = _detect_overlap_centers(seg_by_idx, finalized.segment_indices, anchor_direction=finalized.direction)
        full_overlap_chain_length, adjacent_overlap_widths = _compute_full_overlap_chain_length(overlap_centers)
        candidate = finalized.to_dict()
        candidate.update(
            {
                "review_min_segment_count": int(min_segment_count),
                "overlap_center_count": int(len(overlap_centers)),
                "has_price_overlap_center": bool(overlap_centers),
                "requires_next_split_review": bool(overlap_centers),
                "overlap_centers": overlap_centers,
                "full_overlap_chain_length": int(full_overlap_chain_length),
                "adjacent_full_overlap_widths": adjacent_overlap_widths,
            }
        )
        review_candidates.append(candidate)
        if overlap_centers:
            overlap_groups.append(candidate)

    return {
        "review_min_segment_count": int(min_segment_count),
        "review_candidate_group_count": int(len(review_candidates)),
        "overlap_center_group_count": int(len(overlap_groups)),
        "review_candidates": review_candidates,
        "overlap_center_groups": overlap_groups,
    }


@dataclass
class GroupBoxFlowGroup:
    label: str
    direction: str
    segment_indices: list[int]
    source_labels: list[str] = field(default_factory=list)
    absorbed_singletons: list[int] = field(default_factory=list)
    same_level_type: str = ""
    center_count: int = 0
    center_ids: list[int] = field(default_factory=list)
    center_relations: list[str] = field(default_factory=list)
    classification_rule: str = ""
    start_seg_idx: int = 0
    end_seg_idx: int = 0
    segment_count: int = 0
    price_low: float = 0.0
    price_high: float = 0.0
    keep_singleton: bool = False

    def clone(self) -> "GroupBoxFlowGroup":
        return GroupBoxFlowGroup(
            label=self.label,
            direction=self.direction,
            segment_indices=list(self.segment_indices),
            source_labels=list(self.source_labels),
            absorbed_singletons=list(self.absorbed_singletons),
            same_level_type=str(self.same_level_type),
            center_count=int(self.center_count),
            center_ids=list(self.center_ids),
            center_relations=list(self.center_relations),
            classification_rule=str(self.classification_rule),
            start_seg_idx=int(self.start_seg_idx),
            end_seg_idx=int(self.end_seg_idx),
            segment_count=int(self.segment_count),
            price_low=float(self.price_low),
            price_high=float(self.price_high),
            keep_singleton=bool(self.keep_singleton),
        )

    def finalize(self, seg_by_idx: Mapping[int, Mapping[str, Any]]) -> "GroupBoxFlowGroup":
        uniq = sorted({int(v) for v in self.segment_indices if int(v) in seg_by_idx})
        if not uniq:
            raise ValueError(f"group {self.label} has no usable segment indices")
        price_low, price_high = _segment_price_range(seg_by_idx, uniq)
        self.segment_indices = uniq
        self.start_seg_idx = int(uniq[0])
        self.end_seg_idx = int(uniq[-1])
        self.segment_count = int(len(uniq))
        self.price_low = float(price_low)
        self.price_high = float(price_high)
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "direction": self.direction,
            "segment_indices": list(self.segment_indices),
            "source_labels": list(self.source_labels),
            "absorbed_singletons": list(self.absorbed_singletons),
            "same_level_type": str(self.same_level_type),
            "center_count": int(self.center_count),
            "center_ids": list(self.center_ids),
            "center_relations": list(self.center_relations),
            "classification_rule": str(self.classification_rule),
            "start_seg_idx": int(self.start_seg_idx),
            "end_seg_idx": int(self.end_seg_idx),
            "segment_count": int(self.segment_count),
            "price_low": float(self.price_low),
            "price_high": float(self.price_high),
            "keep_singleton": bool(self.keep_singleton),
        }


def build_initial_groups(
    render_marks: list[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[GroupBoxFlowGroup]:
    groups: list[GroupBoxFlowGroup] = []
    for pos, mark in enumerate(render_marks):
        segs = [int(v) for v in (mark.get("segment_indices") or []) if int(v) in seg_by_idx]
        if not segs:
            continue
        label = str(mark.get("label") or f"G{pos + 1}")
        direction = str(mark.get("direction") or mark.get("left_direction") or "").lower().strip()
        if direction not in {"up", "down"}:
            direction = "up"
        groups.append(
            GroupBoxFlowGroup(
                label=label,
                direction=direction,
                segment_indices=segs,
                source_labels=[str(v) for v in list(mark.get("source_labels") or [label])],
                same_level_type=str(mark.get("same_level_type") or ""),
                center_count=int(mark.get("center_count") or 0),
                center_ids=[int(v) for v in list(mark.get("center_ids") or [])],
                center_relations=[str(v) for v in list(mark.get("center_relations") or [])],
                classification_rule=str(mark.get("rule") or mark.get("classification_rule") or ""),
                keep_singleton=bool(mark.get("keep_singleton") or False),
            ).finalize(seg_by_idx)
        )
    return groups


SingletonMergeTarget = Literal["previous", "next", "keep"]


def _range_contains_range(
    container_range: tuple[float, float] | None,
    inner_range: tuple[float, float],
) -> bool:
    if container_range is None:
        return False
    container_low, container_high = container_range
    inner_low, inner_high = inner_range
    return container_low <= inner_low and container_high >= inner_high


def _neighbor_group_price_range(
    group: GroupBoxFlowGroup | None,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[float, float] | None:
    if group is None:
        return None
    return _segment_price_range(seg_by_idx, group.segment_indices)


def _decide_singleton_merge_target(
    *,
    prev_range: tuple[float, float] | None,
    next_range: tuple[float, float] | None,
    singleton_range: tuple[float, float],
) -> SingletonMergeTarget | None:
    if prev_range is None or next_range is None:
        return None
    prev_contains_singleton = _range_contains_range(prev_range, singleton_range)
    next_contains_singleton = _range_contains_range(next_range, singleton_range)
    singleton_contains_prev = _range_contains_range(singleton_range, prev_range)
    if prev_contains_singleton and next_contains_singleton:
        return "previous"
    if singleton_contains_prev:
        return "keep"
    return "next"


def _singleton_direction_from_segment(
    *,
    singleton_idx: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> str:
    seg = seg_by_idx.get(int(singleton_idx))
    if seg is None:
        return "up"
    direction = str(seg.get("dir") or "").strip().lower()
    if direction in {"up", "down"}:
        return direction
    return "up" if float(seg.get("p2", 0.0)) >= float(seg.get("p1", 0.0)) else "down"


def _merge_singleton_into_group(
    *,
    target: GroupBoxFlowGroup,
    singleton: GroupBoxFlowGroup,
    singleton_idx: int,
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    direction_override: str | None = None,
) -> GroupBoxFlowGroup:
    target.segment_indices = sorted(set(target.segment_indices + [singleton_idx]))
    target.absorbed_singletons.append(singleton_idx)
    target.source_labels.extend(singleton.source_labels)
    target.keep_singleton = False
    if direction_override is not None:
        target.direction = str(direction_override)
    return target.finalize(seg_by_idx)


def _singleton_merge_rule(merge_target: SingletonMergeTarget) -> str:
    if merge_target == "previous":
        return "singleton_contained_by_previous_and_next_group_price_ranges"
    if merge_target == "keep":
        return "singleton_contains_previous_group_price_range_keep_singleton"
    return "singleton_absorbed_into_next_group_price_range"


def _build_singleton_merge_event(
    *,
    singleton: GroupBoxFlowGroup,
    singleton_idx: int,
    merged_into: GroupBoxFlowGroup,
    merge_target: SingletonMergeTarget,
    prev_range: tuple[float, float] | None,
    next_range: tuple[float, float] | None,
    singleton_range: tuple[float, float],
) -> dict[str, Any]:
    return {
        "singleton_label": singleton.label,
        "singleton_seg_idx": singleton_idx,
        "merged_into_label": merged_into.label,
        "merged_into_direction": merged_into.direction,
        "merge_target": merge_target,
        "prev_group_price_range": list(prev_range) if prev_range is not None else None,
        "next_group_price_range": list(next_range) if next_range is not None else None,
        "singleton_price_range": list(singleton_range),
        "keep_singleton": bool(merge_target == "keep"),
        "rule": _singleton_merge_rule(merge_target),
    }


def merge_singleton_between_neighbors(
    groups: list[GroupBoxFlowGroup],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[GroupBoxFlowGroup], list[dict[str, Any]]]:
    prepared: list[GroupBoxFlowGroup] = [group.clone().finalize(seg_by_idx) for group in groups]
    merged: list[GroupBoxFlowGroup] = []
    events: list[dict[str, Any]] = []

    i = 0
    while i < len(prepared):
        current = prepared[i].clone().finalize(seg_by_idx)
        if current.segment_count != 1:
            merged.append(current)
            i += 1
            continue

        singleton_idx = int(current.segment_indices[0])
        singleton_range = _segment_price_range(seg_by_idx, [singleton_idx])

        prev = merged[-1] if merged else None
        next_group = prepared[i + 1] if i + 1 < len(prepared) else None
        prev_range = _neighbor_group_price_range(prev, seg_by_idx)
        next_range = _neighbor_group_price_range(next_group, seg_by_idx)
        merge_target = _decide_singleton_merge_target(
            prev_range=prev_range,
            next_range=next_range,
            singleton_range=singleton_range,
        )
        if merge_target is None:
            merged.append(current)
            i += 1
            continue

        if merge_target == "keep":
            current.direction = _singleton_direction_from_segment(singleton_idx=singleton_idx, seg_by_idx=seg_by_idx)
            current.keep_singleton = True
            current.classification_rule = _singleton_merge_rule("keep")
            current.finalize(seg_by_idx)
            merged.append(current)
            events.append(
                _build_singleton_merge_event(
                    singleton=current,
                    singleton_idx=singleton_idx,
                    merged_into=current,
                    merge_target=merge_target,
                    prev_range=prev_range,
                    next_range=next_range,
                    singleton_range=singleton_range,
                )
            )
            i += 1
            continue

        if merge_target == "previous":
            assert prev is not None
            merged_group = _merge_singleton_into_group(
                target=prev,
                singleton=current,
                singleton_idx=singleton_idx,
                seg_by_idx=seg_by_idx,
            )
        else:
            assert next_group is not None
            merged_group = _merge_singleton_into_group(
                target=next_group,
                singleton=current,
                singleton_idx=singleton_idx,
                seg_by_idx=seg_by_idx,
                direction_override=current.direction,
            )

        events.append(
            _build_singleton_merge_event(
                singleton=current,
                singleton_idx=singleton_idx,
                merged_into=merged_group,
                merge_target=merge_target,
                prev_range=prev_range,
                next_range=next_range,
                singleton_range=singleton_range,
            )
        )
        i += 1

    return merged, events


def merge_adjacent_same_direction(
    groups: list[GroupBoxFlowGroup],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[list[GroupBoxFlowGroup], list[dict[str, Any]]]:
    merged: list[GroupBoxFlowGroup] = []
    events: list[dict[str, Any]] = []
    for group in groups:
        current = group.clone().finalize(seg_by_idx)
        if merged and merged[-1].direction == current.direction:
            prev = merged[-1]
            if prev.keep_singleton or current.keep_singleton:
                merged.append(current)
                continue
            prev.segment_indices = sorted(set(prev.segment_indices + current.segment_indices))
            prev.source_labels.extend(current.source_labels)
            prev.absorbed_singletons.extend(current.absorbed_singletons)
            prev.finalize(seg_by_idx)
            events.append(
                {
                    "into_label": prev.label,
                    "into_direction": prev.direction,
                    "merged_label": current.label,
                    "merged_direction": current.direction,
                    "rule": "adjacent_same_direction_groups_merge_keep_direction",
                }
            )
            continue
        merged.append(current)
    return merged, events


def run_group_box_flow(
    *,
    render_marks: list[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    enable_singleton_contained_merge: bool = True,
    enable_adjacent_same_direction_merge: bool = True,
    enable_upgrade_review: bool = True,
    upgrade_review_min_segment_count: int = 9,
) -> dict[str, Any]:
    groups_initial = build_initial_groups(render_marks, seg_by_idx)
    groups_after_singleton = [group.clone() for group in groups_initial]
    singleton_events: list[dict[str, Any]] = []
    if enable_singleton_contained_merge:
        groups_after_singleton, singleton_events = merge_singleton_between_neighbors(groups_initial, seg_by_idx)

    groups_final = [group.clone() for group in groups_after_singleton]
    same_direction_events: list[dict[str, Any]] = []
    if enable_adjacent_same_direction_merge:
        groups_final, same_direction_events = merge_adjacent_same_direction(groups_after_singleton, seg_by_idx)

    upgrade_review = {
        "review_min_segment_count": int(max(int(upgrade_review_min_segment_count), 1)),
        "review_candidate_group_count": 0,
        "overlap_center_group_count": 0,
        "review_candidates": [],
        "overlap_center_groups": [],
    }
    if enable_upgrade_review:
        upgrade_review = inspect_upgrade_review_groups(
            groups_final,
            seg_by_idx,
            min_segment_count=max(int(upgrade_review_min_segment_count), 1),
        )

    return {
        "rules": {
            "singleton_contained_merge_enabled": bool(enable_singleton_contained_merge),
            "adjacent_same_direction_merge_enabled": bool(enable_adjacent_same_direction_merge),
            "upgrade_review_enabled": bool(enable_upgrade_review),
            "upgrade_review_min_segment_count": int(max(int(upgrade_review_min_segment_count), 1)),
            "singleton_rule": (
                "if singleton-group price-range is contained by both previous and next group price-ranges, "
                "merge into previous group and keep previous group direction unchanged; "
                "if singleton-group price-range contains previous group price-range, keep singleton as standalone group and align direction to singleton segment; "
                "otherwise, if both neighbors exist, merge into next group and set merged direction to singleton direction; "
                "if either neighbor is missing, keep the singleton unchanged"
            ),
            "same_direction_rule": (
                "if adjacent groups share same direction, fully merge into previous group "
                "and keep previous group direction unchanged; "
                "skip this merge pair when either group has keep_singleton=true"
            ),
            "upgrade_review_rule": (
                "raw groups with segment_count >= threshold enter review; "
                "only groups with internal overlap-price centers need next split step"
            ),
        },
        "counts": {
            "initial_group_count": len(groups_initial),
            "after_singleton_group_count": len(groups_after_singleton),
            "final_group_count": len(groups_final),
            "singleton_merge_event_count": len(singleton_events),
            "same_direction_merge_event_count": len(same_direction_events),
            "upgrade_review_candidate_group_count": int(upgrade_review["review_candidate_group_count"]),
            "upgrade_review_overlap_center_group_count": int(upgrade_review["overlap_center_group_count"]),
        },
        "singleton_merge_events": singleton_events,
        "same_direction_merge_events": same_direction_events,
        "upgrade_review": upgrade_review,
        "groups_initial": [group.to_dict() for group in groups_initial],
        "groups_after_singleton": [group.to_dict() for group in groups_after_singleton],
        "groups_final": [group.to_dict() for group in groups_final],
    }
