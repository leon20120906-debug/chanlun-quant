from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..chan_core.BuySellPoint.BSPointConfig import CBSPointConfig
from .complex_group_split_classifier import classify_complex_group_split
from .stage2_models import (
    _COMPLEX_CENTER_MIN_SEG_COUNT,
    _float,
    _int,
    _ranges_overlap,
    _AdapterBi,
    _AdapterKLU,
    _AdapterSeg,
    _AdapterZS,
    CompletionSignal,
    L0TrendBlock,
    OverlapTransition,
    Stage2Center,
    Stage2GroupResult,
)


def _is_valid_l0_block(start_seg_idx: int, end_seg_idx: int) -> bool:
    length = end_seg_idx - start_seg_idx + 1
    return length >= 3 and length % 2 == 1


def _normalize_stage2_partition(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    blocks: Sequence[L0TrendBlock],
    signals: Sequence[CompletionSignal],
) -> tuple[tuple[L0TrendBlock, ...], tuple[CompletionSignal, ...]]:
    if not blocks:
        return (), ()

    signal_by_boundary = {item.boundary_seg_idx: item for item in signals}

    total_length = end_seg_idx - start_seg_idx + 1
    original_lengths = [block.end_seg_idx - block.start_seg_idx + 1 for block in blocks]

    def solve_same_count_incremental(lengths: list[int]) -> list[int] | None:
        if sum(lengths) != total_length:
            return None
        if len(lengths) == 1:
            return lengths if lengths[0] >= 3 and lengths[0] % 2 == 1 else None

        changed = True
        rounds = 0
        max_rounds = len(lengths) * 4
        while changed and rounds < max_rounds:
            rounds += 1
            changed = False

            for idx in range(len(lengths) - 1):
                current = lengths[idx]
                if current >= 3 and current % 2 == 1:
                    continue
                if current < 3:
                    if lengths[idx + 1] > 3:
                        lengths[idx] += 1
                        lengths[idx + 1] -= 1
                        changed = True
                    continue
                if current % 2 == 0:
                    if current > 3:
                        lengths[idx] -= 1
                        lengths[idx + 1] += 1
                        changed = True
                    elif lengths[idx + 1] > 3:
                        lengths[idx] += 1
                        lengths[idx + 1] -= 1
                        changed = True

            for idx in range(len(lengths) - 1, 0, -1):
                current = lengths[idx]
                if current >= 3 and current % 2 == 1:
                    continue
                if current < 3:
                    if lengths[idx - 1] > 3:
                        lengths[idx] += 1
                        lengths[idx - 1] -= 1
                        changed = True
                    continue
                if current % 2 == 0:
                    if current > 3:
                        lengths[idx] -= 1
                        lengths[idx - 1] += 1
                        changed = True
                    elif lengths[idx - 1] > 3:
                        lengths[idx] += 1
                        lengths[idx - 1] -= 1
                        changed = True

        if sum(lengths) == total_length and all(length >= 3 and length % 2 == 1 for length in lengths):
            return lengths
        return None

    solved_same_count = solve_same_count_incremental(list(original_lengths))
    if solved_same_count is not None:
        normalized_blocks: list[L0TrendBlock] = []
        normalized_signals: list[CompletionSignal] = []
        cursor = start_seg_idx
        for idx, (block, new_length) in enumerate(zip(blocks, solved_same_count)):
            new_end = cursor + new_length - 1
            normalized_blocks.append(
                L0TrendBlock(
                    start_seg_idx=cursor,
                    end_seg_idx=new_end,
                    completion_reason=block.completion_reason if idx < len(blocks) - 1 else "open_end",
                )
            )
            if idx < len(blocks) - 1:
                original_signal = signal_by_boundary.get(block.end_seg_idx)
                if original_signal is not None:
                    detail = dict(original_signal.detail)
                    detail["normalized_from_boundary"] = original_signal.boundary_seg_idx
                    normalized_signals.append(
                        CompletionSignal(
                            reason=original_signal.reason,
                            completion_seg_idx=new_end,
                            boundary_seg_idx=new_end,
                            related_center_ranges=original_signal.related_center_ranges,
                            detail=detail,
                        )
                    )
            cursor = new_end + 1
        return tuple(normalized_blocks), tuple(normalized_signals)

    candidates: list[tuple[int, str]] = []
    for block in blocks[:-1]:
        candidates.append((block.end_seg_idx, block.completion_reason))

    @lru_cache(maxsize=None)
    def solve_merge_fallback(cursor: int, candidate_pos: int) -> tuple[int, tuple[int, ...]] | None:
        best: tuple[int, tuple[int, ...]] | None = None

        if _is_valid_l0_block(cursor, end_seg_idx):
            best = (0, ())

        for pos in range(candidate_pos, len(candidates)):
            boundary, _ = candidates[pos]
            if boundary < cursor or boundary >= end_seg_idx:
                continue
            if not _is_valid_l0_block(cursor, boundary):
                continue
            remainder = solve_merge_fallback(boundary + 1, pos + 1)
            if remainder is None:
                continue
            score = 1 + remainder[0]
            chosen = (boundary,) + remainder[1]
            if best is None or score > best[0]:
                best = (score, chosen)
        return best

    solved = solve_merge_fallback(start_seg_idx, 0)
    if solved is None:
        return tuple(blocks), tuple(signals)

    kept_boundaries = list(solved[1])
    reason_by_boundary = {boundary: reason for boundary, reason in candidates}
    normalized_blocks: list[L0TrendBlock] = []
    normalized_signals: list[CompletionSignal] = []
    cursor = start_seg_idx

    for boundary in kept_boundaries:
        normalized_blocks.append(
            L0TrendBlock(
                start_seg_idx=cursor,
                end_seg_idx=boundary,
                completion_reason=reason_by_boundary.get(boundary, "normalized_boundary"),
            )
        )
        signal = signal_by_boundary.get(boundary)
        if signal is not None:
            normalized_signals.append(signal)
        cursor = boundary + 1

    normalized_blocks.append(
        L0TrendBlock(
            start_seg_idx=cursor,
            end_seg_idx=end_seg_idx,
            completion_reason="open_end",
        )
    )
    return tuple(normalized_blocks), tuple(normalized_signals)


def _build_bsp1_config() -> CBSPointConfig:
    config = CBSPointConfig(
        divergence_rate=float("inf"),
        min_zs_cnt=1,
        bsp1_only_multibi_zs=False,
        max_bs2_rate=0.618,
        macd_algo="slope",
        bs1_peak=True,
        bs_type="1,1p",
        bsp2_follow_1=False,
        bsp3_follow_1=False,
        bsp3_peak=False,
        bsp2s_follow_2=False,
        max_bsp2s_lv=None,
        strict_bsp3=False,
    )
    config.b_conf.parse_target_type()
    config.s_conf.parse_target_type()
    return config


_BSP1_CONFIG = _build_bsp1_config()


def _center_range_text(center: Stage2Center) -> str:
    return f"{center.start_seg_idx}-{center.end_seg_idx}"


def _refine_stage2_center(
    center: Stage2Center,
    segments: Sequence[Mapping[str, Any]],
    *,
    min_segment_count: int = _COMPLEX_CENTER_MIN_SEG_COUNT,
) -> Stage2Center | None:
    if center.segment_count < min_segment_count:
        return None
    seg_by_idx = {_int(item.get("idx")): item for item in segments}
    covered_indices = [idx for idx in center.segment_indices if idx in seg_by_idx]
    if not covered_indices:
        covered_indices = [
            idx
            for idx in range(center.evolution_start_seg_idx, center.evolution_end_seg_idx + 1)
            if idx in seg_by_idx
        ]
    if not covered_indices:
        return None
    covered_segments = [seg_by_idx[idx] for idx in covered_indices]
    return Stage2Center(
        start_seg_idx=center.start_seg_idx,
        end_seg_idx=center.end_seg_idx,
        center_low=center.center_low,
        center_high=center.center_high,
        full_low=min(_float(item.get("low")) for item in covered_segments),
        full_high=max(_float(item.get("high")) for item in covered_segments),
        segment_count=len(covered_indices),
        core_start_seg_idx=center.core_start_seg_idx,
        core_end_seg_idx=center.core_end_seg_idx,
        evolution_start_seg_idx=center.evolution_start_seg_idx,
        evolution_end_seg_idx=max(covered_indices),
        core_segment_count=center.core_segment_count,
        segment_indices=tuple(covered_indices),
        core_segment_indices=center.core_segment_indices,
    )


