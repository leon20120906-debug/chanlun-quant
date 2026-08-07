from __future__ import annotations

from typing import Any, Mapping

from ..io.models import SegmentRecord


def _sorted_segments(source_segments: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return sorted(source_segments, key=lambda item: int(item["idx"]))


def _adjacent_segment_gaps(segments: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(segments, key=lambda item: int(item["idx"]))
    gaps: list[dict[str, Any]] = []
    for left, right in zip(ordered, ordered[1:]):
        prev_end_idx = int(left["end_idx"])
        next_begin_idx = int(right["begin_idx"])
        if prev_end_idx == next_begin_idx:
            continue
        gaps.append(
            {
                "prev_segment_idx": int(left["idx"]),
                "next_segment_idx": int(right["idx"]),
                "prev_end_idx": prev_end_idx,
                "next_begin_idx": next_begin_idx,
            }
        )
    return gaps


def build_projected_segments_from_groups(
    *,
    groups: list[Mapping[str, Any]],
    source_segments: list[Mapping[str, Any]],
) -> dict[str, Any]:
    ordered_source = _sorted_segments(source_segments)
    seg_by_idx = {int(seg["idx"]): seg for seg in ordered_source}
    final_segments: list[dict[str, Any]] = []

    for next_idx, group in enumerate(groups):
        source_indices = sorted(int(v) for v in group.get("segment_indices", []) if int(v) in seg_by_idx)
        if not source_indices:
            continue
        first = seg_by_idx[source_indices[0]]
        last = seg_by_idx[source_indices[-1]]
        high = float(group["price_high"])
        low = float(group["price_low"])
        head_dir = str(first.get("dir") or group.get("direction") or "").strip().upper()
        if head_dir not in {"UP", "DOWN"}:
            head_dir = "UP"
        begin_idx = int(group.get("projected_begin_idx", first["begin_idx"]))
        end_idx = int(group.get("projected_end_idx", last["end_idx"]))
        t1 = str(group.get("projected_t1", first["t1"]))
        t2 = str(group.get("projected_t2", last["t2"]))
        p1 = float(group.get("projected_p1", first["p1"]))
        p2 = float(group.get("projected_p2", last["p2"]))
        if p2 > p1:
            dir_text = "UP"
        elif p2 < p1:
            dir_text = "DOWN"
        else:
            dir_text = head_dir
        is_sure = all(bool(seg_by_idx[idx].get("is_sure")) for idx in source_indices)
        segment = SegmentRecord(
            idx=int(next_idx),
            begin_idx=begin_idx,
            end_idx=end_idx,
            t1=t1,
            t2=t2,
            p1=float(p1),
            p2=float(p2),
            high=high,
            low=low,
            dir=dir_text,
            is_sure=bool(is_sure),
            source_begin_idx=int(source_indices[0]),
            source_end_idx=int(source_indices[-1]),
        ).to_dict()
        segment["source_group_label"] = str(group.get("label") or f"G{next_idx + 1}")
        segment["source_group_segment_count"] = int(group.get("segment_count") or len(source_indices))
        segment["source_group_absorbed_singletons"] = [int(v) for v in group.get("absorbed_singletons", [])]
        segment["head_dir"] = head_dir
        if "projected_begin_anchor_seg_idx" in group:
            segment["projected_begin_anchor_seg_idx"] = int(group["projected_begin_anchor_seg_idx"])
        if "projected_end_anchor_seg_idx" in group:
            segment["projected_end_anchor_seg_idx"] = int(group["projected_end_anchor_seg_idx"])
        if "projected_begin_anchor_side" in group:
            segment["projected_begin_anchor_side"] = str(group["projected_begin_anchor_side"])
        if "projected_end_anchor_side" in group:
            segment["projected_end_anchor_side"] = str(group["projected_end_anchor_side"])
        if "projected_anchor_reason" in group:
            segment["projected_anchor_reason"] = str(group["projected_anchor_reason"])
        final_segments.append(segment)

    gaps = _adjacent_segment_gaps(final_segments)
    return {
        "source_group_count": len(groups),
        "final_segment_count": len(final_segments),
        "final_segments": final_segments,
        "adjacent_segment_gap_count": len(gaps),
        "adjacent_segment_gaps": gaps,
        "continuity_check_passed": len(gaps) == 0,
    }


def build_l1_segments_from_groups(
    *,
    groups: list[Mapping[str, Any]],
    l0_segments: list[Mapping[str, Any]],
) -> dict[str, Any]:
    payload = build_projected_segments_from_groups(groups=groups, source_segments=l0_segments)
    return {
        "source_group_count": int(payload["source_group_count"]),
        "final_l1_segment_count": int(payload["final_segment_count"]),
        "final_l1_segments": list(payload["final_segments"]),
        "adjacent_segment_gap_count": int(payload["adjacent_segment_gap_count"]),
        "adjacent_segment_gaps": list(payload["adjacent_segment_gaps"]),
        "continuity_check_passed": bool(payload["continuity_check_passed"]),
    }


def build_l2_segments_from_groups(
    *,
    groups: list[Mapping[str, Any]],
    l1_segments: list[Mapping[str, Any]],
) -> dict[str, Any]:
    payload = build_projected_segments_from_groups(groups=groups, source_segments=l1_segments)
    return {
        "source_group_count": int(payload["source_group_count"]),
        "final_l2_segment_count": int(payload["final_segment_count"]),
        "final_l2_segments": list(payload["final_segments"]),
        "adjacent_segment_gap_count": int(payload["adjacent_segment_gap_count"]),
        "adjacent_segment_gaps": list(payload["adjacent_segment_gaps"]),
        "continuity_check_passed": bool(payload["continuity_check_passed"]),
    }


__all__ = [
    "build_projected_segments_from_groups",
    "build_l1_segments_from_groups",
    "build_l2_segments_from_groups",
]
