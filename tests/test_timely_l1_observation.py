from __future__ import annotations

from copy import deepcopy

from chan_bsp.online.observation_summary import (
    SCHEMA_VERSION,
    reconcile_l1_observation_summary,
)
from chan_bsp import promoter
from chan_bsp.triggering import trigger_confirmed_bsp_event
from chan_bsp.bundle import _eligible_first_anchor
from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision


def _event(event_id: str) -> dict:
    return {
        "event_id": event_id,
        "target_level": "L1",
    }


def test_cold_start_baselines_and_continuous_append_reports_once() -> None:
    cold, cold_new, cold_diagnostics = reconcile_l1_observation_summary(
        events=[_event("old")],
        prior_summary=None,
        symbol="EURUSD",
        base_level="1M",
        rules_revision="rules-a",
        as_of_root_l0_idx=10,
        latest_market_time="2026-11-29 10:00:00",
        prefix_continuity_verified=False,
    )
    assert cold_new == set()
    assert cold["schema_version"] == SCHEMA_VERSION
    assert cold_diagnostics["cold_start_backfill_blocked"] is True

    appended, new_ids, diagnostics = reconcile_l1_observation_summary(
        events=[_event("old"), _event("new")],
        prior_summary=cold,
        symbol="EURUSD",
        base_level="1M",
        rules_revision="rules-a",
        as_of_root_l0_idx=11,
        latest_market_time="2026-11-29 10:01:00",
        prefix_continuity_verified=True,
    )
    assert new_ids == {"new"}
    assert diagnostics["status"] == "continuous"

    repeated, repeated_tracked, repeated_diagnostics = (
        reconcile_l1_observation_summary(
            events=[_event("old"), _event("new")],
            prior_summary=appended,
            symbol="EURUSD",
            base_level="1M",
            rules_revision="rules-a",
            as_of_root_l0_idx=11,
            latest_market_time="2026-11-29 10:02:00",
            prefix_continuity_verified=True,
        )
    )
    assert repeated_tracked == {"new"}
    assert repeated["observed_event_ids"] == ["new", "old"]
    assert repeated_diagnostics["newly_observed_event_count"] == 0


def test_discontinuity_and_rule_change_establish_new_baseline() -> None:
    prior, _, _ = reconcile_l1_observation_summary(
        events=[_event("old")],
        prior_summary=None,
        symbol="EURUSD",
        base_level="1M",
        rules_revision="rules-a",
        as_of_root_l0_idx=10,
        latest_market_time="2026-11-29 10:00:00",
        prefix_continuity_verified=False,
    )
    for rules, continuity in (("rules-a", False), ("rules-b", True)):
        summary, new_ids, diagnostics = reconcile_l1_observation_summary(
            events=[_event("old"), _event("new")],
            prior_summary=prior,
            symbol="EURUSD",
            base_level="1M",
            rules_revision=rules,
            as_of_root_l0_idx=11,
            latest_market_time="2026-11-29 10:01:00",
            prefix_continuity_verified=continuity,
        )
        assert new_ids == set()
        assert summary["observed_event_ids"] == ["new", "old"]
        assert diagnostics["status"] == "baseline"


def test_current_tail_and_pending_discovery_remain_tracked_without_revival() -> None:
    cold, tracked, _ = reconcile_l1_observation_summary(
        events=[_event("current")],
        prior_summary=None,
        symbol="EURUSD",
        base_level="1M",
        rules_revision="rules-a",
        as_of_root_l0_idx=10,
        latest_market_time="2026-11-29 10:00:00",
        prefix_continuity_verified=False,
        realtime_event_ids=["current"],
    )
    assert tracked == {"current"}

    same, same_tracked, same_diagnostics = reconcile_l1_observation_summary(
        events=[_event("current")],
        prior_summary=cold,
        symbol="EURUSD",
        base_level="1M",
        rules_revision="rules-a",
        as_of_root_l0_idx=10,
        latest_market_time="2026-11-29 10:00:00",
        prefix_continuity_verified=True,
    )
    assert same_tracked == {"current"}
    assert same_diagnostics["newly_observed_event_count"] == 0

    disappeared, disappeared_tracked, _ = reconcile_l1_observation_summary(
        events=[],
        prior_summary=same,
        symbol="EURUSD",
        base_level="1M",
        rules_revision="rules-a",
        as_of_root_l0_idx=11,
        latest_market_time="2026-11-29 10:01:00",
        prefix_continuity_verified=True,
    )
    assert disappeared_tracked == set()

    _, revived, revived_diagnostics = reconcile_l1_observation_summary(
        events=[_event("current")],
        prior_summary=disappeared,
        symbol="EURUSD",
        base_level="1M",
        rules_revision="rules-a",
        as_of_root_l0_idx=12,
        latest_market_time="2026-11-29 10:02:00",
        prefix_continuity_verified=True,
    )
    assert revived == set()
    assert revived_diagnostics["newly_observed_event_count"] == 0