def _build_effective_centers(
    centers: Sequence[Stage2Center],
    segments: Sequence[Mapping[str, Any]],
    *,
    min_segment_count: int = _COMPLEX_CENTER_MIN_SEG_COUNT,
) -> tuple[Stage2Center, ...]:
    refined: list[Stage2Center] = []
    for center in centers:
        item = _refine_stage2_center(center, segments, min_segment_count=min_segment_count)
        if item is not None:
            refined.append(item)
    return tuple(refined)


def _filter_complex_centers(
    centers: Sequence[Stage2Center],
    min_segment_count: int = _COMPLEX_CENTER_MIN_SEG_COUNT,
) -> list[Stage2Center]:
    return [center for center in centers if center.segment_count >= min_segment_count]


def _detect_overlap_analysis_centers_from_segments(
    *,
    ordered_segments: Sequence[Mapping[str, Any]],
    start_seg_idx: int,
    end_seg_idx: int,
    start_offset: int = 0,
) -> tuple[Stage2Center, ...]:
    window_segments = [
        seg
        for seg in ordered_segments
        if start_seg_idx <= _int(seg.get("idx")) <= end_seg_idx
    ]
    if len(window_segments) < 3:
        return ()

    centers: list[Stage2Center] = []
    offset = max(0, start_offset)
    while offset <= len(window_segments) - 3:
        window = window_segments[offset : offset + 3]
        overlap_low = max(_float(seg.get("low")) for seg in window)
        overlap_high = min(_float(seg.get("high")) for seg in window)
        if overlap_high < overlap_low:
            offset += 1
            continue

        core_segment_indices = tuple(_int(seg.get("idx")) for seg in window)
        evolution_segment_indices = list(core_segment_indices)
        full_low = min(_float(seg.get("low")) for seg in window)
        full_high = max(_float(seg.get("high")) for seg in window)

        next_pos = offset + 3
        while next_pos < len(window_segments):
            next_seg = window_segments[next_pos]
            merge_low = max(overlap_low, _float(next_seg.get("low")))
            merge_high = min(overlap_high, _float(next_seg.get("high")))
            if merge_high < merge_low:
                break
            evolution_segment_indices.append(_int(next_seg.get("idx")))
            full_low = min(full_low, _float(next_seg.get("low")))
            full_high = max(full_high, _float(next_seg.get("high")))
            next_pos += 1

        centers.append(
            Stage2Center(
                start_seg_idx=core_segment_indices[0],
                end_seg_idx=core_segment_indices[-1],
                center_low=overlap_low,
                center_high=overlap_high,
                full_low=full_low,
                full_high=full_high,
                segment_count=len(evolution_segment_indices),
                core_start_seg_idx=core_segment_indices[0],
                core_end_seg_idx=core_segment_indices[-1],
                evolution_start_seg_idx=core_segment_indices[0],
                evolution_end_seg_idx=evolution_segment_indices[-1],
                core_segment_count=3,
                segment_indices=tuple(evolution_segment_indices),
                core_segment_indices=core_segment_indices,
            )
        )
        offset = max(next_pos - 2, offset + 1)
    return tuple(centers)


def _build_overlap_analysis_centers(
    *,
    ordered_segments: Sequence[Mapping[str, Any]],
    start_seg_idx: int,
    end_seg_idx: int,
    fallback_centers: Sequence[Stage2Center],
) -> tuple[Stage2Center, ...]:
    base_centers = tuple(
        _filter_complex_centers(
            _detect_overlap_analysis_centers_from_segments(
                ordered_segments=ordered_segments,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                start_offset=0,
            )
        )
    )
    if base_centers and base_centers[0].start_seg_idx == start_seg_idx:
        shifted_centers = tuple(
            _filter_complex_centers(
                _detect_overlap_analysis_centers_from_segments(
                    ordered_segments=ordered_segments,
                    start_seg_idx=start_seg_idx,
                    end_seg_idx=end_seg_idx,
                    start_offset=1,
                )
            )
        )
        if shifted_centers:
            return shifted_centers
    if base_centers:
        return base_centers
    return tuple(
        center
        for center in sorted(_filter_complex_centers(fallback_centers), key=lambda item: (item.start_seg_idx, item.end_seg_idx))
        if center.segment_count < 9
        if center.start_seg_idx >= start_seg_idx
        if center.end_seg_idx <= end_seg_idx
    )


def _centers_have_disjoint_core_segments(
    left: Stage2Center,
    right: Stage2Center,
) -> bool:
    return set(left.core_segment_indices).isdisjoint(right.core_segment_indices)


def _centers_have_disjoint_segment_indices(
    left: Stage2Center,
    right: Stage2Center,
) -> bool:
    return set(left.segment_indices).isdisjoint(right.segment_indices)


def _range_side_against_center_core(
    *,
    low: float,
    high: float,
    center_low: float,
    center_high: float,
) -> str | None:
    if low >= center_high:
        return "above"
    if high <= center_low:
        return "below"
    return None


def _find_non_reentry_leave_confirmation(
    *,
    left: Stage2Center,
    right: Stage2Center,
    ordered_segments: Sequence[Mapping[str, Any]],
    start_seg_idx: int,
    end_seg_idx: int,
) -> tuple[str, int] | None:
    if right.start_seg_idx <= left.evolution_end_seg_idx:
        return None
    leave_segments = [
        seg
        for seg in ordered_segments
        if start_seg_idx <= _int(seg.get("idx")) <= end_seg_idx
        if left.evolution_end_seg_idx < _int(seg.get("idx")) <= right.core_end_seg_idx
    ]
    if not leave_segments:
        return None

    leave_side: str | None = None
    leave_confirm_seg_idx: int | None = None
    for seg in leave_segments:
        seg_side = _range_side_against_center_core(
            low=_float(seg.get("low")),
            high=_float(seg.get("high")),
            center_low=left.center_low,
            center_high=left.center_high,
        )
        if seg_side is None:
            return None
        if leave_side is None:
            leave_side = seg_side
        elif seg_side != leave_side:
            return None
        leave_confirm_seg_idx = _int(seg.get("idx"))

    right_side = _range_side_against_center_core(
        low=right.center_low,
        high=right.center_high,
        center_low=left.center_low,
        center_high=left.center_high,
    )
    if right_side is None or right_side != leave_side or leave_confirm_seg_idx is None:
        return None
    return leave_side, leave_confirm_seg_idx


def classify_stage2_case(centers: Sequence[Stage2Center]) -> str:
    complex_centers = _filter_complex_centers(centers)
    if any(center.segment_count >= 9 for center in complex_centers):
        return "has_center_ge9"
    if len(complex_centers) > 0:
        return "has_center_without_gt9"
    return "no_center"


def _has_inter_center_overlap(
    centers: Sequence[Stage2Center],
) -> bool:
    ordered = sorted(_filter_complex_centers(centers), key=lambda item: (item.start_seg_idx, item.end_seg_idx))
    for left, right in zip(ordered, ordered[1:]):
        if not _centers_have_disjoint_segment_indices(left, right):
            continue
        if _ranges_overlap(
            low_a=left.full_low,
            high_a=left.full_high,
            low_b=right.full_low,
            high_b=right.full_high,
        ):
            return True
    return False


def build_stage2_flags(
    centers: Sequence[Stage2Center],
    *,
    overlap_override: bool | None = None,
) -> dict[str, Any]:
    complex_centers = _filter_complex_centers(centers)
    has_center = len(complex_centers) > 0
    has_ge9_center = any(center.segment_count >= 9 for center in complex_centers)
    has_overlap = bool(overlap_override) if overlap_override is not None else _has_inter_center_overlap(centers)
    tags: list[str] = []
    if not has_center:
        tags.append("NC")
    if has_ge9_center:
        tags.append("C9+")
    if has_overlap:
        tags.append("OV")
    return {
        "has_center": has_center,
        "no_center": not has_center,
        "has_ge9_center": has_ge9_center,
        "has_inter_center_overlap": has_overlap,
        "tags": tags,
    }


def _filter_centers(centers: Sequence[Stage2Center], start_seg_idx: int, end_seg_idx: int) -> list[Stage2Center]:
    return [
        center
        for center in centers
        if center.start_seg_idx >= start_seg_idx and center.end_seg_idx <= end_seg_idx
    ]


