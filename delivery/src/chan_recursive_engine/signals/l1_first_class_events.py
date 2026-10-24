from __future__ import annotations

from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction
from .l1_centers import L1Center, _segment_idx, _segment_low_high
from .l1_divergence_evidence import (
    _comparison_object_payload,
    _l0_sub_level_divergence_confirmed,
    _macd_leg_metrics,
)
from .l1_profile_models import L1BSPEvent, L1PathProfile
from .macd_divergence import compare_leg_macd_divergence, leg_macd_value_evidence


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default

def _leg_price_extreme(
    segments: Sequence[Mapping[str, Any]],
    *,
    direction: str,
) -> tuple[float, dict[str, Any], str]:
    rows = [dict(item) for item in segments]
    if not rows:
        return 0.0, {}, "p2"
    normalized = str(direction or "").strip().lower()
    if normalized == "up":
        qualification_extreme = max(_segment_low_high(item)[1] for item in rows)
        marker = max(
            rows,
            key=lambda item: max(_as_float(item.get("p1")), _as_float(item.get("p2"))),
        )
        p1 = _as_float(marker.get("p1"))
        p2 = _as_float(marker.get("p2"))
        return qualification_extreme, marker, "p1" if p1 >= p2 else "p2"
    qualification_extreme = min(_segment_low_high(item)[0] for item in rows)
    marker = min(
        rows,
        key=lambda item: min(_as_float(item.get("p1")), _as_float(item.get("p2"))),
    )
    p1 = _as_float(marker.get("p1"))
    p2 = _as_float(marker.get("p2"))
    return qualification_extreme, marker, "p1" if p1 <= p2 else "p2"

def _first_class_candidate_payload(
    *,
    l2_dir: str,
    rows: Sequence[Mapping[str, Any]],
    centers: Sequence[L1Center],
    macd_area_by_l1_idx: Mapping[int, Any] | None,
    min_center_count: int = 2,
) -> dict[str, Any] | None:
    l2_dir = str(l2_dir or "").strip().lower()
    if l2_dir not in {"up", "down"}:
        return None
    reference_center: L1Center | None = None
    previous_leg: list[dict[str, Any]] = []
    current_leg: list[dict[str, Any]] = []
    comparison_mode = "center_expansion"

    if len(centers) >= max(2, int(min_center_count)):
        centers = list(centers)
        previous_center = centers[-2]
        current_center = centers[-1]
        previous_leg = [dict(item) for item in rows[previous_center.end_pos + 1 : current_center.start_pos]]
        current_leg = [dict(item) for item in rows[current_center.end_pos + 1 :]]
        reference_center = current_center
    elif len(centers) == 1:
        comparison_mode = "single_center_consolidation"
        center = centers[0]
        before = [dict(item) for item in rows[: center.start_pos]]
        after = [dict(item) for item in rows[center.end_pos + 1 :]]
        previous_leg = [item for item in reversed(before) if segment_net_direction(item) == l2_dir][:1]
        previous_leg.reverse()
        current_leg = [item for item in after if segment_net_direction(item) == l2_dir]
        reference_center = center
    elif int(min_center_count) <= 0:
        comparison_mode = "same_direction_occurrence"
        same_direction_rows = [dict(item) for item in rows if segment_net_direction(item) == l2_dir]
        if len(same_direction_rows) >= 2:
            previous_leg = [same_direction_rows[-2]]
            current_leg = [same_direction_rows[-1]]
            reference_center = centers[-1] if centers else None
    if not previous_leg or not current_leg:
        return None

    previous_metrics = _macd_leg_metrics(
        previous_leg,
        direction=l2_dir,
        macd_area_by_l1_idx=macd_area_by_l1_idx,
    )
    current_metrics = _macd_leg_metrics(
        current_leg,
        direction=l2_dir,
        macd_area_by_l1_idx=macd_area_by_l1_idx,
    )
    if previous_metrics is None or current_metrics is None:
        return None
    previous_extreme, _, _ = _leg_price_extreme(previous_leg, direction=l2_dir)
    current_extreme, event_segment, endpoint = _leg_price_extreme(current_leg, direction=l2_dir)
    if not event_segment:
        return None
    if l2_dir == "up":
        price_extreme_break = current_extreme > previous_extreme
        side = "sell"
        bsp_type = "first_sell_consolidation" if comparison_mode == "single_center_consolidation" else "first_sell_divergence"
    else:
        price_extreme_break = current_extreme < previous_extreme
        side = "buy"
        bsp_type = "first_buy_consolidation" if comparison_mode == "single_center_consolidation" else "first_buy_divergence"
    macd_compare = compare_leg_macd_divergence(
        previous_macd=previous_metrics,
        current_macd=current_metrics,
        direction=l2_dir,
    )
    area_shrink = bool(macd_compare["histogram_area_shrink"])
    dif_divergence = bool(macd_compare["dif_divergence"])
    dea_divergence = bool(macd_compare["dea_divergence"])
    if not (price_extreme_break and area_shrink):
        return None
    if not (dif_divergence or dea_divergence):
        return None

    evidence = {
        "comparison_mode": str(comparison_mode),
        **_comparison_object_payload(comparison_mode=comparison_mode, direction=l2_dir),
        "previous_leg_segment_names": [str(item.get("name") or "") for item in previous_leg],
        "current_leg_segment_names": [str(item.get("name") or "") for item in current_leg],
        "previous_leg_macd_area": round(float(previous_metrics["area"]), 8),
        "current_leg_macd_area": round(float(current_metrics["area"]), 8),
        "previous_leg_price_extreme": round(float(previous_extreme), 8),
        "current_leg_price_extreme": round(float(current_extreme), 8),
        "price_extreme_break": bool(price_extreme_break),
        **macd_compare,
        "previous_leg_dif_low": round(float(previous_metrics["dif_low"]), 8),
        "previous_leg_dif_high": round(float(previous_metrics["dif_high"]), 8),
        "current_leg_dif_low": round(float(current_metrics["dif_low"]), 8),
        "current_leg_dif_high": round(float(current_metrics["dif_high"]), 8),
        "previous_leg_dea_low": round(float(previous_metrics["dea_low"]), 8),
        "previous_leg_dea_high": round(float(previous_metrics["dea_high"]), 8),
        "current_leg_dea_low": round(float(current_metrics["dea_low"]), 8),
        "current_leg_dea_high": round(float(current_metrics["dea_high"]), 8),
    }
    evidence.update(leg_macd_value_evidence(previous_macd=previous_metrics, current_macd=current_metrics))
    if len(centers) >= 2:
        evidence["previous_center_idx"] = int(centers[-2].center_idx)
        evidence["current_center_idx"] = int(centers[-1].center_idx)
    return {
        "side": side,
        "bsp_type": bsp_type,
        "event_segment": dict(event_segment),
        "endpoint": endpoint,
        # Keep the public marker on the existing endpoint/time pair.  The
        # full-envelope price is qualification evidence, not a moved endpoint.
        "event_price": _as_float(event_segment.get(endpoint)),
        "reference_center": reference_center,
        "evidence": evidence,
    }

