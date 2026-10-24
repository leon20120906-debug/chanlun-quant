from __future__ import annotations

from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction
from .l1_centers import _segment_idx, _segment_low_high
from .l1_divergence_evidence import _l0_sub_level_divergence_confirmed
from .l1_first_class_events import _as_float, _leg_price_extreme
from .l1_profile_models import L1BSPEvent, L1PathProfile


def _find_prev_same_dir_segment(
    *,
    rows: Sequence[Mapping[str, Any]],
    current_pos: int,
    target_dir: str,
) -> Mapping[str, Any] | None:
    """Find the previous L1 segment with the same direction inside the same centre.

    Within an alternating centre the same‑direction segments are 2 positions
    apart.  Return the closest one that is still within *rows*.
    """
    pos = int(current_pos) - 2
    while pos >= 0:
        seg = dict(rows[pos])
        if segment_net_direction(seg) == target_dir:
            return seg
        pos -= 2
    return None

def _center_oscillation_event_for_profile(
    *,
    parent_segment: Mapping[str, Any],
    latest_segment: Mapping[str, Any],
    latest_pos: int,
    profile: L1PathProfile,
    rows: Sequence[Mapping[str, Any]] = (),
    macd_area_by_l1_idx: Mapping[int, Any] | None = None,
    l0_segments: Sequence[Mapping[str, Any]] = (),
    l0_macd_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    klines: Sequence[Mapping[str, Any]] = (),
) -> L1BSPEvent | None:
    if not profile.centers:
        return None
    reference_center = profile.centers[-1]
    if int(latest_pos) <= int(reference_center.start_pos) + 2:
        return None

    latest_dir = segment_net_direction(latest_segment)
    latest_low, latest_high = _segment_low_high(latest_segment)

    # determine side and edge‑touch condition
    if latest_dir == "down" and latest_low <= float(reference_center.core_low):
        side = "buy"
        bsp_type = "center_lower_edge_buy"
        phase = "l1_center_oscillation_lower_edge"
        edge_position = "lower_edge"
        target_dir = "down"
    elif latest_dir == "up" and latest_high >= float(reference_center.core_high):
        side = "sell"
        bsp_type = "center_upper_edge_sell"
        phase = "l1_center_oscillation_upper_edge"
        edge_position = "upper_edge"
        target_dir = "up"
    else:
        return None

    event_price, event_segment, endpoint = _leg_price_extreme([latest_segment], direction=target_dir)
    curr_idx = _segment_idx(latest_segment, fallback=latest_pos)

    # ---- 盘整背驰 (consolidation divergence) ----
    prev_segment = _find_prev_same_dir_segment(
        rows=rows, current_pos=latest_pos, target_dir=target_dir,
    )
    consolidation_ok = False
    consolidation_evidence: dict[str, Any] = {}
    if prev_segment is not None and macd_area_by_l1_idx is not None:
        prev_idx = _segment_idx(prev_segment, fallback=0)
        prev_m = macd_area_by_l1_idx.get(int(prev_idx))
        curr_m = macd_area_by_l1_idx.get(int(curr_idx))
        if isinstance(prev_m, Mapping) and isinstance(curr_m, Mapping):
            if side == "buy":
                prev_area = _as_float(prev_m.get("negative_area"))
                curr_area = _as_float(curr_m.get("negative_area"))
                area_shrink = prev_area > 0 and curr_area < prev_area
                dif_div = _as_float(curr_m.get("dif_low")) > _as_float(prev_m.get("dif_low"))
                dea_div = _as_float(curr_m.get("dea_low")) > _as_float(prev_m.get("dea_low"))
            else:
                prev_area = _as_float(prev_m.get("positive_area"))
                curr_area = _as_float(curr_m.get("positive_area"))
                area_shrink = prev_area > 0 and curr_area < prev_area
                dif_div = _as_float(curr_m.get("dif_high")) < _as_float(prev_m.get("dif_high"))
                dea_div = _as_float(curr_m.get("dea_high")) < _as_float(prev_m.get("dea_high"))
            consolidation_ok = bool(area_shrink and (dif_div or dea_div))
            consolidation_evidence = {
                "prev_segment_name": str(prev_segment.get("name") or ""),
                "prev_segment_idx": int(prev_idx),
                "prev_macd_area": round(float(prev_area), 8),
                "curr_macd_area": round(float(curr_area), 8),
                "area_shrink": bool(area_shrink),
                "dif_divergence": bool(dif_div),
                "dea_divergence": bool(dea_div),
            }
    if not consolidation_ok:
        return None

    # ---- L0 次级别背驰 ----
    if l0_segments and l0_macd_by_idx:
        if not _l0_sub_level_divergence_confirmed(
            l1_segment=latest_segment,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
            klines=klines,
            side=side,
        ):
            return None

    structure_evidence: dict[str, Any] = {
        "reason": f"l1_center_{edge_position}_touch_with_consolidation_divergence",
        "center_start_pos": int(reference_center.start_pos),
        "center_end_pos": int(reference_center.end_pos),
        "latest_pos": int(latest_pos),
        "latest_segment_direction": str(latest_dir),
        "consolidation_divergence": consolidation_evidence,
    }
    if side == "buy":
        structure_evidence["latest_low"] = round(float(latest_low), 8)
        structure_evidence["center_zd"] = round(float(reference_center.core_low), 8)
    else:
        structure_evidence["latest_high"] = round(float(latest_high), 8)
        structure_evidence["center_zg"] = round(float(reference_center.core_high), 8)

    return L1BSPEvent(
        event_idx=0,
        parent_l2_segment_idx=_segment_idx(parent_segment),
        parent_l2_name=str(parent_segment.get("name") or ""),
        l2_dir=segment_net_direction(parent_segment),
        side=side,
        bsp_type=bsp_type,
        phase=phase,
        segment_idx=_segment_idx(event_segment, fallback=latest_pos),
        segment_name=str(event_segment.get("name") or ""),
        endpoint=endpoint,
        event_time=str((event_segment.get("t1") if endpoint == "p1" else event_segment.get("t2")) or ""),
        event_price=float(event_segment.get(endpoint) or 0.0),
        reference_center_idx=reference_center.center_idx,
        center_core_low=reference_center.core_low,
        center_core_high=reference_center.core_high,
        center_edge_position=edge_position,
        structure_evidence=structure_evidence,
    )
