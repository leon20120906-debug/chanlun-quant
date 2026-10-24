from __future__ import annotations

from typing import Any, Mapping, Sequence

from .context import SignalContext
from .hierarchy import find_child_segments_by_time, last_confirmed_l2_segment
from .l1_centers import (
    L1Center,
    _ranges_overlap,
    _segment_idx,
    _segment_low_high,
    detect_l1_centers,
)
from .l1_bsp_history import (
    _SECOND_BUY_ANCHOR_TYPES,
    _SECOND_SELL_ANCHOR_TYPES,
    _as_float,
    _as_int,
    _bi_level_divergence_confirmed,
    _build_l1_path_profile_from_parent,
    _build_macd_area_by_segment_idx,
    _center_mode,
    _center_oscillation_event_for_profile,
    _classify_latest_center_phase,
    _classify_macro_phase,
    _comparison_object_payload,
    _event_segment_position,
    _expected_for_phase,
    _find_prev_same_dir_segment,
    _first_class_candidate_payload,
    _first_class_event_for_profile,
    _l0_sub_level_divergence_confirmed,
    _last_effective_child_direction,
    _leg_price_extreme,
    _macd_leg_metrics,
    _path_direction,
    _primary_expected_setup,
    _second_class_anchor_key,
    _second_class_event_from_anchor,
    scan_l1_bsp_history_for_parent,
)
from .l1_profile_models import L1BSPEvent, L1BSPHistory, L1BSPScanStep, L1PathProfile
from .models import TradeSetup, TrendBias


def build_l1_path_profile(context: SignalContext) -> L1PathProfile:
    parent = last_confirmed_l2_segment(context.level("L2").segments)
    if parent is None:
        return L1PathProfile(
            parent_l2_segment_idx=None,
            parent_l2_name="",
            l2_dir="flat",
            l1_path_dir="flat",
            l1_current_dir="flat",
            center_count=0,
            center_mode="no_center",
            current_phase="pre_center",
            macro_phase="pre_center",
            expected_side="none",
            expected_bsp_type="wait_l2_bias",
            status="watching",
            watch_l1_segment_idx=None,
            child_l1_segment_count=0,
            reason="no_effective_l2_segment",
            expected_setups=[],
        )

    children = find_child_segments_by_time(
        parent_segment=parent,
        child_segments=context.level("L1").segments,
    )
    macd_area_by_l1_idx = _build_macd_area_by_segment_idx(
        segments=children,
        klines=context.klines,
    )
    return _build_l1_path_profile_from_parent(
        parent=parent,
        children=children,
        reason="l1_profile_inside_active_l2_segment",
        macd_area_by_l1_idx=macd_area_by_l1_idx if macd_area_by_l1_idx else None,
    )


def build_l1_expected_bsp_setup(
    *,
    context: SignalContext,
    parent_bias: TrendBias,
) -> TradeSetup:
    setups = build_l1_expected_bsp_setups(context=context, parent_bias=parent_bias)
    if setups:
        return setups[0]
    profile = build_l1_path_profile(context)
    return TradeSetup(
        level="L1",
        side=profile.expected_side,
        setup_type=profile.expected_bsp_type,
        status=profile.status,
        parent_bias=parent_bias.bias,
        watch_segment_idx=profile.watch_l1_segment_idx,
        rule_id="l1_path_profile_expected_bsp",
        reason=profile.reason,
        evidence=profile.to_dict(),
    )


def build_l1_expected_bsp_setups(
    *,
    context: SignalContext,
    parent_bias: TrendBias,
) -> list[TradeSetup]:
    profile = build_l1_path_profile(context)
    expected_setups = [dict(item) for item in profile.expected_setups or []]
    if not expected_setups:
        expected_setups = [
            {
                "side": profile.expected_side,
                "setup_type": profile.expected_bsp_type,
                "status": profile.status,
                "phase": profile.current_phase,
                "reason": profile.reason,
                "reference_center_idx": profile.reference_center_idx,
                "center_edge_position": profile.center_edge_position,
                "priority": 0,
            }
        ]
    expected_setups.sort(
        key=lambda item: (
            {"candidate": 2, "watching": 1}.get(str(item.get("status") or ""), 0),
            int(item.get("priority") or 0),
        ),
        reverse=True,
    )
    setups: list[TradeSetup] = []
    for item in expected_setups:
        evidence = profile.to_dict()
        evidence["selected_setup"] = dict(item)
        setups.append(
            TradeSetup(
                level="L1",
                side=str(item.get("side") or ""),
                setup_type=str(item.get("setup_type") or ""),
                status=str(item.get("status") or "watching"),
                parent_bias=parent_bias.bias,
                watch_segment_idx=profile.watch_l1_segment_idx,
                rule_id="l1_path_profile_expected_bsp",
                reason=str(item.get("reason") or profile.reason),
                evidence=evidence,
            )
        )
    return setups