def _find_local_index(segments: Sequence[Mapping[str, Any]], target_seg_idx: int) -> int | None:
    for pos, seg in enumerate(segments):
        if _int(seg.get("idx")) == target_seg_idx:
            return pos
    return None


def _build_adapters_for_prefix(
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    prefix_end_local_idx: int,
) -> tuple[list[_AdapterBi], _AdapterSeg]:
    bi_list = [_AdapterBi(local_idx=idx, source=seg) for idx, seg in enumerate(segments[: prefix_end_local_idx + 1])]
    zss: list[_AdapterZS] = []
    for center in centers:
        local_start = _find_local_index(segments[: prefix_end_local_idx + 1], center.start_seg_idx)
        local_end = _find_local_index(segments[: prefix_end_local_idx + 1], center.end_seg_idx)
        if local_start is None or local_end is None:
            continue
        zss.append(_AdapterZS(center=center, bi_list=bi_list, local_start=local_start, local_end=local_end))
    seg = _AdapterSeg(bi_list=bi_list, zs_list=zss)
    return bi_list, seg


def _detect_bsp1_on_prefix(
    *,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    prefix_end_local_idx: int,
) -> tuple[str, dict[str, Any]] | None:
    if prefix_end_local_idx < 2:
        return None
    bi_list, seg = _build_adapters_for_prefix(segments=segments, centers=centers, prefix_end_local_idx=prefix_end_local_idx)
    last_bi = bi_list[-1]

    # Follow BSPointList.cal_single_bs1point / treat_bsp1 / treat_pz_bsp1 logic.
    if len(seg.zs_lst) > 0:
        last_zs = seg.zs_lst[-1]
        if (
            not last_zs.is_one_bi_zs()
            and last_zs.bi_lst[-1].idx >= seg.end_bi.idx
            and seg.end_bi.idx - last_zs.get_bi_in().idx > 2
        ):
            break_peak, peak_rate = last_zs.out_bi_is_peak(seg.end_bi.idx)
            if not _BSP1_CONFIG.GetBSConfig(seg.is_down()).bs1_peak or break_peak:
                is_diver, divergence_rate = last_zs.is_divergence(
                    _BSP1_CONFIG.GetBSConfig(seg.is_down()),
                    out_bi=seg.end_bi,
                )
                if is_diver:
                    return (
                        "1",
                        {
                            "peak_rate": peak_rate,
                            "divergence_rate": divergence_rate,
                            "last_center": _center_range_text(centers[-1]) if centers else "",
                        },
                    )

    if len(bi_list) >= 3:
        pre_bi = bi_list[-3]
        if last_bi.seg_idx == pre_bi.seg_idx and last_bi.dir == seg.dir:
            if not (last_bi.is_down() and last_bi._low() > pre_bi._low()) and not (
                last_bi.is_up() and last_bi._high() < pre_bi._high()
            ):
                in_metric = pre_bi.cal_macd_metric(_BSP1_CONFIG.GetBSConfig(seg.is_down()).macd_algo, is_reverse=False)
                out_metric = last_bi.cal_macd_metric(_BSP1_CONFIG.GetBSConfig(seg.is_down()).macd_algo, is_reverse=True)
                divergence_rate = out_metric / max(in_metric, 1e-7)
                if out_metric <= _BSP1_CONFIG.GetBSConfig(seg.is_down()).divergence_rate * in_metric:
                    return (
                        "1p",
                        {
                            "divergence_rate": divergence_rate,
                            "pre_bi_source_idx": pre_bi.source_idx,
                            "last_bi_source_idx": last_bi.source_idx,
                        },
                    )
    return None


def detect_first_bs_point_completion(
    *,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    start_seg_idx: int,
    end_seg_idx: int,
    expected_bsp_side: str | None = None,
) -> CompletionSignal | None:
    window_segments = [seg for seg in segments if start_seg_idx <= _int(seg.get("idx")) <= end_seg_idx]
    if len(window_segments) < 3:
        return None
    window_centers = _filter_centers(_filter_complex_centers(centers), start_seg_idx, end_seg_idx)
    for prefix_end_local_idx in range(2, len(window_segments)):
        prefix_end_seg_idx = _int(window_segments[prefix_end_local_idx].get("idx"))
        prefix_centers = _filter_centers(window_centers, start_seg_idx, prefix_end_seg_idx)
        result = _detect_bsp1_on_prefix(
            segments=window_segments,
            centers=prefix_centers,
            prefix_end_local_idx=prefix_end_local_idx,
        )
        if result is None:
            continue
        bsp_type, detail = result
        bsp_side = "buy" if str(window_segments[prefix_end_local_idx].get("dir") or "").upper().strip() == "DOWN" else "sell"
        if expected_bsp_side is not None and bsp_side != expected_bsp_side:
            continue
        boundary = snap_completion_to_boundary(
            segments=window_segments,
            completion_seg_idx=prefix_end_seg_idx,
            reason="first_bs_point",
        )
        return CompletionSignal(
            reason="first_bs_point",
            completion_seg_idx=prefix_end_seg_idx,
            boundary_seg_idx=boundary,
            related_center_ranges=tuple(_center_range_text(center) for center in prefix_centers[-2:]),
            detail={"bsp_type": bsp_type, "bsp_side": bsp_side, **detail},
        )
    return None


def detect_center_expansion_gt9(
    *,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    start_seg_idx: int,
    end_seg_idx: int,
) -> CompletionSignal | None:
    # Historical name kept for compatibility; the active rule is ge9 (>=9 seg),
    # not strict gt9 (>9 seg).
    relevant_centers = _filter_centers(_filter_complex_centers(centers), start_seg_idx, end_seg_idx)
    for center in relevant_centers:
        if center.segment_count < 9:
            continue
        completion_seg_idx = min(center.evolution_end_seg_idx, end_seg_idx)
        boundary = snap_completion_to_boundary(
            segments=[seg for seg in segments if start_seg_idx <= _int(seg.get("idx")) <= end_seg_idx],
            completion_seg_idx=completion_seg_idx,
            reason="center_expansion_gt9",
        )
        return CompletionSignal(
            reason="center_expansion_gt9",
            completion_seg_idx=completion_seg_idx,
            boundary_seg_idx=boundary,
            related_center_ranges=(_center_range_text(center),),
            detail={"segment_count": center.segment_count},
        )
    return None


def _center_first_direction(
    center: Stage2Center,
    segments: Sequence[Mapping[str, Any]],
) -> str:
    for seg in segments:
        if _int(seg.get("idx")) == center.core_start_seg_idx:
            return str(seg.get("dir") or "").upper().strip()
    return ""


def _find_extreme_outside_center_band(
    *,
    segments: Sequence[Mapping[str, Any]],
    from_seg_idx: int,
    to_seg_idx: int,
    center_low: float,
    center_high: float,
    side: str,
) -> tuple[int, int | None] | None:
    active = False
    best_idx: int | None = None
    best_value: float | None = None

    for seg in segments:
        seg_idx = _int(seg.get("idx"))
        if seg_idx < from_seg_idx or seg_idx > to_seg_idx:
            continue
        seg_low = _float(seg.get("low"))
        seg_high = _float(seg.get("high"))
        hits_up = seg_high > center_high
        hits_down = seg_low < center_low
        hits_target = hits_up if side == "up" else hits_down
        hits_opposite = hits_down if side == "up" else hits_up
        probe_value = seg_high if side == "up" else seg_low

        if not active:
            if hits_target:
                active = True
                best_idx = seg_idx
                best_value = probe_value
            continue

        if side == "up":
            if probe_value > float(best_value):
                best_idx = seg_idx
                best_value = probe_value
        else:
            if probe_value < float(best_value):
                best_idx = seg_idx
                best_value = probe_value

        if hits_opposite:
            return (best_idx if best_idx is not None else seg_idx), seg_idx

    if active and best_idx is not None:
        return best_idx, None
    return None