def _first_class_event_for_profile(
    *,
    parent_segment: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    profile: L1PathProfile,
    macd_area_by_l1_idx: Mapping[int, Any] | None,
    first_class_min_center_count: int = 2,
    l0_segments: Sequence[Mapping[str, Any]] = (),
    l0_macd_by_idx: Mapping[int, Mapping[str, Any]] | None = None,
    klines: Sequence[Mapping[str, Any]] = (),
) -> L1BSPEvent | None:
    payload = _first_class_candidate_payload(
        l2_dir=profile.l2_dir,
        rows=rows,
        centers=profile.centers,
        macd_area_by_l1_idx=macd_area_by_l1_idx,
        min_center_count=first_class_min_center_count,
    )
    if payload is None:
        return None

    parent_idx = _segment_idx(parent_segment)
    event_segment = dict(payload["event_segment"])
    endpoint = str(payload["endpoint"])
    reference_center = payload["reference_center"]
    side = str(payload["side"])

    if l0_segments and l0_macd_by_idx:
        if not _l0_sub_level_divergence_confirmed(
            l1_segment=event_segment,
            l0_segments=l0_segments,
            l0_macd_by_idx=l0_macd_by_idx,
            klines=klines,
            side=side,
        ):
            return None
    return L1BSPEvent(
        event_idx=0,
        parent_l2_segment_idx=parent_idx,
        parent_l2_name=str(parent_segment.get("name") or ""),
        l2_dir=profile.l2_dir,
        side=side,
        bsp_type=str(payload["bsp_type"]),
        phase="two_center_divergence",
        segment_idx=_segment_idx(event_segment),
        segment_name=str(event_segment.get("name") or ""),
        endpoint=endpoint,
        event_time=str((event_segment.get("t1") if endpoint == "p1" else event_segment.get("t2")) or ""),
        event_price=float(payload["event_price"]),
        reference_center_idx=reference_center.center_idx if reference_center is not None else None,
        center_core_low=reference_center.core_low if reference_center is not None else None,
        center_core_high=reference_center.core_high if reference_center is not None else None,
        center_edge_position=("above_zg" if side == "sell" else "below_zd") if reference_center is not None else "",
        divergence_evidence=dict(payload["evidence"]),
    )
