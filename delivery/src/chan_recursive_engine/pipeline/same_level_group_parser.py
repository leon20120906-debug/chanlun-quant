from __future__ import annotations

from typing import Any, Literal, Mapping, Sequence

Direction = Literal["up", "down"]
SameLevelType = Literal["consolidation", "uptrend", "downtrend"]
CenterRelation = Literal["up_non_overlap", "down_non_overlap", "overlap"]


def _segment_direction_optional(segment: Mapping[str, Any]) -> Direction | None:
    direction = str(segment.get("dir") or "").strip().upper()
    if direction == "UP":
        return "up"
    if direction == "DOWN":
        return "down"
    p1 = segment.get("p1")
    p2 = segment.get("p2")
    if p1 is None or p2 is None:
        return None
    return "up" if float(p2) >= float(p1) else "down"


def segment_direction(segment: Mapping[str, Any]) -> Direction:
    direction = _segment_direction_optional(segment)
    if direction is None:
        raise KeyError("p1/p2 or dir is required to determine segment direction")
    return direction


def ordered_segments(source_segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(item) for item in sorted(source_segments, key=lambda item: int(item["idx"]))]


def _segment_price_range(
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    indices: Sequence[int],
) -> tuple[float, float]:
    ordered = [int(idx) for idx in sorted({int(item) for item in indices}) if int(idx) in seg_by_idx]
    if not ordered:
        raise ValueError("segment indices are empty")
    low = min(float(seg_by_idx[idx]["low"]) for idx in ordered)
    high = max(float(seg_by_idx[idx]["high"]) for idx in ordered)
    return float(low), float(high)


def _matches_anchor_direction_center_window(
    window: Sequence[Mapping[str, Any]],
    anchor_direction: Direction | None,
) -> bool:
    if anchor_direction is None:
        return True

    window_directions = [_segment_direction_optional(seg) for seg in window]
    if any(direction is None for direction in window_directions):
        return True

    first_direction, second_direction, third_direction = window_directions
    return (
        first_direction != anchor_direction
        and second_direction == anchor_direction
        and third_direction != anchor_direction
    )


def _window_overlap_bounds(window: Sequence[Mapping[str, Any]]) -> tuple[float, float] | None:
    zs_low = max(float(seg["low"]) for seg in window)
    zs_high = min(float(seg["high"]) for seg in window)
    if zs_low >= zs_high:
        return None
    return float(zs_low), float(zs_high)


def scan_center_candidates(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    anchor_direction: Direction | None = None,
) -> list[dict[str, Any]]:
    ordered = ordered_segments(source_segments)
    candidates: list[dict[str, Any]] = []
    for offset in range(len(ordered) - 2):
        window = ordered[offset : offset + 3]
        if not _matches_anchor_direction_center_window(window, anchor_direction):
            continue

        overlap_bounds = _window_overlap_bounds(window)
        if overlap_bounds is None:
            continue
        zs_low, zs_high = overlap_bounds
        core_indices = [int(seg["idx"]) for seg in window]
        candidates.append(
            {
                "candidate_id": int(len(candidates)),
                "rule": "three_consecutive_segment_overlap",
                "core_start_seg_idx": int(core_indices[0]),
                "core_end_seg_idx": int(core_indices[-1]),
                "core_segment_indices": list(core_indices),
                "core_segment_count": 3,
                "center_low": float(zs_low),
                "center_high": float(zs_high),
                "full_low": float(min(float(seg["low"]) for seg in window)),
                "full_high": float(max(float(seg["high"]) for seg in window)),
                "segment_indices": list(core_indices),
                "segment_count": 3,
            }
        )
    return candidates


def _ranges_overlap(low1: float, high1: float, low2: float, high2: float) -> bool:
    return max(float(low1), float(low2)) < min(float(high1), float(high2))


