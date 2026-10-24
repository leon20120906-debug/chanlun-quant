from __future__ import annotations

from itertools import combinations
from typing import Sequence

from ..analysis.complex_group_stage2 import L0TrendBlock, Stage2Center
from .refinement_utils import _is_valid_odd_block


def _choose_recursive_force_boundaries(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    candidates: Sequence[int],
    anchors: Sequence[int],
    target_boundary_count: int,
) -> tuple[int, ...]:
    unique_candidates = sorted(
        {
            int(boundary)
            for boundary in candidates
            if start_seg_idx + 2 <= int(boundary) <= end_seg_idx - 3
        }
    )
    if not unique_candidates or target_boundary_count <= 0:
        return ()

    anchor_values = [int(v) for v in anchors]
    mid = (float(start_seg_idx) + float(end_seg_idx)) / 2.0

    def score(boundaries: tuple[int, ...]) -> tuple[float, float]:
        if anchor_values:
            anchor_distance = float(
                sum(min(abs(boundary - anchor) for anchor in anchor_values) for boundary in boundaries)
            )
        else:
            anchor_distance = float(sum(abs(boundary - mid) for boundary in boundaries))
        mid_distance = float(sum(abs(boundary - mid) for boundary in boundaries))
        return anchor_distance, mid_distance

    best_boundaries: tuple[int, ...] = ()
    best_score: tuple[float, float] | None = None
    for combo in combinations(unique_candidates, target_boundary_count):
        cursor = start_seg_idx
        valid = True
        for boundary in combo:
            if not _is_valid_odd_block(cursor, boundary):
                valid = False
                break
            cursor = boundary + 1
        if not valid or not _is_valid_odd_block(cursor, end_seg_idx):
            continue
        combo_score = score(combo)
        if best_score is None or combo_score < best_score:
            best_score = combo_score
            best_boundaries = combo
    return best_boundaries

def _build_recursive_force_blocks(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    centers: Sequence[Stage2Center],
) -> tuple[L0TrendBlock, ...]:
    total_segment_count = int(end_seg_idx) - int(start_seg_idx) + 1
    if total_segment_count < 6:
        return ()

    target_boundary_count = 1 if total_segment_count % 2 == 0 else 2
    min_required_segment_count = 3 * (target_boundary_count + 1)
    if total_segment_count < min_required_segment_count:
        return ()

    anchor_points: list[int] = []
    for center in centers:
        anchor_points.extend(
            [
                int(center.start_seg_idx),
                int(center.core_start_seg_idx),
                int(center.core_end_seg_idx),
                int(center.end_seg_idx),
            ]
        )

    candidate_boundaries: set[int] = set()
    for anchor in anchor_points:
        for delta in (-2, -1, 0, 1, 2):
            candidate_boundaries.add(anchor + delta)
    if target_boundary_count == 2:
        candidate_boundaries.update({start_seg_idx + 2, end_seg_idx - 3})

    chosen_boundaries = _choose_recursive_force_boundaries(
        start_seg_idx=start_seg_idx,
        end_seg_idx=end_seg_idx,
        candidates=sorted(candidate_boundaries),
        anchors=anchor_points,
        target_boundary_count=target_boundary_count,
    )
    if not chosen_boundaries:
        chosen_boundaries = _choose_recursive_force_boundaries(
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            candidates=list(range(start_seg_idx + 2, end_seg_idx - 2)),
            anchors=anchor_points,
            target_boundary_count=target_boundary_count,
        )
    if not chosen_boundaries:
        return ()

    blocks: list[L0TrendBlock] = []
    cursor = start_seg_idx
    for boundary in chosen_boundaries:
        blocks.append(
            L0TrendBlock(
                start_seg_idx=cursor,
                end_seg_idx=int(boundary),
                completion_reason="recursive_force_split",
            )
        )
        cursor = int(boundary) + 1
    blocks.append(
        L0TrendBlock(
            start_seg_idx=cursor,
            end_seg_idx=end_seg_idx,
            completion_reason="open_end",
        )
    )
    return tuple(blocks)
