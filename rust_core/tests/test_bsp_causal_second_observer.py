from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS = Path(__file__).resolve().parent
for path in (SRC, TESTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_bsp_original_style_first_second import _causal_anchor
from test_second_class_bsp_events import _production_l1_fixture


def _observer_bundle(side: str) -> tuple[dict, dict]:
    levels, _ = _production_l1_fixture(side)
    first_l1 = deepcopy(levels["L1"]["segments"][0])
    departure = deepcopy(levels["L1"]["segments"][1])
    levels["L1"]["segments"] = [first_l1, departure]
    centers = (
        [
            {
                "parent_level": "L1",
                "parent_segment_idx": 0,
                "is_sure": True,
                "parent_is_sure": True,
                "terminal_child_is_sure": True,
                "core_segment_indices": [0, 1, 2],
                "segment_indices": [0, 1, 2],
                "zd": 96.0,
                "zg": 100.0,
            },
            {
                "parent_level": "L1",
                "parent_segment_idx": 0,
                "is_sure": True,
                "parent_is_sure": True,
                "terminal_child_is_sure": True,
                "core_segment_indices": [0, 1, 2],
                "segment_indices": [0, 1, 2],
                "zd": 90.0,
                "zg": 95.0,
            },
        ]
        if side == "buy"
        else [
            {
                "parent_level": "L1",
                "parent_segment_idx": 0,
                "is_sure": True,
                "parent_is_sure": True,
                "terminal_child_is_sure": True,
                "core_segment_indices": [0, 1, 2],
                "segment_indices": [0, 1, 2],
                "zd": 100.0,
                "zg": 105.0,
            },
            {
                "parent_level": "L1",
                "parent_segment_idx": 0,
                "is_sure": True,
                "parent_is_sure": True,
                "terminal_child_is_sure": True,
                "core_segment_indices": [0, 1, 2],
                "segment_indices": [0, 1, 2],
                "zd": 106.0,
                "zg": 110.0,
            },
        ]
    )
    bundle = {
        "levels": levels,
        "centers_by_level": {"L0": centers},
        "analysis_report": {
            "levels": [
                {
                    "level": "L0",
                    "payload": {
                        "final_boundary_pending_units": [
                            {
                                "unit_type": "boundary_pending",
                                "boundary_pending_side": "suffix",
                                "segment_indices": [6, 7, 8],
                                "direction": "down" if side == "buy" else "up",
                            }
                        ]
                    },
                }
            ]
        },
    }
    record = _causal_anchor(levels, as_of_root=2)
    if side == "sell":
        from chan_bsp.events import bsp_event_revision
        from chan_bsp.online.identity import stable_l0_trend_turn_anchor_id

        event = record["event"]
        event["side"] = "sell"
        event["event_id"] = stable_l0_trend_turn_anchor_id(
            symbol="XAUUSD",
            base_level="1M",
            target_level="L1",
            side="sell",
            causal_leg_source_fingerprint=event["causal_leg"]["source_fingerprint"],
            locator_source_fingerprint=event["locator_leg"]["source_fingerprint"],
        )
        event["causal_leg"]["direction"] = "up"
        event["critical_leg"]["direction"] = "up"
        event["event_revision"] = bsp_event_revision(event)
        record["event_id"] = event["event_id"]
        record["event_revision"] = event["event_revision"]
    return bundle, record


def _append(record: dict) -> list[dict]:
    from chan_bsp.online.l0_trend_turn_anchor import append_realtime_l0_trend_turn_anchor

    return append_realtime_l0_trend_turn_anchor(
        [],
        event=record["event"],
        clock={
            "as_of_root_l0_idx": 2,
            "as_of_bar_close_time": "2026-01-01 09:02:00",
            "generation_seq": 2,
        },
    )


def test_causal_second_observer_buy_and_sell_is_prior_prefix_only():
    from chan_bsp.online.second_class_observer import (
        observe_prospective_second_class_setups,
    )

    for side, code in (("buy", "2B"), ("sell", "2S")):
        bundle, record = _observer_bundle(side)
        ledger = _append(record)
        assert observe_prospective_second_class_setups(
            bundle=bundle,
            first_class_events=[],
            l0_trend_turn_anchor_ledger=ledger,
            symbol="XAUUSD",
            base_level="1M",
            as_of_root_l0_idx=2,
            snapshot_revision="sha256:same-prefix",
        ) == []
        events = observe_prospective_second_class_setups(
            bundle=bundle,
            first_class_events=[],
            l0_trend_turn_anchor_ledger=ledger,
            symbol="XAUUSD",
            base_level="1M",
            as_of_root_l0_idx=8,
            snapshot_revision="sha256:later-prefix",
        )
        assert len(events) == 1
        assert events[0]["bsp_code"] == code
        assert events[0]["second_class_path"] == (
            "small_level_to_large_level_engineering_anchor"
        )
        assert events[0]["anchor_reference"]["kind"] == (
            "causal_l0_trend_turn_evidence"
        )
        assert events[0]["claims_lower_level_first_class"] is False


def test_causal_second_observer_prewatch_then_watch_uses_official_l0_core():
    from chan_bsp.online.second_class_observer import (
        observe_prospective_second_class_setups,
    )

    bundle, record = _observer_bundle("buy")
    ledger = _append(record)
    prewatch = observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[],
        l0_trend_turn_anchor_ledger=ledger,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=8,
        snapshot_revision="sha256:prewatch",
    )[0]
    assert prewatch["analysis_state"] == "PREWATCH"
    assert prewatch["readiness"]["status"] == "WAIT_L0_MOVEMENT_CORE"

    bundle = deepcopy(bundle)
    payload = bundle["analysis_report"]["levels"][0]["payload"]
    payload["centers"] = [{"core_segment_indices": [0, 1, 2]}]
    watch = observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[],
        l0_trend_turn_anchor_ledger=ledger,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=8,
        snapshot_revision="sha256:watch",
    )[0]
    # A core outside the prospective tail does not graduate it.
    assert watch["watch_stage_eligibility"]["status"] == "PREWATCH"
    payload["centers"] = [{"core_segment_indices": [6, 7, 8]}]
    watch = observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[],
        l0_trend_turn_anchor_ledger=ledger,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=8,
        snapshot_revision="sha256:watch-2",
    )[0]
    assert watch["watch_stage_eligibility"]["status"] == "READY"
    assert watch["readiness"]["status"] == "PROSPECTIVE_TAIL_WATCH"


