from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS = Path(__file__).resolve().parent
for path in (SRC, TESTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_bsp_locator_promoter import _fixture as _locator_fixture, _segment


def _confirmed_event(family="first"):
    from chan_bsp.promoter import promote_with_locator_confirmation

    levels, event, metrics = _locator_fixture("buy")
    event["bsp_family"] = family
    levels["L0"]["segments"] = levels["L0"]["segments"][:5]
    confirmed = promote_with_locator_confirmation(
        event=event,
        levels=levels,
        macd_metrics_by_level=metrics,
        as_of_root_l0_idx=5,
        input_snapshot_mode="prefix_recomputed",
        locator_revision="locator-v1",
    )
    confirmed["semantic_mapping"] = {
        "status": "engineering_only",
        "claims_original_text_equivalence": False,
    }
    levels["L2"] = {"segments": [_segment(1, "down", 120, 90, [1, 2, 3, 4, 5], children=[1], source_level="L1")]}
    levels["L3"] = {"segments": [_segment(1, "down", 130, 85, [1, 2, 3, 4, 5], children=[1], source_level="L2")]}
    levels["L4"] = {"segments": [_segment(1, "down", 140, 80, [1, 2, 3, 4, 5], children=[1], source_level="L3")]}
    return levels, confirmed


def test_higher_levels_size_countertrend_first_buy_but_do_not_veto_it():
    from chan_bsp.triggering import trigger_confirmed_bsp_event
    levels, event = _confirmed_event("first")
    triggered = trigger_confirmed_bsp_event(event=event, levels=levels, as_of_root_l0_idx=5, decision_revision="decision-v1")
    assert triggered["analysis_state"] == "TRIGGERED"
    assert triggered["actionability"]["status"] == "LOCAL_AUDIT_ONLY"
    assert triggered["delivery"]["status"] == "LOCAL_AUDIT_PENDING"
    assert triggered["execution_authorization"] == {
        "status": "BLOCKED",
        "local_audit_allowed": True,
        "ea_export_allowed": False,
        "reasons": [
            "human_acceptance_not_recorded",
            "original_text_entity_equivalence_unproven",
        ],
    }
    assert triggered["trigger"]["signal_grade"] == "C"
    assert triggered["trigger"]["risk_multiplier"] == 0.25
    assert triggered["trigger"]["trade_mode"] == "reversal_probe"
    assert triggered["delivery"]["idempotency_key"] == event["event_id"]
    assert triggered["trigger"]["triggered_at"] == event["detected_at"]


def test_aligned_l2_l3_l4_raise_signal_grade_and_risk_size():
    from chan_bsp.triggering import trigger_confirmed_bsp_event
    levels, event = _confirmed_event("third")
    for level in ("L2", "L3", "L4"):
        levels[level]["segments"][0].update({"direction": "up", "dir": "UP"})
    triggered = trigger_confirmed_bsp_event(event=event, levels=levels, as_of_root_l0_idx=5, decision_revision="decision-v1")
    assert triggered["analysis_state"] == "TRIGGERED"
    assert triggered["trigger"]["signal_grade"] == "A"
    assert triggered["trigger"]["risk_multiplier"] == 1.0
    assert len(triggered["trigger"]["higher_level_context"]) == 3
    assert triggered["trigger"]["score_breakdown"]["higher_level_adjustment"] == 25
    assert triggered["trigger"]["l2_context"]["trend_state"] == "UNCONFIRMED"
    assert triggered["trigger"]["l2_context"]["current_segment_direction"] == "up"
    assert triggered["trigger"]["score_breakdown"]["l2_trend_adjustment"] == 0


def test_l1_buy_uses_l2_centers_for_trend_and_segment_only_for_phase():
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    levels, event = _confirmed_event("first")
    historical = [
        _segment(1, "up", 95, 110, [-12], children=[1], source_level="L1"),
        _segment(2, "down", 110, 100, [-11], children=[2], source_level="L1"),
        _segment(3, "up", 100, 112, [-10], children=[3], source_level="L1"),
        _segment(4, "down", 112, 105, [-9], children=[4], source_level="L1"),
        _segment(5, "up", 105, 130, [-8], children=[5], source_level="L1"),
        _segment(6, "down", 130, 120, [-7], children=[6], source_level="L1"),
        _segment(7, "up", 120, 132, [-6], children=[7], source_level="L1"),
    ]
    current = _segment(8, "down", 132, 125, [1, 2, 3, 4, 5], children=[8], source_level="L1")
    levels["L2"] = {"segments": [*historical, current]}
    centers = {"L2": [
        {
            "center_id": 1, "parent_trend_id": 9, "parent_direction": "up",
            "start_seg_idx": 1, "end_seg_idx": 3, "leave_seg_idx": 4,
            "segment_indices": [1, 2, 3], "zd": 100.0, "zg": 110.0,
        },
        {
            "center_id": 2, "parent_trend_id": 9, "parent_direction": "up",
            "start_seg_idx": 4, "end_seg_idx": 6, "leave_seg_idx": 7,
            "segment_indices": [4, 5, 6], "zd": 120.0, "zg": 130.0,
        },
    ]}

    triggered = trigger_confirmed_bsp_event(
        event=event,
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=5,
        decision_revision="decision-v2",
        max_context_level="L2",
    )

    l2 = triggered["trigger"]["l2_context"]
    assert l2["trend_state"] == "UP_TREND"
    assert l2["trend_direction"] == "up"
    assert l2["current_segment_direction"] == "down"
    assert l2["phase"] == "PULLBACK"
    assert l2["relation_to_signal"] == "aligned"
    assert l2["trend_basis"] == "two_same_parent_non_overlapping_confirmed_centers"
    assert triggered["trigger"]["score_breakdown"]["l2_trend_adjustment"] == 15
    assert triggered["trigger"]["score_breakdown"]["l2_phase_adjustment"] == 5

    levels["L2"]["segments"][-1].update({"direction": "up", "dir": "UP"})
    advancing = trigger_confirmed_bsp_event(
        event=event,
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=5,
        decision_revision="decision-v2",
        max_context_level="L2",
    )
    assert advancing["trigger"]["l2_context"]["trend_state"] == "UP_TREND"
    assert advancing["trigger"]["l2_context"]["current_segment_direction"] == "up"
    assert advancing["trigger"]["l2_context"]["phase"] == "ADVANCE"
    assert advancing["trigger"]["score_breakdown"]["l2_phase_adjustment"] == 0

    single_center = trigger_confirmed_bsp_event(
        event=event,
        levels=levels,
        centers_by_level={"L2": centers["L2"][:1]},
        as_of_root_l0_idx=5,
        decision_revision="decision-v2",
        max_context_level="L2",
    )
    assert single_center["trigger"]["l2_context"]["trend_state"] == "CONSOLIDATION"
    assert single_center["trigger"]["l2_context"]["relation_to_signal"] == "neutral"
    assert single_center["trigger"]["score_breakdown"]["l2_trend_adjustment"] == 0


def test_unconfirmed_candidate_never_becomes_triggered():
    from chan_bsp.triggering import trigger_confirmed_bsp_event
    levels, event = _confirmed_event()
    event["analysis_state"] = event["state"] = "STRUCTURAL_CANDIDATE"
    result = trigger_confirmed_bsp_event(event=event, levels=levels, as_of_root_l0_idx=5, decision_revision="decision-v1")
    assert result["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert result["trigger"]["status"] == "PENDING"


def test_historical_anchor_confirmation_never_becomes_a_current_trade_trigger():
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    levels, event = _confirmed_event()
    event["locator_confirmation"]["is_current_snapshot_tail"] = False
    event["actionability"] = {"status": "HISTORICAL_ANCHOR_ONLY"}

    result = trigger_confirmed_bsp_event(
        event=event,
        levels=levels,
        as_of_root_l0_idx=5,
        decision_revision="decision-v1",
    )

    assert result["analysis_state"] == "NESTING_CONFIRMED"
    assert result["trigger"]["status"] == "PENDING"


def test_unrelated_latest_higher_level_segment_is_not_used_as_context():
    from chan_bsp.triggering import trigger_confirmed_bsp_event
    levels, event = _confirmed_event("third")
    levels["L2"]["segments"] = [_segment(9, "up", 200, 210, [20, 21], children=[9], source_level="L1")]
    triggered = trigger_confirmed_bsp_event(event=event, levels=levels, as_of_root_l0_idx=5, decision_revision="decision-v1", max_context_level="L2")
    assert triggered["trigger"]["l2_context"]["trend_state"] == "UNCONFIRMED"
    assert triggered["trigger"]["l2_context"]["current_segment_idx"] is None
    assert triggered["trigger"]["l2_context"]["current_segment_direction"] == ""
    assert triggered["trigger"]["score"] == 70


def test_incomplete_legacy_second_class_evidence_is_hard_blocked():
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    levels, event = _confirmed_event("second")
    event["quality"] = {
        "holds_first_extreme": False,
        "classification_effect": "quality_only_not_structural_validity",
    }
    result = trigger_confirmed_bsp_event(
        event=event,
        levels=levels,
        as_of_root_l0_idx=5,
        decision_revision="decision-v1",
    )

    assert result["analysis_state"] == result["state"] == "INVALIDATED"
    assert result["trigger"]["status"] == "BLOCKED"
    assert result["delivery"]["status"] == "BLOCKED"
    assert result["formal_bsp"] is False
    assert result["execution_allowed"] is False


def test_original_text_semantic_uncertainty_blocks_execution_but_not_local_timing_audit():
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    levels, event = _confirmed_event("third")
    assert event["semantic_mapping"]["status"] == "engineering_only"
    assert event["semantic_mapping"]["claims_original_text_equivalence"] is False

    result = trigger_confirmed_bsp_event(
        event=event,
        levels=levels,
        as_of_root_l0_idx=5,
        decision_revision="decision-v1",
    )

    assert result["analysis_state"] == "TRIGGERED"
    assert result["trigger"]["status"] == "TRIGGERED"
    assert result["actionability"]["status"] == "LOCAL_AUDIT_ONLY"
    assert result["delivery"]["status"] == "LOCAL_AUDIT_PENDING"
    assert result["execution_authorization"]["status"] == "BLOCKED"
    assert result["execution_authorization"]["ea_export_allowed"] is False