def _find_second_boundary_for_ge9_center(
    *,
    center: Stage2Center,
    segments: Sequence[Mapping[str, Any]],
    end_seg_idx: int,
) -> int | None:
    seg_by_idx = {_int(seg.get("idx")): seg for seg in segments}
    core_end_seg = seg_by_idx.get(center.core_end_seg_idx)
    if core_end_seg is None:
        return None
    first_dir = str(core_end_seg.get("dir") or "").upper().strip()
    search_end = min(center.evolution_end_seg_idx, end_seg_idx)

    if first_dir == "UP":
        breakout_level = _float(core_end_seg.get("high"))
        candidate_idx: int | None = None
        candidate_low: float | None = None
        for seg in segments:
            seg_idx = _int(seg.get("idx"))
            if seg_idx <= center.core_end_seg_idx or seg_idx > search_end:
                continue
            seg_dir = str(seg.get("dir") or "").upper().strip()
            if seg_dir == "DOWN":
                seg_low = _float(seg.get("low"))
                if candidate_idx is None or seg_low < float(candidate_low):
                    candidate_idx = seg_idx
                    candidate_low = seg_low
            elif seg_dir == "UP" and candidate_idx is not None:
                if _float(seg.get("high")) > breakout_level:
                    return candidate_idx
        return candidate_idx

    if first_dir == "DOWN":
        breakout_level = _float(core_end_seg.get("low"))
        candidate_idx = None
        candidate_high: float | None = None
        for seg in segments:
            seg_idx = _int(seg.get("idx"))
            if seg_idx <= center.core_end_seg_idx or seg_idx > search_end:
                continue
            seg_dir = str(seg.get("dir") or "").upper().strip()
            if seg_dir == "UP":
                seg_high = _float(seg.get("high"))
                if candidate_idx is None or seg_high > float(candidate_high):
                    candidate_idx = seg_idx
                    candidate_high = seg_high
            elif seg_dir == "DOWN" and candidate_idx is not None:
                if _float(seg.get("low")) < breakout_level:
                    return candidate_idx
        return candidate_idx
    return None


def _find_first_boundary_for_down_center(
    *,
    center: Stage2Center,
    segments: Sequence[Mapping[str, Any]],
    start_seg_idx: int,
    end_seg_idx: int,
) -> int | None:
    search_end = min(center.evolution_end_seg_idx, end_seg_idx)
    search_start = max(start_seg_idx, center.core_end_seg_idx + 1)
    candidate_idx: int | None = None
    candidate_low: float | None = None
    for seg in segments:
        seg_idx = _int(seg.get("idx"))
        if seg_idx < search_start or seg_idx > search_end:
            continue
        seg_dir = str(seg.get("dir") or "").upper().strip()
        if seg_dir == "DOWN" and _float(seg.get("low")) < center.center_low:
            seg_low = _float(seg.get("low"))
            if candidate_idx is None or seg_low < float(candidate_low):
                candidate_idx = seg_idx
                candidate_low = seg_low
        elif seg_dir == "UP" and candidate_idx is not None and _float(seg.get("high")) > center.center_high:
            return candidate_idx
    return candidate_idx


def _find_second_boundary_for_down_center(
    *,
    center: Stage2Center,
    segments: Sequence[Mapping[str, Any]],
    first_boundary: int,
    end_seg_idx: int,
) -> int | None:
    search_end = min(center.evolution_end_seg_idx, end_seg_idx)
    candidate_idx: int | None = None
    candidate_high: float | None = None
    for seg in segments:
        seg_idx = _int(seg.get("idx"))
        if seg_idx <= first_boundary or seg_idx > search_end:
            continue
        seg_dir = str(seg.get("dir") or "").upper().strip()
        if seg_dir == "UP" and _float(seg.get("high")) > center.center_high:
            seg_high = _float(seg.get("high"))
            if candidate_idx is None or seg_high > float(candidate_high):
                candidate_idx = seg_idx
                candidate_high = seg_high
        elif seg_dir == "DOWN" and candidate_idx is not None and _float(seg.get("low")) < center.center_low:
            return candidate_idx
    return candidate_idx


def _extend_ge9_boundary_with_innovation(
    *,
    segments: Sequence[Mapping[str, Any]],
    boundary_idx: int,
    side: str,
    end_seg_idx: int,
) -> int:
    best_idx = boundary_idx
    best_high = None
    best_low = None
    for seg in segments:
        seg_idx = _int(seg.get("idx"))
        if seg_idx < boundary_idx or seg_idx > end_seg_idx:
            continue
        if side == "up":
            seg_high = _float(seg.get("high"))
            if best_high is None:
                best_high = seg_high
            if seg_high >= best_high:
                best_high = seg_high
                best_idx = seg_idx
        else:
            seg_low = _float(seg.get("low"))
            if best_low is None:
                best_low = seg_low
            if seg_low <= best_low:
                best_low = seg_low
                best_idx = seg_idx
    return best_idx


def _split_ge9_entry_if_needed(
    *,
    center: Stage2Center,
    segments: Sequence[Mapping[str, Any]],
    cursor: int,
    end_seg_idx: int,
) -> tuple[L0TrendBlock | None, int]:
    seg_by_idx = {_int(seg.get("idx")): seg for seg in segments}
    start_seg = seg_by_idx.get(center.core_start_seg_idx)
    if start_seg is None:
        return None, cursor
    return None, cursor


def _build_ge9_center_extreme_signals(
    *,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    start_seg_idx: int,
    end_seg_idx: int,
) -> tuple[CompletionSignal, ...]:
    relevant_centers = [
        center
        for center in _filter_complex_centers(centers)
        if center.evolution_end_seg_idx >= start_seg_idx and center.start_seg_idx <= end_seg_idx
        if center.segment_count >= 9
    ]
    if not relevant_centers:
        return ()
    center = relevant_centers[0]
    seg_by_idx = {_int(seg.get("idx")): seg for seg in segments}
    core_end_seg = seg_by_idx.get(center.core_end_seg_idx)
    if core_end_seg is None:
        return ()

    first_dir = str(core_end_seg.get("dir") or "").upper().strip()
    if first_dir == "UP":
        first_side = "up"
    elif first_dir == "DOWN":
        first_side = "down"
    else:
        return ()

    signals: list[CompletionSignal] = []
    if first_side == "up":
        if center.core_end_seg_idx >= start_seg_idx and center.core_end_seg_idx < end_seg_idx:
            signals.append(
                CompletionSignal(
                    reason="ge9_center_extreme_swing",
                    completion_seg_idx=center.core_end_seg_idx,
                    boundary_seg_idx=center.core_end_seg_idx,
                    related_center_ranges=(_center_range_text(center),),
                    detail={
                        "extreme_side": first_side,
                        "center_segment_count": center.segment_count,
                        "center_range": [center.center_low, center.center_high],
                        "from_core_end": True,
                    },
                )
            )
        second_boundary = _find_second_boundary_for_ge9_center(
            center=center,
            segments=segments,
            end_seg_idx=end_seg_idx,
        )
        if second_boundary is not None and second_boundary >= start_seg_idx and second_boundary <= end_seg_idx:
            second_boundary = _extend_ge9_boundary_with_innovation(
                segments=segments,
                boundary_idx=second_boundary,
                side="down",
                end_seg_idx=min(center.evolution_end_seg_idx, end_seg_idx),
            )
            if not signals or second_boundary > signals[-1].boundary_seg_idx:
                signals.append(
                    CompletionSignal(
                        reason="ge9_center_extreme_swing",
                        completion_seg_idx=second_boundary,
                        boundary_seg_idx=second_boundary,
                        related_center_ranges=(_center_range_text(center),),
                        detail={
                            "extreme_side": "down",
                            "center_segment_count": center.segment_count,
                            "center_range": [center.center_low, center.center_high],
                        },
                    )
                )
    else:
        first_boundary = _find_first_boundary_for_down_center(
            center=center,
            segments=segments,
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
        )
        if first_boundary is not None and first_boundary >= start_seg_idx and first_boundary <= end_seg_idx:
            signals.append(
                CompletionSignal(
                    reason="ge9_center_extreme_swing",
                    completion_seg_idx=first_boundary,
                    boundary_seg_idx=first_boundary,
                    related_center_ranges=(_center_range_text(center),),
                    detail={
                        "extreme_side": "down",
                        "center_segment_count": center.segment_count,
                        "center_range": [center.center_low, center.center_high],
                    },
                )
            )
            second_boundary = _find_second_boundary_for_down_center(
                center=center,
                segments=segments,
                first_boundary=first_boundary,
                end_seg_idx=end_seg_idx,
            )
            if second_boundary is not None and second_boundary > first_boundary and second_boundary <= end_seg_idx:
                second_boundary = _extend_ge9_boundary_with_innovation(
                    segments=segments,
                    boundary_idx=second_boundary,
                    side="up",
                    end_seg_idx=min(center.evolution_end_seg_idx, end_seg_idx),
                )
                signals.append(
                    CompletionSignal(
                        reason="ge9_center_extreme_swing",
                        completion_seg_idx=second_boundary,
                        boundary_seg_idx=second_boundary,
                        related_center_ranges=(_center_range_text(center),),
                        detail={
                            "extreme_side": "up",
                            "center_segment_count": center.segment_count,
                            "center_range": [center.center_low, center.center_high],
                        },
                    )
                )

    return tuple(signals)