def test_new_historical_morphology_uses_current_known_at(
    monkeypatch,
) -> None:
    l0 = [
        {
            "idx": 1,
            "direction": "up",
            "t1": "2026-11-29 09:50:00",
            "t2": "2026-11-29 10:00:00",
            "source_root_l0_segment_indices": [1],
        },
        {
            "idx": 2,
            "direction": "down",
            "t1": "2026-11-29 10:00:00",
            "t2": "2026-11-29 10:06:00",
            "source_root_l0_segment_indices": [2],
        },
    ]
    l1 = [{
        "idx": 7,
        "direction": "up",
        "t1": "2026-11-29 09:00:00",
        "t2": "2026-11-29 10:00:00",
        "source_root_l0_segment_indices": [1],
    }]
    event = {
        "event_id": "newly-known",
        "target_level": "L1",
        "side": "sell",
        "bsp_family": "first",
        "analysis_state": "STRUCTURAL_CANDIDATE",
        "critical_leg": {"source_fingerprint": "critical"},
        "event_time": "2026-11-29 10:00:00",
    }
    monkeypatch.setattr(promoter, "_fingerprint", lambda *_args: "critical")
    monkeypatch.setattr(
        promoter,
        "build_terminal_interval_nesting_path",
        lambda **_kwargs: {
            "ready_for_confirmation": True,
            "confirmation_path": [
                {"level": "L1", "segment_idx": 7},
                {"level": "L0", "segment_idx": 1},
            ],
        },
    )
    monkeypatch.setattr(
        promoter,
        "_nested_divergence_chain",
        lambda **_kwargs: {
            "confirmed": True,
            "terminal_leg": l0[0],
            "evidence": [{
                "level": "L0",
                "previous_leg_segment_idx": 0,
                "terminal_leg_segment_idx": 1,
                "macd_revision": "macd",
                "divergence": {"strict_macd_divergence": True},
            }],
        },
    )
    promoted = promoter.promote_with_locator_confirmation(
        event=event,
        levels={"L0": {"segments": l0}, "L1": {"segments": l1}},
        macd_metrics_by_level={},
        as_of_root_l0_idx=2,
        input_snapshot_mode="current_live_snapshot",
        locator_revision="locator",
        confirmation_known_at="2026-11-29 10:06:00",
    )
    assert promoted["detected_at"] == "2026-11-29 10:06:00"
    assert promoted["structural_detected_at"] == "2026-11-29 10:00:00"
    assert promoted["locator_confirmation"]["is_current_snapshot_tail"] is False
    assert promoted["locator_confirmation"]["is_current_observation"] is True

    triggered = trigger_confirmed_bsp_event(
        event=deepcopy(promoted),
        levels={"L0": {"segments": l0}, "L1": {"segments": l1}},
        as_of_root_l0_idx=2,
        decision_revision="decision",
        max_context_level="L1",
    )
    assert triggered["analysis_state"] == "TRIGGERED"
    assert triggered["trigger"]["triggered_at"] == "2026-11-29 10:06:00"

    historical = deepcopy(promoted)
    historical["locator_confirmation"]["is_current_observation"] = False
    blocked = trigger_confirmed_bsp_event(
        event=historical,
        levels={"L0": {"segments": l0}, "L1": {"segments": l1}},
        as_of_root_l0_idx=2,
        decision_revision="decision",
        max_context_level="L1",
    )
    assert blocked["analysis_state"] == "NESTING_CONFIRMED"


def test_persisted_current_observation_is_a_valid_first_anchor_only() -> None:
    event = {
        "bsp_family": "first",
        "analysis_state": "TRIGGERED",
        "locator_confirmation": {
            "status": "CONFIRMED",
            "is_current_snapshot_tail": False,
            "is_current_observation": True,
        },
        "as_of": {"verified": True},
        "readiness": {"status": "NESTING_CONFIRMED"},
        "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        "event_id": "first-anchor",
        "event_revision": "",
    }
    event["event_revision"] = bsp_event_revision(event)
    assert _eligible_first_anchor(event) is True

    neither_current = deepcopy(event)
    neither_current["locator_confirmation"]["is_current_observation"] = False
    neither_current["event_revision"] = bsp_event_revision(neither_current)
    assert _eligible_first_anchor(neither_current) is False

    second = deepcopy(event)
    second["bsp_family"] = "second"
    second["event_revision"] = bsp_event_revision(second)
    assert _eligible_first_anchor(second) is False
