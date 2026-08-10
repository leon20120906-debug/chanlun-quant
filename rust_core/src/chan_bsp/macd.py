"""Shared strict same-direction segment-leg MACD divergence evidence."""
from __future__ import annotations

import math
from typing import Any, Mapping


def strict_segment_macd_divergence(
    previous: Mapping[str, Any], current: Mapping[str, Any], *, direction: str
) -> dict[str, Any]:
    normalized = str(direction).lower()
    area_key = "positive_area" if normalized == "up" else "negative_area"
    peak_key = "macd_positive_peak" if normalized == "up" else "macd_negative_peak_abs"
    dif_key = "dif_high" if normalized == "up" else "dif_low"
    dea_key = "dea_high" if normalized == "up" else "dea_low"
    required = {area_key, peak_key, dif_key, dea_key, "bar_count"}
    if normalized not in {"up", "down"} or not required.issubset(previous) or not required.issubset(current):
        return {"available": False, "strict_macd_divergence": False}
    try:
        values = [float(previous[key]) for key in required] + [float(current[key]) for key in required]
    except (TypeError, ValueError):
        return {"available": False, "strict_macd_divergence": False}
    if any(not math.isfinite(value) for value in values) or float(previous["bar_count"]) <= 0 or float(current["bar_count"]) <= 0:
        return {"available": False, "strict_macd_divergence": False}
    previous_area, current_area = float(previous[area_key]), float(current[area_key])
    previous_dif, current_dif = float(previous[dif_key]), float(current[dif_key])
    previous_dea, current_dea = float(previous[dea_key]), float(current[dea_key])
    area_shrink = current_area < previous_area
    dif_divergence = current_dif < previous_dif if normalized == "up" else current_dif > previous_dif
    dea_divergence = current_dea < previous_dea if normalized == "up" else current_dea > previous_dea
    return {
        "available": True,
        "macd_evidence_version": "segment_leg_macd_v1",
        "histogram_area_shrink": area_shrink,
        "macd_area_shrink": area_shrink,
        "macd_peak_shrink": float(current[peak_key]) < float(previous[peak_key]),
        "dif_divergence": dif_divergence,
        "dea_divergence": dea_divergence,
        "strict_macd_divergence": bool(area_shrink and (dif_divergence or dea_divergence)),
        "previous_leg_macd_area": round(previous_area, 8),
        "current_leg_macd_area": round(current_area, 8),
        "previous_leg_macd_peak": round(float(previous[peak_key]), 8),
        "current_leg_macd_peak": round(float(current[peak_key]), 8),
        "previous_leg_dif_extreme": round(previous_dif, 8),
        "current_leg_dif_extreme": round(current_dif, 8),
        "previous_leg_dea_extreme": round(previous_dea, 8),
        "current_leg_dea_extreme": round(current_dea, 8),
        "previous_leg_bar_count": int(float(previous["bar_count"])),
        "current_leg_bar_count": int(float(current["bar_count"])),
    }


def completed_leg_directional_macd_area_proxy(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    direction: str,
) -> dict[str, Any]:
    """Compare the directional histogram area of two completed legs.

    The first-class rule uses the completed-leg area as its current strength
    proxy.  DIF/DEA and histogram peak fields remain diagnostic only; they are
    deliberately not hard gates here.  The older
    :func:`strict_segment_macd_divergence` helper is kept unchanged because
    locator/third-class code still relies on its stricter legacy contract.
    """
    normalized = str(direction).strip().lower()
    area_key = "positive_area" if normalized == "up" else "negative_area"
    required = {area_key, "bar_count"}
    if normalized not in {"up", "down"} or not required.issubset(previous) or not required.issubset(current):
        return {
            "available": False,
            "strict_macd_divergence": False,
            "histogram_area_shrink": False,
            "macd_area_shrink": False,
            "strength_method": "completed_leg_directional_macd_area_proxy",
            "macd_is_auxiliary_evidence": True,
        }
    try:
        previous_area = float(previous[area_key])
        current_area = float(current[area_key])
        previous_count = float(previous["bar_count"])
        current_count = float(current["bar_count"])
    except (TypeError, ValueError):
        return {
            "available": False,
            "strict_macd_divergence": False,
            "histogram_area_shrink": False,
            "macd_area_shrink": False,
            "strength_method": "completed_leg_directional_macd_area_proxy",
            "macd_is_auxiliary_evidence": True,
        }
    values = (previous_area, current_area, previous_count, current_count)
    if any(not math.isfinite(value) for value in values) or previous_count <= 0 or current_count <= 0:
        return {
            "available": False,
            "strict_macd_divergence": False,
            "histogram_area_shrink": False,
            "macd_area_shrink": False,
            "strength_method": "completed_leg_directional_macd_area_proxy",
            "macd_is_auxiliary_evidence": True,
        }
    area_shrink = current_area < previous_area
    dif_key = "dif_high" if normalized == "up" else "dif_low"
    dea_key = "dea_high" if normalized == "up" else "dea_low"
    peak_key = "macd_positive_peak" if normalized == "up" else "macd_negative_peak_abs"
    dif_divergence = None
    dea_divergence = None
    peak_shrink = None
    try:
        if dif_key in previous and dif_key in current:
            dif_divergence = (
                float(current[dif_key]) < float(previous[dif_key])
                if normalized == "up"
                else float(current[dif_key]) > float(previous[dif_key])
            )
        if dea_key in previous and dea_key in current:
            dea_divergence = (
                float(current[dea_key]) < float(previous[dea_key])
                if normalized == "up"
                else float(current[dea_key]) > float(previous[dea_key])
            )
        if peak_key in previous and peak_key in current:
            peak_shrink = float(current[peak_key]) < float(previous[peak_key])
    except (TypeError, ValueError):
        dif_divergence = dea_divergence = peak_shrink = None
    # ``strict_macd_divergence`` is retained as a compatibility field for
    # callers which only inspect that boolean.  In this first-class-specific
    # helper it means the selected completed-leg area proxy, not DIF/DEA.
    return {
        "available": True,
        "macd_evidence_version": "completed_leg_directional_area_v1",
        "strength_method": "completed_leg_directional_macd_area_proxy",
        "macd_is_auxiliary_evidence": True,
        "histogram_area_shrink": area_shrink,
        "macd_area_shrink": area_shrink,
        "strict_macd_divergence": area_shrink,
        "dif_divergence": dif_divergence,
        "dea_divergence": dea_divergence,
        "macd_peak_shrink": peak_shrink,
        "previous_leg_macd_area": round(previous_area, 8),
        "current_leg_macd_area": round(current_area, 8),
        "previous_leg_bar_count": int(previous_count),
        "current_leg_bar_count": int(current_count),
    }


__all__ = [
    "strict_segment_macd_divergence",
    "completed_leg_directional_macd_area_proxy",
]
