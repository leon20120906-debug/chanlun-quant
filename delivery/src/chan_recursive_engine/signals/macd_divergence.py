from __future__ import annotations

from bisect import bisect_right
import hashlib
import json
import math
import re
from typing import Any, Mapping, Sequence

from .hierarchy import segment_net_direction

MACD_EVIDENCE_VERSION = "segment_leg_macd_v1"


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def segment_idx(segment: Mapping[str, Any], *, fallback: int = 0) -> int:
    idx = _as_int(segment.get("idx") or segment.get("segment_idx"), 0)
    if idx:
        return idx
    match = re.search(r"(\d+)$", str(segment.get("name") or ""))
    if match:
        return int(match.group(1))
    return int(fallback)


def build_segment_macd_metrics_by_idx(
    *,
    segments: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    macd_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[int, dict[str, Any]]:
    """Aggregate histogram/DIF/DEA evidence for each segment.

    This is the shared segment-level MACD contract consumed by L2/L1/L0 BSP
    analysis.  A segment's histogram area is computed from the MACD rows inside
    that segment's time interval; later divergence checks decide which side of
    the histogram is relevant for an up/down leg.
    """
    if not segments or not klines:
        return {}
    try:
        from .indicators.macd import compute_macd_rows, parse_time_key
    except Exception:
        return {}
    # ``ValidatedMacdRows`` already owns the exact prefix and its parsed time
    # index.  Reusing it avoids another full-history list copy and prevents a
    # second ``strptime`` pass in the fast production path.  Ordinary
    # sequences retain their existing behavior.
    rows = macd_rows if macd_rows is not None else compute_macd_rows(klines)
    macd_revision = str(getattr(macd_rows, "macd_revision", "") or "")
    if not macd_revision:
        macd_revision_payload = [
            {
                "time": str(row.get("time") or row.get("time_key") or ""),
                "macd": float(row.get("macd") or 0.0),
                "dif": float(row.get("dif") or 0.0),
                "dea": float(row.get("dea") or 0.0),
            }
            for row in rows
        ]
        macd_revision = "sha256:" + hashlib.sha256(
            json.dumps(macd_revision_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    shared_time_index = getattr(rows, "time_index", None)
    if isinstance(shared_time_index, tuple) and len(shared_time_index) == len(rows):
        time_keys = shared_time_index
    else:
        time_keys = [row["time_key"] for row in rows]
    result: dict[int, dict[str, Any]] = {}
    for pos, raw in enumerate(segments):
        segment = dict(raw)
        start = parse_time_key(segment.get("t1"))
        end = parse_time_key(segment.get("t2"))
        if start is None or end is None:
            continue
        chronological = end > start
        if end < start:
            start, end = end, start
        left = bisect_right(time_keys, start)
        right = bisect_right(time_keys, end)
        if left >= right:
            continue
        if shared_time_index is not None:
            # Keep the shared row store intact; only scalar metric vectors are
            # materialised for this segment.
            segment_rows = (rows[index] for index in range(left, right))
        else:
            segment_rows = rows[left:right]
        macd_values = []
        dif_values = []
        dea_values = []
        line_values_complete = True
        for row in segment_rows:
            macd_values.append(float(row.get("macd") or 0.0))
            dif_raw, dea_raw = row.get("dif"), row.get("dea")
            dif, dea = float(dif_raw or 0.0), float(dea_raw or 0.0)
            dif_values.append(dif)
            dea_values.append(dea)
            if line_values_complete and (
                dif_raw in (None, "") or dea_raw in (None, "")
                or isinstance(dif_raw, bool) or isinstance(dea_raw, bool)
                or not math.isfinite(dif) or not math.isfinite(dea)
            ):
                line_values_complete = False
        positive_area = sum(max(value, 0.0) for value in macd_values)
        negative_area = sum(abs(min(value, 0.0)) for value in macd_values)
        positive_peaks = [value for value in macd_values if value > 0]
        negative_peaks = [abs(value) for value in macd_values if value < 0]
        direction = segment_net_direction(segment)
        result[segment_idx(segment, fallback=pos)] = {
            "positive_area": float(positive_area),
            "negative_area": float(negative_area),
            "direction_area": float(positive_area if direction == "up" else negative_area),
            "bar_count": float(right - left),
            "macd_positive_peak": float(max(positive_peaks, default=0.0)),
            "macd_negative_peak_abs": float(max(negative_peaks, default=0.0)),
            "dif_high": float(max(dif_values)),
            "dif_low": float(min(dif_values)),
            "dea_high": float(max(dea_values)),
            "dea_low": float(min(dea_values)),
            "segment_idx": int(segment_idx(segment, fallback=pos)),
            "segment_t1": str(segment.get("t1") or ""),
            "segment_t2": str(segment.get("t2") or ""),
            "source_root_l0_segment_indices": [
                int(value) for value in (segment.get("source_root_l0_segment_indices") or [])
            ],
            "macd_revision": macd_revision,
            "macd_interval_source_complete": (
                chronological and left > 0
                and time_keys[left - 1] == start and time_keys[right - 1] == end
            ),
            "macd_interval_line_values_complete": line_values_complete,
        }
    return result


def aggregate_leg_macd_metrics(
    leg: Sequence[Mapping[str, Any]],
    *,
    direction: str,
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None,
) -> dict[str, Any] | None:
    if not macd_metrics_by_segment_idx:
        return None
    normalized = str(direction or "").strip().lower()
    metrics: list[Mapping[str, Any]] = []
    for pos, raw in enumerate(leg):
        segment = dict(raw)
        idx = segment_idx(segment, fallback=pos)
        metric = macd_metrics_by_segment_idx.get(int(idx))
        if isinstance(metric, Mapping):
            metrics.append(metric)
    if not metrics:
        return None
    if normalized == "down":
        return {
            "area": float(sum(_as_float(item.get("negative_area")) for item in metrics)),
            "peak": float(max((_as_float(item.get("macd_negative_peak_abs")) for item in metrics), default=0.0)),
            "dif_extreme": float(min((_as_float(item.get("dif_low")) for item in metrics), default=0.0)),
            "dea_extreme": float(min((_as_float(item.get("dea_low")) for item in metrics), default=0.0)),
        }
    return {
        "area": float(sum(_as_float(item.get("positive_area")) for item in metrics)),
        "peak": float(max((_as_float(item.get("macd_positive_peak")) for item in metrics), default=0.0)),
        "dif_extreme": float(max((_as_float(item.get("dif_high")) for item in metrics), default=0.0)),
        "dea_extreme": float(max((_as_float(item.get("dea_high")) for item in metrics), default=0.0)),
    }


def compare_leg_macd_divergence(
    *,
    previous_macd: Mapping[str, Any] | None,
    current_macd: Mapping[str, Any] | None,
    direction: str,
) -> dict[str, Any]:
    histogram_area_shrink = False
    macd_peak_shrink = False
    dif_divergence = False
    dea_divergence = False
    normalized = str(direction or "").strip().lower()
    if previous_macd and current_macd:
        histogram_area_shrink = bool(_as_float(current_macd.get("area")) < _as_float(previous_macd.get("area")))
        macd_peak_shrink = bool(_as_float(current_macd.get("peak")) < _as_float(previous_macd.get("peak")))
        if normalized == "down":
            dif_divergence = bool(_as_float(current_macd.get("dif_extreme")) > _as_float(previous_macd.get("dif_extreme")))
            dea_divergence = bool(_as_float(current_macd.get("dea_extreme")) > _as_float(previous_macd.get("dea_extreme")))
        else:
            dif_divergence = bool(_as_float(current_macd.get("dif_extreme")) < _as_float(previous_macd.get("dif_extreme")))
            dea_divergence = bool(_as_float(current_macd.get("dea_extreme")) < _as_float(previous_macd.get("dea_extreme")))
    macd_support_count = int(
        sum(1 for flag in (histogram_area_shrink, macd_peak_shrink, dif_divergence, dea_divergence) if flag)
    )
    strict_macd_divergence = bool(histogram_area_shrink and (dif_divergence or dea_divergence))
    return {
        "macd_evidence_version": MACD_EVIDENCE_VERSION,
        "histogram_area_shrink": bool(histogram_area_shrink),
        "macd_area_shrink": bool(histogram_area_shrink),
        "macd_peak_shrink": bool(macd_peak_shrink),
        "dif_divergence": bool(dif_divergence),
        "dea_divergence": bool(dea_divergence),
        "macd_support_count": int(macd_support_count),
        "strict_macd_divergence": bool(strict_macd_divergence),
    }


def leg_macd_value_evidence(
    *,
    previous_macd: Mapping[str, Any] | None,
    current_macd: Mapping[str, Any] | None,
) -> dict[str, Any]:
    evidence: dict[str, Any] = {}
    if previous_macd:
        evidence.update({
            "previous_leg_macd_area": round(float(_as_float(previous_macd.get("area"))), 8),
            "previous_leg_macd_peak": round(float(_as_float(previous_macd.get("peak"))), 8),
            "previous_leg_dif_extreme": round(float(_as_float(previous_macd.get("dif_extreme"))), 8),
            "previous_leg_dea_extreme": round(float(_as_float(previous_macd.get("dea_extreme"))), 8),
        })
    if current_macd:
        evidence.update({
            "current_leg_macd_area": round(float(_as_float(current_macd.get("area"))), 8),
            "current_leg_macd_peak": round(float(_as_float(current_macd.get("peak"))), 8),
            "current_leg_dif_extreme": round(float(_as_float(current_macd.get("dif_extreme"))), 8),
            "current_leg_dea_extreme": round(float(_as_float(current_macd.get("dea_extreme"))), 8),
        })
    return evidence


def aggregate_by_leg_direction(
    leg: Sequence[Mapping[str, Any]],
    *,
    macd_metrics_by_segment_idx: Mapping[int, Mapping[str, Any]] | None,
) -> dict[str, Any] | None:
    direction = segment_net_direction(dict(leg[-1])) if leg else ""
    return aggregate_leg_macd_metrics(
        leg,
        direction=direction,
        macd_metrics_by_segment_idx=macd_metrics_by_segment_idx,
    )