def _split_has_center_ge9_case(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    ordered_segments: Sequence[Mapping[str, Any]],
    complex_centers: Sequence[Stage2Center],
) -> tuple[tuple[L0TrendBlock, ...], tuple[CompletionSignal, ...]] | None:
    """
    固化 >=9 seg 中枢的阶段二流程：
    1. 按时间顺序定位 ge9 centers
    2. 骨架先视为 zs1 + 连接走势 + zs2 ...
    3. 仅在每个 ge9 center 内部按极值 swing 拆分
    4. 中枢尾段并回连接走势或最后尾段
    5. 最后再做增量式合法化修正（最少 3 seg、奇数长度）
    """
    blocks: list[L0TrendBlock] = []
    signals: list[CompletionSignal] = []
    cursor = start_seg_idx
    ge9_centers = [
        center
        for center in _filter_centers(complex_centers, cursor, end_seg_idx)
        if center.segment_count >= 9
    ]
    ge9_centers.sort(key=lambda item: (item.start_seg_idx, item.evolution_end_seg_idx))

    for center_idx, center in enumerate(ge9_centers):
        if center.evolution_end_seg_idx < cursor:
            continue
        entry_block, next_cursor = _split_ge9_entry_if_needed(
            center=center,
            segments=ordered_segments,
            cursor=cursor,
            end_seg_idx=end_seg_idx,
        )
        if entry_block is not None:
            blocks.append(entry_block)
            cursor = next_cursor
        ge9_signals = _build_ge9_center_extreme_signals(
            segments=ordered_segments,
            centers=(center,),
            start_seg_idx=cursor,
            end_seg_idx=min(center.evolution_end_seg_idx, end_seg_idx),
        )
        if not ge9_signals:
            break

        appended_count = 0
        for signal in ge9_signals:
            boundary = max(signal.boundary_seg_idx, cursor)
            if boundary >= end_seg_idx or boundary < cursor:
                continue
            blocks.append(
                L0TrendBlock(
                    start_seg_idx=cursor,
                    end_seg_idx=boundary,
                    completion_reason=signal.reason,
                )
            )
            signals.append(signal)
            cursor = boundary + 1
            appended_count += 1

        if appended_count == 0:
            break

        if center_idx < len(ge9_centers) - 1:
            next_center = ge9_centers[center_idx + 1]
            connector_end = min(next_center.start_seg_idx - 1, end_seg_idx)
            if cursor <= connector_end:
                blocks.append(
                    L0TrendBlock(
                        start_seg_idx=cursor,
                        end_seg_idx=connector_end,
                        completion_reason="ge9_center_connection_merge",
                    )
                )
            cursor = max(connector_end + 1, next_center.start_seg_idx)
        else:
            if cursor <= end_seg_idx:
                blocks.append(
                    L0TrendBlock(
                        start_seg_idx=cursor,
                        end_seg_idx=end_seg_idx,
                        completion_reason="open_end",
                    )
                )
            cursor = end_seg_idx + 1
            break

    if not blocks:
        return None
    return _normalize_stage2_partition(
        start_seg_idx=start_seg_idx,
        end_seg_idx=end_seg_idx,
        blocks=blocks,
        signals=signals,
    )


def _find_first_overlap_center_pair(
    *,
    centers: Sequence[Stage2Center],
    start_seg_idx: int,
    end_seg_idx: int,
) -> tuple[Stage2Center, Stage2Center] | None:
    ordered = [
        center
        for center in sorted(_filter_complex_centers(centers), key=lambda item: (item.start_seg_idx, item.end_seg_idx))
        if center.segment_count < 9
        if center.start_seg_idx >= start_seg_idx
        if center.end_seg_idx <= end_seg_idx
    ]
    for left, right in zip(ordered, ordered[1:]):
        if not _centers_have_disjoint_segment_indices(left, right):
            continue
        if _ranges_overlap(
            low_a=left.full_low,
            high_a=left.full_high,
            low_b=right.full_low,
            high_b=right.full_high,
        ):
            return left, right
    return None


def _find_first_relaxed_overlap_center_pair(
    *,
    centers: Sequence[Stage2Center],
    start_seg_idx: int,
    end_seg_idx: int,
    min_center_segment_count: int = _COMPLEX_CENTER_MIN_SEG_COUNT,
) -> tuple[Stage2Center, Stage2Center] | None:
    relevant = [
        center
        for center in sorted(
            _filter_complex_centers(centers, min_center_segment_count),
            key=lambda item: (item.start_seg_idx, item.end_seg_idx),
        )
        if center.segment_count < 9
        if center.start_seg_idx >= start_seg_idx
        if center.end_seg_idx <= end_seg_idx
    ]
    for left, right in zip(relevant, relevant[1:]):
        if _ranges_overlap(
            low_a=left.full_low,
            high_a=left.full_high,
            low_b=right.full_low,
            high_b=right.full_high,
        ):
            return left, right
    return None


def _find_first_overlap_transition_pair(
    *,
    centers: Sequence[Stage2Center],
    ordered_segments: Sequence[Mapping[str, Any]],
    start_seg_idx: int,
    end_seg_idx: int,
    min_center_segment_count: int = _COMPLEX_CENTER_MIN_SEG_COUNT,
    allow_relaxed_transition: bool = False,
) -> OverlapTransition | None:
    relevant = [
        center
        for center in sorted(
            _filter_complex_centers(centers, min_center_segment_count),
            key=lambda item: (item.start_seg_idx, item.end_seg_idx),
        )
        if center.segment_count < 9
        if center.start_seg_idx >= start_seg_idx
        if center.end_seg_idx <= end_seg_idx
    ]
    for left, right in zip(relevant, relevant[1:]):
        if not _centers_have_disjoint_segment_indices(left, right):
            continue
        overlap_low = max(left.full_low, right.full_low)
        overlap_high = min(left.full_high, right.full_high)
        if not _ranges_overlap(
            low_a=left.full_low,
            high_a=left.full_high,
            low_b=right.full_low,
            high_b=right.full_high,
        ):
            continue
        leave_confirmation = _find_non_reentry_leave_confirmation(
            left=left,
            right=right,
            ordered_segments=ordered_segments,
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
        )
        if leave_confirmation is None:
            if not allow_relaxed_transition:
                continue
            leave_side = "relaxed"
            leave_confirm_seg_idx = right.start_seg_idx
            balance_confirm_seg_idx = right.start_seg_idx
            return OverlapTransition(
                left=left,
                right=right,
                overlap_low=overlap_low,
                overlap_high=overlap_high,
                leave_confirm_seg_idx=leave_confirm_seg_idx,
                leave_side=leave_side,
                balance_confirm_seg_idx=balance_confirm_seg_idx,
            )
        leave_side, leave_confirm_seg_idx = leave_confirmation
        balance_confirm_seg_idx = _has_post_overlap_balance(
            segments=ordered_segments,
            overlap_low=overlap_low,
            overlap_high=overlap_high,
            from_seg_idx=right.start_seg_idx,
            end_seg_idx=end_seg_idx,
        )
        if balance_confirm_seg_idx is None:
            if not allow_relaxed_transition:
                continue
            balance_confirm_seg_idx = right.start_seg_idx
        return OverlapTransition(
            left=left,
            right=right,
            overlap_low=overlap_low,
            overlap_high=overlap_high,
            leave_confirm_seg_idx=leave_confirm_seg_idx,
            leave_side=leave_side,
            balance_confirm_seg_idx=balance_confirm_seg_idx,
        )
    return None


