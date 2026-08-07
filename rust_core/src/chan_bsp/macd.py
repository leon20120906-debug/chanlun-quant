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


__all__ = ["strict_segment_macd_divergence"]