def test_same_level_realtime_anchor_wins_over_causal_anchor_for_same_tail():
    from chan_bsp.online.second_class_observer import (
        observe_prospective_second_class_setups,
    )

    bundle, record = _observer_bundle("buy")
    same_level = {
        "event_id": "same-level-first",
        "event_revision": "sha256:same-level",
        "bsp_family": "first",
        "bsp_code": "1B",
        "side": "buy",
        "target_level": "L1",
        "critical_leg": {
            "source_fingerprint": record["event"]["causal_leg"]["source_fingerprint"]
        },
    }
    from test_bsp_prospective_tail import _realtime_first_anchor_envelope

    same_level_envelope = _realtime_first_anchor_envelope(same_level, bundle)
    events = observe_prospective_second_class_setups(
        bundle=bundle,
        first_class_events=[same_level_envelope],
        l0_trend_turn_anchor_ledger=_append(record),
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=8,
        snapshot_revision="sha256:dedupe",
    )
    assert len(events) == 1
    assert events[0]["second_class_path"] == "same_level_realtime_first_anchor"


def test_current_structure_rebinding_ignores_historical_locator_tail_and_global_revision():
    from chan_bsp.events import bsp_event_revision
    from chan_bsp.online.l0_trend_turn_anchor import (
        validate_realtime_l0_trend_turn_anchor_current_structure,
    )

    bundle, record = _observer_bundle("buy")
    record = deepcopy(record)
    record["event"]["locator_confirmation"]["is_current_snapshot_tail"] = False
    record["event"]["revisions"]["structure_manifest_revision"] = "sha256:changed"
    record["event"]["event_revision"] = bsp_event_revision(record["event"])
    record["event_revision"] = record["event"]["event_revision"]
    valid, reason = validate_realtime_l0_trend_turn_anchor_current_structure(
        record,
        bundle=bundle,
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=8,
    )
    assert valid, reason


def test_orchestrator_supersedes_causal_setup_when_same_level_anchor_replaces_tail():
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    causal_event = {
        "bsp_family": "second",
        "side": "buy",
        "second_class_path": "small_level_to_large_level_engineering_anchor",
        "prospective_tail": {"tail_id": "tail-same"},
    }
    setup = {
        "hypothesis_id": "setup-causal",
        "state": "WATCH_L1",
        "last_event": causal_event,
        "event_id": "tail-same",
        "event_revision": "sha256:causal",
    }
    observer._state["setups"] = {"setup-causal": setup}
    observer._supersede_causal_setups_replaced_by_same_level(
        events=[
            {
                "bsp_family": "second",
                "side": "buy",
                "second_class_path": "same_level_realtime_first_anchor",
                "prospective_tail": {"tail_id": "tail-same"},
            }
        ],
        clock={
            "as_of_bar_close_time": "2026-01-01 09:10:00",
            "generation_seq": 2,
            "as_of_bar_seq": 2,
            "snapshot_revision": "sha256:clock",
            "rules_revision": "rules",
        },
    )
    assert setup["state"] == "SUPERSEDED"
    assert observer._state["signal_journal"][-1]["reason"] == (
        "same_level_realtime_anchor_replaced_causal_setup"
    )