def _reserve_overlap_startup_if_needed(
    *,
    cursor: int,
    center_start_seg_idx: int,
    end_seg_idx: int,
) -> tuple[L0TrendBlock | None, int]:
    if center_start_seg_idx != cursor:
        return None, cursor
    startup_end = min(cursor + 2, end_seg_idx)
    if startup_end - cursor + 1 < 3:
        return None, cursor
    return (
        L0TrendBlock(
            start_seg_idx=cursor,
            end_seg_idx=startup_end,
            completion_reason="overlap_preceding_trend",
        ),
        startup_end + 1,
    )


def _split_overlap_center_case(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    ordered_segments: Sequence[Mapping[str, Any]],
    complex_centers: Sequence[Stage2Center],
    min_center_segment_count: int = _COMPLEX_CENTER_MIN_SEG_COUNT,
    allow_relaxed_transition: bool = False,
) -> tuple[tuple[L0TrendBlock, ...], tuple[CompletionSignal, ...]] | None:
    """
    固化“无 ge9，但中枢 full-range 重叠”的专属流程：
    1. 顺序定位第一个 overlap center pair
    2. 以前一段走势到 next-center.start-1 为前段
    3. 以 next-center.start..next-center.end 为中枢段
    4. 中枢结束后进入下一段；后续若再出现 overlap，重复同流程
    5. 最后走增量式合法化修正（最少 3 seg、奇数长度）
    """
    blocks: list[L0TrendBlock] = []
    signals: list[CompletionSignal] = []
    cursor = start_seg_idx

    while cursor <= end_seg_idx:
        transition = _find_first_overlap_transition_pair(
            centers=complex_centers,
            ordered_segments=ordered_segments,
            start_seg_idx=cursor,
            end_seg_idx=end_seg_idx,
            min_center_segment_count=min_center_segment_count,
            allow_relaxed_transition=allow_relaxed_transition,
        )
        if transition is None:
            break

        left = transition.left
        right = transition.right
        center_start = max(right.start_seg_idx, cursor)
        prev_end = center_start - 1
        if prev_end >= cursor:
            blocks.append(
                L0TrendBlock(
                    start_seg_idx=cursor,
                    end_seg_idx=prev_end,
                    completion_reason="overlap_preceding_trend",
                )
            )

        center_end = min(right.end_seg_idx, end_seg_idx)
        if center_end < center_start:
            break
        blocks.append(
            L0TrendBlock(
                start_seg_idx=center_start,
                end_seg_idx=center_end,
                completion_reason="overlap_center_block",
            )
        )
        signals.append(
            CompletionSignal(
                reason="inter_center_overlap_transition",
                completion_seg_idx=right.start_seg_idx,
                boundary_seg_idx=right.start_seg_idx,
                related_center_ranges=(_center_range_text(left), _center_range_text(right)),
                detail={
                    "overlap_low": transition.overlap_low,
                    "overlap_high": transition.overlap_high,
                    "transition_center": _center_range_text(right),
                    "leave_confirm_seg_idx": transition.leave_confirm_seg_idx,
                    "leave_side": transition.leave_side,
                    "balance_confirm_seg_idx": transition.balance_confirm_seg_idx,
                },
            )
        )
        cursor = center_end + 1

    if cursor <= end_seg_idx:
        blocks.append(
            L0TrendBlock(
                start_seg_idx=cursor,
                end_seg_idx=end_seg_idx,
                completion_reason="open_end",
            )
        )

    if not blocks:
        return None

    return tuple(blocks), tuple(signals)


def _build_completion_signal_partition(
    *,
    start_seg_idx: int,
    end_seg_idx: int,
    ordered_segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    stage2_case: str,
    expected_bsp_side: str | None = None,
) -> tuple[tuple[L0TrendBlock, ...], tuple[CompletionSignal, ...], bool]:
    blocks: list[L0TrendBlock] = []
    signals: list[CompletionSignal] = []
    cursor = start_seg_idx
    current_stage2_case = stage2_case

    while cursor <= end_seg_idx:
        signal = detect_first_completion_signal(
            segments=ordered_segments,
            centers=centers,
            start_seg_idx=cursor,
            end_seg_idx=end_seg_idx,
            expected_bsp_side=expected_bsp_side,
            stage2_case=current_stage2_case,
        )
        if signal is None or signal.boundary_seg_idx >= end_seg_idx:
            blocks.append(
                L0TrendBlock(
                    start_seg_idx=cursor,
                    end_seg_idx=end_seg_idx,
                    completion_reason="open_end",
                )
            )
            normalized_blocks, normalized_signals = _normalize_stage2_partition(
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                blocks=blocks,
                signals=signals,
            )
            return normalized_blocks, normalized_signals, True

        boundary = max(signal.boundary_seg_idx, cursor)
        blocks.append(
            L0TrendBlock(
                start_seg_idx=cursor,
                end_seg_idx=boundary,
                completion_reason=signal.reason,
            )
        )
        signals.append(signal)
        if signal.reason == "first_bs_point":
            bsp_side = str(signal.detail.get("bsp_side") or "").lower()
            if bsp_side == "buy":
                expected_bsp_side = "sell"
            elif bsp_side == "sell":
                expected_bsp_side = "buy"
        cursor = boundary + 1
        if cursor > end_seg_idx:
            break

    normalized_blocks, normalized_signals = _normalize_stage2_partition(
        start_seg_idx=start_seg_idx,
        end_seg_idx=end_seg_idx,
        blocks=blocks,
        signals=signals,
    )
    return normalized_blocks, normalized_signals, False


def _has_post_overlap_balance(
    *,
    segments: Sequence[Mapping[str, Any]],
    overlap_low: float,
    overlap_high: float,
    from_seg_idx: int,
    end_seg_idx: int,
) -> int | None:
    for seg in segments:
        seg_idx = _int(seg.get("idx"))
        if seg_idx < from_seg_idx or seg_idx > end_seg_idx:
            continue
        seg_low = _float(seg.get("low"))
        seg_high = _float(seg.get("high"))
        if _ranges_overlap(
            low_a=seg_low,
            high_a=seg_high,
            low_b=overlap_low,
            high_b=overlap_high,
        ):
            return seg_idx
    return None


def detect_inter_center_full_range_overlap_then_balance(
    *,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    start_seg_idx: int,
    end_seg_idx: int,
) -> CompletionSignal | None:
    transition = _find_first_overlap_transition_pair(
        centers=centers,
        ordered_segments=segments,
        start_seg_idx=start_seg_idx,
        end_seg_idx=end_seg_idx,
    )
    if transition is not None:
        split_seg_idx = transition.right.start_seg_idx
        return CompletionSignal(
            reason="inter_center_full_range_overlap_then_balance",
            completion_seg_idx=split_seg_idx,
            boundary_seg_idx=split_seg_idx,
            related_center_ranges=(_center_range_text(transition.left), _center_range_text(transition.right)),
            detail={
                "overlap_low": transition.overlap_low,
                "overlap_high": transition.overlap_high,
                "leave_confirm_seg_idx": transition.leave_confirm_seg_idx,
                "leave_side": transition.leave_side,
                "balance_confirm_seg_idx": transition.balance_confirm_seg_idx,
            },
        )
    return None


def _local_extreme(
    *,
    segments: Sequence[Mapping[str, Any]],
    completion_seg_idx: int,
    use_high: bool,
    radius: int,
) -> int:
    if not segments:
        return completion_seg_idx
    positions = { _int(seg.get("idx")): pos for pos, seg in enumerate(segments) }
    pos = positions.get(completion_seg_idx)
    if pos is None:
        return completion_seg_idx
    start = max(0, pos - radius)
    end = min(len(segments), pos + radius + 1)
    window = segments[start:end]
    if not window:
        return completion_seg_idx
    best = max(window, key=lambda item: _float(item.get("high"))) if use_high else min(window, key=lambda item: _float(item.get("low")))
    return _int(best.get("idx"))


def snap_completion_to_boundary(
    *,
    segments: Sequence[Mapping[str, Any]],
    completion_seg_idx: int,
    reason: str,
) -> int:
    positions = {_int(seg.get("idx")): seg for seg in segments}
    target = positions.get(completion_seg_idx)
    if target is None:
        return completion_seg_idx
    direction = str(target.get("dir") or "").upper().strip()
    if reason == "inter_center_full_range_overlap_then_balance":
        use_high = direction == "UP"
        return _local_extreme(segments=segments, completion_seg_idx=completion_seg_idx, use_high=use_high, radius=3)
    use_high = direction == "UP"
    return _local_extreme(segments=segments, completion_seg_idx=completion_seg_idx, use_high=use_high, radius=2)