def consolidate_center_candidates(
    candidates: Sequence[Mapping[str, Any]],
    source_segments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    ordered = ordered_segments(source_segments)
    seg_by_idx = {int(seg["idx"]): seg for seg in ordered}
    centers: list[dict[str, Any]] = []
    active: dict[str, Any] | None = None

    def finalize_current(current: dict[str, Any] | None) -> None:
        if current is None:
            return
        current["center_id"] = int(len(centers))
        current["rule"] = "fixed_initial_three_segment_core_extend_only_when_later_triplet_overlaps_core"
        centers.append(current)

    for raw in candidates:
        candidate = dict(raw)
        candidate_start = int(candidate["core_start_seg_idx"])
        candidate_end = int(candidate["core_end_seg_idx"])
        if active is None:
            observed_indices = list(range(candidate_start, candidate_end + 1))
            full_low, full_high = _segment_price_range(seg_by_idx, observed_indices)
            active = {
                "start_seg_idx": int(candidate_start),
                "end_seg_idx": int(candidate_end),
                "core_start_seg_idx": int(candidate["core_start_seg_idx"]),
                "core_end_seg_idx": int(candidate["core_end_seg_idx"]),
                "core_segment_indices": list(candidate["core_segment_indices"]),
                "core_segment_count": int(candidate["core_segment_count"]),
                "center_low": float(candidate["center_low"]),
                "center_high": float(candidate["center_high"]),
                "evolution_start_seg_idx": int(candidate_start),
                "evolution_end_seg_idx": int(candidate_end),
                "evolution_segment_indices": observed_indices,
                "evolution_segment_count": int(len(observed_indices)),
                "segment_indices": observed_indices,
                "segment_count": int(len(observed_indices)),
                "full_low": float(full_low),
                "full_high": float(full_high),
                "has_price_overlap": True,
            }
            continue

        same_center = (
            int(candidate_start) <= int(active["evolution_end_seg_idx"]) + 2
            and _ranges_overlap(
                float(active["center_low"]),
                float(active["center_high"]),
                float(candidate["center_low"]),
                float(candidate["center_high"]),
            )
        )
        if same_center:
            observed_indices = list(range(int(active["core_start_seg_idx"]), int(candidate_end) + 1))
            full_low, full_high = _segment_price_range(seg_by_idx, observed_indices)
            active["end_seg_idx"] = int(candidate_end)
            active["evolution_end_seg_idx"] = int(candidate_end)
            active["evolution_segment_indices"] = observed_indices
            active["evolution_segment_count"] = int(len(observed_indices))
            active["segment_indices"] = observed_indices
            active["segment_count"] = int(len(observed_indices))
            active["full_low"] = float(full_low)
            active["full_high"] = float(full_high)
            continue

        finalize_current(active)
        observed_indices = list(range(candidate_start, candidate_end + 1))
        full_low, full_high = _segment_price_range(seg_by_idx, observed_indices)
        active = {
            "start_seg_idx": int(candidate_start),
            "end_seg_idx": int(candidate_end),
            "core_start_seg_idx": int(candidate["core_start_seg_idx"]),
            "core_end_seg_idx": int(candidate["core_end_seg_idx"]),
            "core_segment_indices": list(candidate["core_segment_indices"]),
            "core_segment_count": int(candidate["core_segment_count"]),
            "center_low": float(candidate["center_low"]),
            "center_high": float(candidate["center_high"]),
            "evolution_start_seg_idx": int(candidate_start),
            "evolution_end_seg_idx": int(candidate_end),
            "evolution_segment_indices": observed_indices,
            "evolution_segment_count": int(len(observed_indices)),
            "segment_indices": observed_indices,
            "segment_count": int(len(observed_indices)),
            "full_low": float(full_low),
            "full_high": float(full_high),
            "has_price_overlap": True,
        }

    finalize_current(active)
    return centers


def detect_distinct_centers(
    source_segments: Sequence[Mapping[str, Any]],
    *,
    anchor_direction: Direction | None = None,
) -> list[dict[str, Any]]:
    candidates = scan_center_candidates(source_segments, anchor_direction=anchor_direction)
    return consolidate_center_candidates(candidates, source_segments)


def classify_center_relation(left: Mapping[str, Any], right: Mapping[str, Any]) -> CenterRelation:
    left_low = float(left["center_low"])
    left_high = float(left["center_high"])
    right_low = float(right["center_low"])
    right_high = float(right["center_high"])
    if right_low > left_high:
        return "up_non_overlap"
    if right_high < left_low:
        return "down_non_overlap"
    return "overlap"


def _build_group_record(
    *,
    group_id: int,
    same_level_type: SameLevelType,
    centers: list[Mapping[str, Any]],
    source_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    ordered = ordered_segments(source_segments)
    seg_by_idx = {int(seg["idx"]): seg for seg in ordered}
    start_seg_idx = int(centers[0]["start_seg_idx"])
    end_seg_idx = int(centers[-1]["end_seg_idx"])
    segment_indices = list(range(start_seg_idx, end_seg_idx + 1))
    price_low, price_high = _segment_price_range(seg_by_idx, segment_indices)
    first = seg_by_idx[segment_indices[0]]
    last = seg_by_idx[segment_indices[-1]]

    if same_level_type == "uptrend":
        direction: Direction = "up"
    elif same_level_type == "downtrend":
        direction = "down"
    else:
        direction = "up" if float(last["p2"]) >= float(first["p1"]) else "down"

    return {
        "label": f"G{int(group_id) + 1}",
        "direction": direction,
        "same_level_type": str(same_level_type),
        "segment_indices": segment_indices,
        "source_labels": [f"G{int(group_id) + 1}"],
        "absorbed_singletons": [],
        "start_seg_idx": int(start_seg_idx),
        "end_seg_idx": int(end_seg_idx),
        "segment_count": int(len(segment_indices)),
        "price_low": float(price_low),
        "price_high": float(price_high),
        "center_count": int(len(centers)),
        "center_ids": [int(center["center_id"]) for center in centers],
        "center_relations": [
            classify_center_relation(left, right)
            for left, right in zip(centers, centers[1:])
        ],
        "classification_rule": (
            "single_distinct_center"
            if same_level_type == "consolidation"
            else "adjacent_centers_absolute_no_overlap_same_direction"
        ),
    }


def build_render_marks_from_groups(groups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    marks: list[dict[str, Any]] = []
    for pos, group in enumerate(groups):
        marks.append(
            {
                "pair_id": int(pos),
                "label": str(group.get("label") or f"G{pos + 1}"),
                "left_direction": str(group.get("direction") or "up"),
                "right_direction": str(group.get("direction") or "up"),
                "left_chain_id": None,
                "right_chain_id": None,
                "left_seg_idx": int(group["start_seg_idx"]),
                "right_seg_idx": int(group["end_seg_idx"]),
                "start_seg_idx": int(group["start_seg_idx"]),
                "end_seg_idx": int(group["end_seg_idx"]),
                "segment_indices": [int(v) for v in list(group.get("segment_indices") or [])],
                "next_direction": None,
                "next_chain_id": None,
                "rule": str(group.get("classification_rule") or "same_level_semantic_group"),
                "same_level_type": str(group.get("same_level_type") or ""),
                "center_count": int(group.get("center_count") or 0),
                "center_ids": [int(v) for v in list(group.get("center_ids") or [])],
                "center_relations": [str(v) for v in list(group.get("center_relations") or [])],
            }
        )
    return marks


def parse_same_level_groups(source_segments: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ordered = ordered_segments(source_segments)
    candidates = scan_center_candidates(ordered)
    centers = consolidate_center_candidates(candidates, ordered)
    relations = [
        {
            "left_center_id": int(left["center_id"]),
            "right_center_id": int(right["center_id"]),
            "relation": classify_center_relation(left, right),
        }
        for left, right in zip(centers, centers[1:])
    ]

    groups: list[dict[str, Any]] = []
    consumed_center_positions: set[int] = set()
    pos = 0
    while pos < len(centers):
        right_relation = relations[pos]["relation"] if pos < len(relations) else None
        left_relation = relations[pos - 1]["relation"] if pos > 0 else None

        # Step 3/4 (Chan theory): only when adjacent centers are strictly non-overlapping
        # and keep the same direction can we confirm a completed trend block.
        if right_relation in {"up_non_overlap", "down_non_overlap"}:
            relation = str(right_relation)
            chain = [centers[pos], centers[pos + 1]]
            end_pos = pos + 1
            while end_pos < len(centers) - 1 and relations[end_pos]["relation"] == relation:
                chain.append(centers[end_pos + 1])
                end_pos += 1
            same_level_type: SameLevelType = "uptrend" if relation == "up_non_overlap" else "downtrend"
            groups.append(
                _build_group_record(
                    group_id=len(groups),
                    same_level_type=same_level_type,
                    centers=chain,
                    source_segments=ordered,
                )
            )
            consumed_center_positions.update(range(pos, end_pos + 1))
            pos = end_pos + 1
            continue

        # Step 4 (Chan theory): a one-center consolidation is emitted only when the parser
        # can uniquely confirm that this center is standing alone at the current tail.
        if pos == len(centers) - 1 and left_relation != "overlap":
            groups.append(
                _build_group_record(
                    group_id=len(groups),
                    same_level_type="consolidation",
                    centers=[centers[pos]],
                    source_segments=ordered,
                )
            )
            consumed_center_positions.add(pos)
        pos += 1

    render_marks = build_render_marks_from_groups(groups)
    unresolved_center_ids = [
        int(center["center_id"])
        for idx, center in enumerate(centers)
        if idx not in consumed_center_positions
    ]
    return {
        "center_candidate_count": int(len(candidates)),
        "center_count": int(len(centers)),
        "center_candidates": candidates,
        "centers": centers,
        "center_relations": relations,
        "groups": groups,
        "render_marks": render_marks,
        "raw_group_candidate_count": int(len(groups)),
        "unresolved_center_ids": unresolved_center_ids,
    }


def build_same_level_preview_payload(source_segments: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ordered = ordered_segments(source_segments)
    parsed = parse_same_level_groups(ordered)
    up_raw = [item for item in ordered if segment_direction(item) == "up"]
    down_raw = [item for item in ordered if segment_direction(item) == "down"]
    up_groups = [item for item in parsed["groups"] if str(item.get("direction")) == "up"]
    down_groups = [item for item in parsed["groups"] if str(item.get("direction")) == "down"]

    derived = {
        "up_kept_idx": {int(item["idx"]) for item in up_raw},
        "down_kept_idx": {int(item["idx"]) for item in down_raw},
        "up_kept": up_raw,
        "down_kept": down_raw,
        "up_removed": [],
        "down_removed": [],
        "up_chains": [
            {
                "chain_id": int(pos),
                "direction": "up",
                "start_seg_idx": int(group["start_seg_idx"]),
                "end_seg_idx": int(group["end_seg_idx"]),
                "segment_indices": [int(v) for v in group["segment_indices"]],
                "high_sequence": [float(seg["high"]) for seg in ordered if int(seg["idx"]) in set(group["segment_indices"])],
                "low_sequence": [float(seg["low"]) for seg in ordered if int(seg["idx"]) in set(group["segment_indices"])],
                "segment_count": int(group["segment_count"]),
                "same_level_type": str(group["same_level_type"]),
            }
            for pos, group in enumerate(up_groups)
        ],
        "down_chains": [
            {
                "chain_id": int(pos),
                "direction": "down",
                "start_seg_idx": int(group["start_seg_idx"]),
                "end_seg_idx": int(group["end_seg_idx"]),
                "segment_indices": [int(v) for v in group["segment_indices"]],
                "high_sequence": [float(seg["high"]) for seg in ordered if int(seg["idx"]) in set(group["segment_indices"])],
                "low_sequence": [float(seg["low"]) for seg in ordered if int(seg["idx"]) in set(group["segment_indices"])],
                "segment_count": int(group["segment_count"]),
                "same_level_type": str(group["same_level_type"]),
            }
            for pos, group in enumerate(down_groups)
        ],
        "groups": list(parsed["groups"]),
    }

    return {
        "containment_disabled": True,
        "expansion_rule": "center_first_same_level_classification",
        "group_direction": "same_level_semantic",
        "ab_suppressed_run_count": 0,
        "alternating_start_direction": (segment_direction(ordered[0]) if ordered else None),
        "l0_segment_count": int(len(ordered)),
        "singleton_pair_absorb_count": 0,
        "connected_group_count": int(len(parsed["groups"])),
        "up": {
            "raw_segment_count": int(len(up_raw)),
            "kept_segment_count_after_containment_merge": int(len(up_raw)),
            "removed_segment_count_by_containment": 0,
            "chain_count": int(len(up_groups)),
            "qualified_segment_count": int(sum(int(group["segment_count"]) for group in up_groups)),
            "qualified_segment_indices": sorted({int(idx) for group in up_groups for idx in group["segment_indices"]}),
            "kept_segment_indices": sorted(int(item["idx"]) for item in up_raw),
            "removed_segments": [],
            "chains": list(derived["up_chains"]),
        },
        "down": {
            "raw_segment_count": int(len(down_raw)),
            "kept_segment_count_after_containment_merge": int(len(down_raw)),
            "removed_segment_count_by_containment": 0,
            "chain_count": int(len(down_groups)),
            "qualified_segment_count": int(sum(int(group["segment_count"]) for group in down_groups)),
            "qualified_segment_indices": sorted({int(idx) for group in down_groups for idx in group["segment_indices"]}),
            "kept_segment_indices": sorted(int(item["idx"]) for item in down_raw),
            "removed_segments": [],
            "chains": list(derived["down_chains"]),
        },
        "ab_suppressed_runs": [],
        "global_chain_sequence_before": [],
        "global_chain_sequence_after": [],
        "singleton_pair_absorb_events": [],
        "global_connected_groups": list(parsed["groups"]),
        "center_candidate_count": int(parsed["center_candidate_count"]),
        "center_count": int(parsed["center_count"]),
        "center_candidates": list(parsed["center_candidates"]),
        "centers": list(parsed["centers"]),
        "center_relations": list(parsed["center_relations"]),
        "groups": list(parsed["groups"]),
        "raw_group_candidate_count": int(parsed["raw_group_candidate_count"]),
        "unresolved_center_ids": list(parsed["unresolved_center_ids"]),
        "render_marks": list(parsed["render_marks"]),
        "_derived": derived,
    }


__all__ = [
    "Direction",
    "CenterRelation",
    "SameLevelType",
    "segment_direction",
    "ordered_segments",
    "scan_center_candidates",
    "consolidate_center_candidates",
    "detect_distinct_centers",
    "classify_center_relation",
    "build_render_marks_from_groups",
    "parse_same_level_groups",
    "build_same_level_preview_payload",
]
