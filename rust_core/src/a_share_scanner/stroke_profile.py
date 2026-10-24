"""Whole native segment pen-strength diagnostics, without another partition."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from chan_bsp.macd import strict_segment_macd_divergence
from chan_recursive_engine.signals.macd_divergence import build_segment_macd_metrics_by_idx


def analyze_whole_stroke_profile(*, strokes: Sequence[Mapping[str, Any]],
                                rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    # A single MACD revision covers every whole pen interval, including rebound
    # pens. Native membership is supplied and validated by the caller.
    metrics = build_segment_macd_metrics_by_idx(segments=list(strokes), klines=rows)
    profile = []
    prior_by_direction: dict[str, list[float]] = {"up": [], "down": []}
    for stroke in strokes:
        metric = dict(metrics.get(int(stroke['idx'])) or {})
        direction = str(stroke.get('direction') or '').lower()
        prior = prior_by_direction.get(direction, [])
        end = float(stroke['p2'])
        new_extreme = (end < min(prior) if direction == 'down' else end > max(prior)) if prior else None
        profile.append({"stroke": dict(stroke), "macd": metric,
                        "price_range": [min(float(stroke['p1']), end), max(float(stroke['p1']), end)],
                        "signed_price_change": end - float(stroke['p1']),
                        "new_directional_endpoint_extreme_within_segment": new_extreme,
                        "interval_basis": "whole_input_MACD_over_native_pen_(t1,t2]"})
        prior.append(end)
    directional = [r for r in profile if str(r['stroke'].get('direction') or '').lower() == 'down']
    sequential, terminal_comparisons = [], []
    for left, right in zip(directional, directional[1:]):
        sequential.append({"previous_stroke_idx": left['stroke']['idx'], "current_stroke_idx": right['stroke']['idx'],
                           "comparison": strict_segment_macd_divergence(left['macd'], right['macd'], direction='down'),
                           "new_low": float(right['stroke']['p2']) < float(left['stroke']['p2'])})
    if directional:
        for prior in directional[:-1]:
            terminal_comparisons.append({"previous_stroke_idx": prior['stroke']['idx'],
                "current_stroke_idx": directional[-1]['stroke']['idx'],
                "comparison": strict_segment_macd_divergence(prior['macd'], directional[-1]['macd'], direction='down')})
    available = bool(terminal_comparisons) and all(r['comparison'].get('available') is True for r in terminal_comparisons)
    return {
        "basis": "all_constituent_native_pens_of_one_bound_segment",
        "stroke_count": len(profile), "directional_stroke_count": len(directional),
        "strokes": profile, "sequential_directional_comparisons": sequential,
        "terminal_vs_all_prior_directional_comparisons": terminal_comparisons,
        "strength_evidence_available": available,
        "terminal_weaker_than_all_prior_directional_pens": available and all(
            r['comparison'].get('strict_macd_divergence') is True for r in terminal_comparisons),
        "semantic_scope": "whole_segment_strength_diagnostics_not_internal_trend_center_proof",
        "strict_internal_structure_verified": False, "segment_end_claimed": False,
    }