def detect_first_completion_signal(
    *,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    start_seg_idx: int,
    end_seg_idx: int,
    expected_bsp_side: str | None = None,
    stage2_case: str = "no_center",
) -> CompletionSignal | None:
    if stage2_case == "has_center_ge9":
        candidates = [
            detect_center_expansion_gt9(
                segments=segments,
                centers=centers,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
            ),
            detect_inter_center_full_range_overlap_then_balance(
                segments=segments,
                centers=centers,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
            ),
        ]
    else:
        candidates = [
            detect_first_bs_point_completion(
                segments=segments,
                centers=centers,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                expected_bsp_side=expected_bsp_side,
            ),
            detect_inter_center_full_range_overlap_then_balance(
                segments=segments,
                centers=centers,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
            ),
            detect_center_expansion_gt9(
                segments=segments,
                centers=centers,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
            ),
        ]
    valid = [item for item in candidates if item is not None]
    if not valid:
        return None
    return min(valid, key=lambda item: (item.completion_seg_idx, item.boundary_seg_idx))


def split_complex_group_stage2(
    *,
    group_label: str,
    segments: Sequence[Mapping[str, Any]],
    centers: Sequence[Stage2Center],
    stage1_decision: str,
    all_segments: Sequence[Mapping[str, Any]] | None = None,
) -> Stage2GroupResult:
    ordered_segments = sorted(segments, key=lambda item: _int(item.get("idx")))
    reference_segments = sorted((all_segments or segments), key=lambda item: _int(item.get("idx")))
    start_seg_idx = _int(ordered_segments[0].get("idx"))
    end_seg_idx = _int(ordered_segments[-1].get("idx"))
    effective_centers = _build_effective_centers(centers, reference_segments)
    complex_centers = tuple(_filter_complex_centers(effective_centers))
    stage2_case = classify_stage2_case(complex_centers)
    current_stage2_case = stage2_case
    overlap_analysis_centers: tuple[Stage2Center, ...] = ()
    overlap_override: bool | None = None
    display_centers: tuple[Stage2Center, ...] = complex_centers
    if stage2_case == "has_center_without_gt9":
        overlap_analysis_centers = _build_overlap_analysis_centers(
            ordered_segments=ordered_segments,
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            fallback_centers=complex_centers,
        )
        if overlap_analysis_centers:
            overlap_override = (
                _find_first_overlap_transition_pair(
                    centers=overlap_analysis_centers,
                    ordered_segments=ordered_segments,
                    start_seg_idx=start_seg_idx,
                    end_seg_idx=end_seg_idx,
                )
                is not None
            )
            if overlap_override:
                display_centers = overlap_analysis_centers
    stage2_flags = build_stage2_flags(
        complex_centers,
        overlap_override=overlap_override,
    )
    blocks: list[L0TrendBlock] = []
    signals: list[CompletionSignal] = []
    cursor = start_seg_idx
    if stage1_decision != "split":
        block = L0TrendBlock(
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            completion_reason="no_split_passthrough",
        )
        return Stage2GroupResult(
            group_label=group_label,
            stage1_decision=stage1_decision,
            stage2_case=stage2_case,
            stage2_flags=stage2_flags,
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            segment_count=len(ordered_segments),
            overlap_center_count=len(display_centers),
            blocks=(block,),
            completion_signals=(),
            remaining_open_block=False,
            centers=display_centers,
        )

    # For groups without overlap centers, keep the whole window as a completed
    # trend. Only short-center groups that still show overlap may split.
    if current_stage2_case == "no_center":
        block = L0TrendBlock(
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            completion_reason="open_end",
        )
        return Stage2GroupResult(
            group_label=group_label,
            stage1_decision=stage1_decision,
            stage2_case=stage2_case,
            stage2_flags=stage2_flags,
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            segment_count=len(ordered_segments),
            overlap_center_count=len(display_centers),
            blocks=(block,),
            completion_signals=(),
            remaining_open_block=False,
            centers=display_centers,
        )

    if current_stage2_case == "has_center_without_gt9":
        relaxed_centers = _build_effective_centers(
            centers,
            reference_segments,
            min_segment_count=3,
        )
        split_start: int | None = None
        split_start_mode = "none"
        suppress_overlap = False
        # Priority rule:
        # Once any two centers have full-range overlap, split from the second
        # center start immediately.
        priority_overlap_pair = _find_first_relaxed_overlap_center_pair(
            centers=relaxed_centers,
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            min_center_segment_count=3,
        )
        if priority_overlap_pair is not None:
            _, priority_right = priority_overlap_pair
            split_start = priority_right.start_seg_idx
            split_start_mode = "any_two_center_full_overlap_right_center_start"

        ge9_overlap_center = next(
            (
                center
                for center in overlap_analysis_centers
                if center.segment_count >= 9
                and center.start_seg_idx >= start_seg_idx
                and center.end_seg_idx <= end_seg_idx
            ),
                None,
        )
        if split_start is None and ge9_overlap_center is not None:
            split_start = ge9_overlap_center.core_end_seg_idx + 1
            split_start_mode = "ge9_overlap_core_end_plus_one"
        elif split_start is None:
            overlap_transition = _find_first_overlap_transition_pair(
                centers=relaxed_centers,
                ordered_segments=ordered_segments,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                min_center_segment_count=3,
                allow_relaxed_transition=False,
            )
            if overlap_transition is not None:
                split_start = overlap_transition.right.start_seg_idx
                split_start_mode = "overlap_transition_right_center_start"
            else:
                overlap_pair = _find_first_relaxed_overlap_center_pair(
                    centers=relaxed_centers,
                    start_seg_idx=start_seg_idx,
                    end_seg_idx=end_seg_idx,
                    min_center_segment_count=3,
                )
                if overlap_pair is not None:
                    left, right = overlap_pair
                    if left.start_seg_idx == start_seg_idx and right.start_seg_idx <= left.end_seg_idx + 1:
                        suppress_overlap = True
                    else:
                        split_start = right.start_seg_idx
                        split_start_mode = "relaxed_overlap_right_center_start"

        if split_start is not None and split_start <= start_seg_idx:
            split_start = None
            split_start_mode = "none"
        if split_start is not None and split_start > end_seg_idx:
            split_start = None
            split_start_mode = "none"

        if split_start is None and split_start_mode == "none":
            overlap_transition_relaxed = _find_first_overlap_transition_pair(
                centers=relaxed_centers,
                ordered_segments=ordered_segments,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                min_center_segment_count=3,
                allow_relaxed_transition=True,
            )
            if overlap_transition_relaxed is not None:
                split_start = overlap_transition_relaxed.right.start_seg_idx
                split_start_mode = "relaxed_overlap_transition_right_center_start"

        if split_start is not None and split_start > end_seg_idx:
            split_start = None
            split_start_mode = "none"

        if split_start is None or split_start > end_seg_idx:
            result_flags = dict(stage2_flags)
            result_centers = complex_centers
            result_flags["overlap_split_start_mode"] = split_start_mode
            if suppress_overlap:
                result_flags["has_inter_center_overlap"] = False
                tags = [tag for tag in (result_flags.get("tags") or []) if tag != "OV"]
                result_flags["tags"] = tags
            block = L0TrendBlock(
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                completion_reason="open_end",
            )
            return Stage2GroupResult(
                group_label=group_label,
                stage1_decision=stage1_decision,
                stage2_case=stage2_case,
                stage2_flags=result_flags,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                segment_count=len(ordered_segments),
                overlap_center_count=len(result_centers),
                blocks=(block,),
                completion_signals=(),
                remaining_open_block=False,
                centers=result_centers,
            )

        if split_start - start_seg_idx < 3:
            result_flags = dict(stage2_flags)
            result_centers = complex_centers
            result_flags["overlap_split_start_mode"] = split_start_mode
            if suppress_overlap:
                result_flags["has_inter_center_overlap"] = False
                tags = [tag for tag in (result_flags.get("tags") or []) if tag != "OV"]
                result_flags["tags"] = tags
            block = L0TrendBlock(
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                completion_reason="open_end",
            )
            return Stage2GroupResult(
                group_label=group_label,
                stage1_decision=stage1_decision,
                stage2_case=stage2_case,
                stage2_flags=result_flags,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                segment_count=len(ordered_segments),
                overlap_center_count=len(result_centers),
                blocks=(block,),
                completion_signals=(),
                remaining_open_block=False,
                centers=result_centers,
            )

        suffix_blocks, suffix_signals, remaining_open_block = _build_completion_signal_partition(
            start_seg_idx=split_start,
            end_seg_idx=end_seg_idx,
            ordered_segments=ordered_segments,
            centers=complex_centers,
            stage2_case=current_stage2_case,
            expected_bsp_side=None,
        )
        prefix_block = L0TrendBlock(
            start_seg_idx=start_seg_idx,
            end_seg_idx=split_start - 1,
            completion_reason="overlap_preceding_trend",
        )
        merged_blocks: list[L0TrendBlock] = [prefix_block]
        merged_blocks.extend(suffix_blocks)
        merged_signals = suffix_signals
        result_flags = dict(stage2_flags)
        result_flags["overlap_split_start_mode"] = split_start_mode
        if not result_flags.get("has_inter_center_overlap"):
            result_flags["has_inter_center_overlap"] = True
            tags = list(result_flags.get("tags") or [])
            if "OV" not in tags:
                tags.append("OV")
            result_flags["tags"] = tags
        return Stage2GroupResult(
            group_label=group_label,
            stage1_decision=stage1_decision,
            stage2_case=stage2_case,
            stage2_flags=result_flags,
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            segment_count=len(ordered_segments),
            overlap_center_count=len(relaxed_centers),
            blocks=tuple(merged_blocks),
            completion_signals=merged_signals,
            remaining_open_block=remaining_open_block,
            centers=relaxed_centers,
        )

    if current_stage2_case == "has_center_ge9":
        ge9_partition = _split_has_center_ge9_case(
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            ordered_segments=ordered_segments,
            complex_centers=complex_centers,
        )
        if ge9_partition is not None:
            normalized_blocks, normalized_signals = ge9_partition
            return Stage2GroupResult(
                group_label=group_label,
                stage1_decision=stage1_decision,
                stage2_case=stage2_case,
                stage2_flags=stage2_flags,
                start_seg_idx=start_seg_idx,
                end_seg_idx=end_seg_idx,
                segment_count=len(ordered_segments),
                overlap_center_count=len(display_centers),
                blocks=normalized_blocks,
                completion_signals=normalized_signals,
                remaining_open_block=False,
                centers=display_centers,
            )

        current_stage2_case = classify_stage2_case(_filter_centers(complex_centers, cursor, end_seg_idx))

    normalized_blocks, normalized_signals, remaining_open_block = _build_completion_signal_partition(
        start_seg_idx=start_seg_idx,
        end_seg_idx=end_seg_idx,
        ordered_segments=ordered_segments,
        centers=complex_centers,
        stage2_case=current_stage2_case,
    )
    return Stage2GroupResult(
        group_label=group_label,
        stage1_decision=stage1_decision,
        stage2_case=stage2_case,
        stage2_flags=stage2_flags,
        start_seg_idx=start_seg_idx,
        end_seg_idx=end_seg_idx,
        segment_count=len(ordered_segments),
        overlap_center_count=len(display_centers),
        blocks=normalized_blocks,
        completion_signals=normalized_signals,
        remaining_open_block=remaining_open_block,
        centers=display_centers,
    )


