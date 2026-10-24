from __future__ import annotations

from typing import Any, Mapping, Sequence

from .hierarchy import find_child_segments_by_time, segment_net_direction
from .l1_centers import detect_l1_centers
from .macd_divergence import aggregate_leg_macd_metrics, compare_leg_macd_divergence, leg_macd_value_evidence


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _l0_sub_level_divergence_confirmed(
    *,
    l1_segment: Mapping[str, Any],
    l0_segments: Sequence[Mapping[str, Any]],
    l0_macd_by_idx: Mapping[int, Mapping[str, Any]],
    side: str,
    klines: Sequence[Mapping[str, Any]] = (),
) -> bool:
    """L0 + Bi 次级别背驰 — 对 L1 段内的 L0 走势做同样结构拆解。

    L0 level: detect L0 centres among L0 children, split into legs and
    compare the last two legs for divergence (same as L1 first‑class).

    Bi level (when *klines* provided): inside the last L0 child segment,
    compute its Bi (笔) structure, detect Bi‑level centres, and require
    the final Bi leg to also show divergence — completing the three‑level
    interval nesting (区间套).
    """
    children = find_child_segments_by_time(
        parent_segment=l1_segment,
        child_segments=l0_segments,
    )
    if len(children) < 3:
        return False
    l0_centers = detect_l1_centers(children, parent_l2_dir=segment_net_direction(l1_segment))
    from .l0_profile import build_l0_first_class_compare_payload  # lazy — circular import with l0_profile
    result = build_l0_first_class_compare_payload(
        parent_segment=l1_segment,
        rows=children,
        centers=l0_centers,
        macd_metrics_by_segment_idx=l0_macd_by_idx,
    )
    if result is None:
        return False
    if not bool(result.get("confirmed")):
        return False

    # ---- Bi‑level (笔级别) interval nesting ----
    if klines:
        if not _bi_level_divergence_confirmed(
            l0_children=children,
            klines=klines,
            side=side,
        ):
            return False

    return True

def _macd_leg_metrics(
    segments: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    macd_area_by_l1_idx: Mapping[int, Any] | None,
) -> dict[str, float] | None:
    metrics = aggregate_leg_macd_metrics(
        segments,
        direction=direction,
        macd_metrics_by_segment_idx=macd_area_by_l1_idx,
    )
    if metrics is None:
        return None
    direction_key = str(direction or "").strip().lower()
    if direction_key == "down":
        metrics["dif_low"] = float(metrics["dif_extreme"])
        metrics["dif_high"] = 0.0
        metrics["dea_low"] = float(metrics["dea_extreme"])
        metrics["dea_high"] = 0.0
    else:
        metrics["dif_low"] = 0.0
        metrics["dif_high"] = float(metrics["dif_extreme"])
        metrics["dea_low"] = 0.0
        metrics["dea_high"] = float(metrics["dea_extreme"])
    return metrics

def _comparison_object_payload(*, comparison_mode: str, direction: str) -> dict[str, str]:
    mode = str(comparison_mode or "")
    normalized_direction = str(direction or "").strip().lower()
    if mode == "center_expansion":
        return {
            "divergence_type": "trend_divergence",
            "comparison_scope": "two_or_more_centers",
            "previous_leg_role": "previous_center_exit_leg",
            "current_leg_role": "current_center_exit_leg",
            "comparison_direction": normalized_direction,
        }
    if mode == "single_center_consolidation":
        return {
            "divergence_type": "consolidation_divergence",
            "comparison_scope": "single_center",
            "previous_leg_role": "pre_center_same_direction_leg",
            "current_leg_role": "post_center_same_direction_leg",
            "comparison_direction": normalized_direction,
        }
    if mode == "same_direction_occurrence":
        return {
            "divergence_type": "same_direction_leg_divergence",
            "comparison_scope": "same_level_same_direction_occurrence",
            "previous_leg_role": "previous_same_direction_leg",
            "current_leg_role": "current_same_direction_leg",
            "comparison_direction": normalized_direction,
        }
    return {
        "divergence_type": "unknown_divergence",
        "comparison_scope": "unknown",
        "previous_leg_role": "previous_leg",
        "current_leg_role": "current_leg",
        "comparison_direction": normalized_direction,
    }

def _bi_level_divergence_confirmed(
    *,
    l0_children: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    side: str,
) -> bool:
    """Bi‑level (笔级别) divergence — third layer of interval nesting.

    Inside the last L0 child segment, compute its Bi structure, detect
    Bi‑level centres, and check whether the final Bi leg also shows
    divergence.  Returns True when the Bi structure confirms the turn,
    or when the last L0 segment is too short to form Bi centres
    (i.e. the Bi check is automatically satisfied for very short moves).
    """
    if len(l0_children) < 3 or not klines:
        return True  # nothing to check at Bi level; pass-through

    last_l0 = l0_children[-1]
    t1, t2 = str(last_l0.get("t1", "")), str(last_l0.get("t2", ""))
    seg_klines = [k for k in klines if t1 <= str(k.get("time", "")) <= t2]
    if len(seg_klines) < 10:
        return True  # segment too short for meaningful Bi structure

    # Compute Bi from klines within this L0 segment
    try:
        from chan_recursive_engine.levels import compute_level0_from_klines
        result = compute_level0_from_klines("_bi_", "1M", seg_klines)
        bi_segs = result.to_dict().get("data", {}).get("segments", [])
    except Exception:
        return True  # Bi computation unavailable; pass-through

    if len(bi_segs) < 5:
        return True  # not enough Bi to form centres

    # Build MACD per Bi segment
    from .l0_macd_confirmation import map_macd_to_l0_segments
    bi_macd_metrics = map_macd_to_l0_segments(segments=bi_segs, klines=seg_klines)
    bi_macd = {int(m.segment_idx): m.to_dict() for m in bi_macd_metrics}
    if not bi_macd:
        return True

    # Detect Bi‑level centres
    bi_centers = detect_l1_centers(list(bi_segs), parent_l2_dir=segment_net_direction(last_l0))
    if not bi_centers:
        return True  # no Bi centres — the turn is sharp; pass-through

    # Run the same centre‑based comparison on Bi segments
    from .l0_profile import build_l0_first_class_compare_payload
    payload = build_l0_first_class_compare_payload(
        parent_segment=last_l0,
        rows=list(bi_segs),
        centers=bi_centers,
        macd_metrics_by_segment_idx=bi_macd,
    )
    if payload is None:
        return True

    return bool(payload.get("confirmed", False))
