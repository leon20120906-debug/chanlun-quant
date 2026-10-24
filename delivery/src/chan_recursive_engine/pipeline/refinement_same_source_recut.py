from __future__ import annotations

from typing import Any, Mapping, Sequence

from .refinement_projections import (
    _iter_partition_odd_blocks,
    _projection_group_for_indices,
)
from .refinement_stage1 import _summarize_group_complexity_for_groups
from .refinement_utils import (
    _int,
    _net_displacement_direction_for_indices,
    _same_direction_group_pair,
    _shared_source_label_key,
    _source_label_key,
    _source_labels_overlap,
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


def _same_source_same_direction_recut_candidate(
    *,
    run: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
    require_shared_source: bool = True,
    event_rule: str = "same_source_same_direction_recut",
) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
    chain = [dict(item) for item in run]
    if len(chain) < 2:
        return None
    direction = str(chain[0].get("direction") or "").strip().lower()
    if direction not in {"up", "down"}:
        return None
    source_key = _source_label_key(chain[0])
    if not source_key:
        return None
    if any(str(item.get("direction") or "").strip().lower() != direction for item in chain):
        return None
    shared_source_key = _shared_source_label_key(chain)
    if bool(require_shared_source) and not shared_source_key:
        return None
    combined_indices: list[int] = []
    for item in chain:
        combined_indices.extend([int(v) for v in list(item.get("segment_indices") or []) if int(v) in seg_by_idx])
    combined_indices = sorted(dict.fromkeys(combined_indices))
    if len(combined_indices) < 9 or len(combined_indices) % 2 == 0:
        return None

    baseline_complex_group_count = _complex_group_count_for_groups(
        groups=chain,
        seg_by_idx=seg_by_idx,
        min_segment_count=min_segment_count,
    )
    best: tuple[list[dict[str, Any]], dict[str, Any]] | None = None
    best_score: tuple[int, int, int, int] | None = None
    partition_index = 0
    direction_cache: dict[tuple[int, ...], str] = {}
    complexity_cache: dict[tuple[tuple[int, int], ...], int] = {}

    def block_direction(block_indices: Sequence[int]) -> str:
        key = tuple(int(v) for v in block_indices)
        cached = direction_cache.get(key)
        if cached is not None:
            return cached
        value = _net_displacement_direction_for_indices(
            seg_by_idx=seg_by_idx,
            segment_indices=list(key),
            fallback=direction,
        )
        direction_cache[key] = value
        return value

    def candidate_complexity(candidate_groups: Sequence[Mapping[str, Any]]) -> int:
        key = tuple(
            (
                _int(group.get("start_seg_idx")),
                _int(group.get("end_seg_idx")),
            )
            for group in candidate_groups
        )
        cached = complexity_cache.get(key)
        if cached is not None:
            return cached
        value = _complex_group_count_for_groups(
            groups=candidate_groups,
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
        )
        complexity_cache[key] = int(value)
        return int(value)

    for block_count in (3, 5):
        if len(combined_indices) < block_count * 3:
            continue
        for blocks in _iter_partition_odd_blocks(combined_indices, block_count):
            partition_index += 1
            expected_dirs = [
                direction if pos % 2 == 0 else ("down" if direction == "up" else "up")
                for pos in range(block_count)
            ]
            candidate_dirs = [block_direction(block_indices) for block_indices in blocks]
            if candidate_dirs != expected_dirs:
                continue
            candidate: list[dict[str, Any]] = []
            for block_pos, block_indices in enumerate(blocks):
                rebuilt = _projection_group_for_indices(
                    base_group=chain[0],
                    segment_indices=block_indices,
                    label_suffix=f"{partition_index}_{chr(65 + block_pos)}",
                    seg_by_idx=seg_by_idx,
                )
                if rebuilt is None:
                    candidate = []
                    break
                candidate.append(rebuilt)
            if not candidate:
                continue
            candidate_complex_group_count = candidate_complexity(candidate)
            if candidate_complex_group_count > baseline_complex_group_count:
                continue
            lengths = [len(item) for item in blocks]
            score = (
                int(block_count),
                abs(lengths[0] - lengths[1]),
                abs(lengths[1] - lengths[2]) if len(lengths) > 2 else 0,
                -min(lengths),
            )
            event = {
                "source_labels": list(shared_source_key),
                "source_match_mode": "intersection" if tuple(shared_source_key) != tuple(source_key) else "exact",
                "rule": str(event_rule),
                "partition_block_count": int(block_count),
                "direction": direction,
                "run_labels": [str(item.get("label") or "") for item in chain],
                "old_ranges": [
                    [_int(item.get("start_seg_idx")), _int(item.get("end_seg_idx"))]
                    for item in chain
                ],
                "new_ranges": [
                    [_int(item.get("start_seg_idx")), _int(item.get("end_seg_idx"))]
                    for item in candidate
                ],
                "new_directions": candidate_dirs,
                "baseline_complex_group_count": int(baseline_complex_group_count),
                "candidate_complex_group_count": int(candidate_complex_group_count),
            }
            if best_score is None or score < best_score:
                best = (candidate, event)
                best_score = score
    return best


def _recut_same_source_same_direction_projection_runs(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    if len(ordered) <= 1:
        return ordered, []
    events: list[dict[str, Any]] = []
    output: list[dict[str, Any]] = []
    cursor = 0
    while cursor < len(ordered):
        run = [dict(ordered[cursor])]
        while cursor + len(run) < len(ordered):
            candidate = dict(ordered[cursor + len(run)])
            if not _same_direction_group_pair(left_group=run[-1], right_group=candidate):
                break
            if not _source_labels_overlap(run[-1], candidate):
                break
            if not _shared_source_label_key([*run, candidate]):
                break
            run.append(candidate)
        recut = _same_source_same_direction_recut_candidate(
            run=run,
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
            require_shared_source=True,
            event_rule="same_source_same_direction_recut",
        )
        if recut is None:
            output.extend(run)
        else:
            recut_groups, event = recut
            output.extend(recut_groups)
            events.append(event)
        cursor += len(run)
    return output, events


def _recut_plain_same_direction_projection_runs(
    *,
    groups: Sequence[Mapping[str, Any]],
    seg_by_idx: Mapping[int, Mapping[str, Any]],
    min_segment_count: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted([dict(item) for item in groups], key=lambda item: _int(item.get("start_seg_idx")))
    if len(ordered) <= 1:
        return ordered, []
    events: list[dict[str, Any]] = []
    output: list[dict[str, Any]] = []
    cursor = 0
    while cursor < len(ordered):
        run = [dict(ordered[cursor])]
        while cursor + len(run) < len(ordered):
            candidate = dict(ordered[cursor + len(run)])
            if not _same_direction_group_pair(left_group=run[-1], right_group=candidate):
                break
            run.append(candidate)
        recut = _same_source_same_direction_recut_candidate(
            run=run,
            seg_by_idx=seg_by_idx,
            min_segment_count=min_segment_count,
            require_shared_source=False,
            event_rule="plain_same_direction_recut",
        )
        if recut is None:
            output.extend(run)
        else:
            recut_groups, event = recut
            output.extend(recut_groups)
            events.append(event)
        cursor += len(run)
    return output, events