def _load_flow_context(manifest_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    from ..pipeline.alternating_group_flow import run_alternating_group_flow_from_klines

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    input_snapshot = Path(str(manifest["files"]["input_snapshot"]))
    rows = json.loads(input_snapshot.read_text(encoding="utf-8"))
    payload = run_alternating_group_flow_from_klines(
        symbol=str(manifest["symbol"]),
        base_level=str(manifest["base_level"]),
        klines=rows,
        max_depth=int(manifest.get("max_depth") or 2),
        ab_min_run_len=int(manifest.get("ab_min_run_len") or 1),
        ab_confirm_opposite_len=int(manifest.get("ab_confirm_opposite_len") or 1),
        connect_group_gaps=True,
        mark_connected_groups=True,
        enable_singleton_contained_merge=True,
        enable_adjacent_same_direction_merge=True,
    )
    segments = list((payload.get("_derived") or {}).get("l0_segments") or [])
    groups = list((payload.get("group_box_flow") or {}).get("groups_final") or [])
    return manifest, segments, groups


def run_complex_group_stage2_analysis(*, manifest_path: Path) -> dict[str, Any]:
    from .complex_group_annotation_learning import _load_review_candidates_from_manifest

    manifest, segments, groups = _load_flow_context(manifest_path)
    review_by_label = _load_review_candidates_from_manifest(manifest_path)
    segment_by_idx = {_int(item.get("idx")): dict(item) for item in segments}

    group_results: list[Stage2GroupResult] = []
    for group in groups:
        label = str(group.get("label") or "")
        review_item = review_by_label.get(label)
        if review_item is None:
            continue
        features = {
            "group_label": label,
            "segment_count": _int(group.get("segment_count")),
            "overlap_center_count": _int(review_item.get("overlap_center_count")),
            "max_overlap_center_length": max(
                [_int(item.get("segment_count")) for item in list(review_item.get("overlap_centers") or [])] or [0]
            ),
            "full_overlap_chain_length": _int(review_item.get("full_overlap_chain_length")),
        }
        stage1 = classify_complex_group_split(features)
        start_seg_idx = _int(group.get("start_seg_idx"))
        end_seg_idx = _int(group.get("end_seg_idx"))
        group_segments = [segment_by_idx[idx] for idx in range(start_seg_idx, end_seg_idx + 1) if idx in segment_by_idx]
        centers = [Stage2Center.from_mapping(item) for item in list(review_item.get("overlap_centers") or [])]
        result = split_complex_group_stage2(
            group_label=label,
            segments=group_segments,
            centers=centers,
            stage1_decision=str(stage1.get("predicted_decision") or "no_split"),
            all_segments=segments,
        )
        group_results.append(result)

    split_results = [item for item in group_results if item.stage1_decision == "split"]
    no_split_results = [item for item in group_results if item.stage1_decision != "split"]
    return {
        "manifest_path": str(manifest_path),
        "symbol": str(manifest.get("symbol") or ""),
        "base_level": str(manifest.get("base_level") or ""),
        "metrics": {
            "review_group_count": len(group_results),
            "split_group_count": len(split_results),
            "no_split_group_count": len(no_split_results),
            "completion_signal_count": sum(len(item.completion_signals) for item in split_results),
        },
        "groups": [item.to_dict() for item in group_results],
    }


def render_complex_group_stage2_markdown(payload: Mapping[str, Any]) -> str:
    metrics = dict(payload.get("metrics") or {})
    lines: list[str] = []
    lines.append("# Complex Group Stage2 Analysis")
    lines.append("")
    lines.append("## 结论")
    lines.append(
        f"- 当前 review 复杂组 {metrics.get('review_group_count', 0)} 个，其中 stage1 判为 split 的有 "
        f"{metrics.get('split_group_count', 0)} 个，no_split 的有 {metrics.get('no_split_group_count', 0)} 个。"
    )
    lines.append(
        f"- 第二阶段共识别出 {metrics.get('completion_signal_count', 0)} 个走势完成信号；完成条件只认："
        f"T1/T1P、一中枢扩张 >=9 段、两个中枢 full range 重叠后整理。"
    )
    lines.append("")
    lines.append("## 每组结果")
    lines.append("")
    lines.append("| 组 | stage1/stage2_case | tags | blocks | signals |")
    lines.append("|---|---|---|---|---|")
    for group in list(payload.get("groups") or []):
        tags = ",".join(list((group.get("stage2_flags") or {}).get("tags") or [])) or "-"
        blocks = " / ".join(f"{item['start_seg_idx']}-{item['end_seg_idx']}" for item in list(group.get("blocks") or []))
        signals = " / ".join(
            f"{item['reason']}@{item['completion_seg_idx']}"
            for item in list(group.get("completion_signals") or [])
        ) or "-"
        lines.append(f"| {group.get('group_label')} | {group.get('stage1_decision')}/{group.get('stage2_case')} | {tags} | {blocks or '-'} | {signals} |")
    lines.append("")
    return "\n".join(lines) + "\n"
