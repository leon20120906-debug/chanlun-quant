from __future__ import annotations

import copy
from datetime import datetime, timedelta

import pytest

from chan_recursive_engine.signals.nested_live_journal import (
    JsonlJournalStore,
    NestedLiveJournal,
    reconcile_observation,
)


def observation(at, revision, hypotheses, *, price=100.0, blocked=False):
    observed = datetime.fromisoformat(at.replace("Z", "+00:00"))
    return {
        "symbol": "XAUUSD",
        "observed_at": at,
        "market_time": (observed + timedelta(hours=8)).strftime("%Y.%m.%d %H:%M:%S"),
        "source_revision": revision,
        "mode": "live_observation",
        "current_price": price,
        "quality_blocked": blocked,
        "hypotheses": hypotheses,
    }


def hypothesis(stage="armed", *, hypothesis_id="long-1", kind="continuation", reopened=False):
    item = {
        "id": hypothesis_id,
        "kind": kind,
        "side": "long",
        "stage": stage,
        "anchor": {"time": "2026.09.22 09:00:00", "price": 95.0},
        "invalidation": {"price": 92.0, "comparison": "lt"},
        "structure": {"level": "L1", "segments": [10, 11, 12]},
        "operation_eligible": True,
        "policy_passed": True,
    }
    if stage in {"triggered", "confirmed"}:
        item["trigger_evidence_at"] = "2026.09.22 09:31:00"
    if reopened:
        item["reopened"] = True
    return item


def test_direct_fresh_confirmation_is_eligible_but_initial_confirmation_is_history():
    state, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "r1", [hypothesis("prewatch")])
    )
    confirmed = hypothesis("confirmed")
    confirmed["trigger_price"] = 102.25
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:31:00Z", "r2", [confirmed], price=103.0),
    )
    record = state["hypotheses"]["long-1"]
    assert [event["type"] for event in events] == ["fresh_trigger", "confirmed"]
    assert record["trigger_classification"] == "fresh_trigger"
    assert record["trigger_price"] == 102.25
    assert record["trigger_evidence_at"] == "2026.09.22 09:31:00"
    assert record["operation_eligible"] is True

    initial, events = reconcile_observation(
        None,
        observation("2026-09-22T01:31:00Z", "h1", [hypothesis("confirmed")]),
    )
    initial_record = initial["hypotheses"]["long-1"]
    assert initial_record["trigger_classification"] == "historical_discovery"
    assert initial_record["operation_eligible"] is False
    assert [event["type"] for event in events] == ["first_seen", "discovered_trigger"]


def test_local_invalidation_freezes_fails_and_reopens_only_for_new_terminal():
    pending = hypothesis("prewatch")
    pending["invalidation"]["active_before_trigger"] = False
    pending["local_invalidation"] = {"price": 98.0, "comparison": "lt"}
    pending["terminal_candidate_key"] = "terminal-low-1"
    state, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "l1", [pending], price=99.0)
    )

    triggered = hypothesis("triggered")
    triggered["invalidation"]["active_before_trigger"] = False
    triggered["local_invalidation"] = {"price": 98.0, "comparison": "lt"}
    triggered["terminal_candidate_key"] = "terminal-low-1"
    state, _ = reconcile_observation(
        state,
        observation("2026-09-22T01:31:00Z", "l2", [triggered], price=101.0),
    )
    record = state["hypotheses"]["long-1"]
    assert record["frozen_invalidation"]["price"] == 92.0
    assert record["trigger_market_time"] == "2026.09.22 09:31:00"
    assert record["frozen_terminal_candidate_key"] == "terminal-low-1"
    assert record["frozen_local_invalidation"] == {
        "price": 98.0,
        "comparison": "lt",
        "source": "local_trigger_invalidation",
    }

    stale_redraw = copy.deepcopy(triggered)
    stale_redraw["local_invalidation"] = {"price": 97.0, "comparison": "lt"}
    stale_redraw["terminal_candidate_key"] = "terminal-low-2"
    stale_redraw["terminal_candidate_extreme"] = {
        "time": "2026.09.22 09:30:59",
        "price": 97.0,
    }
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:32:00Z", "l3", [stale_redraw], price=99.0),
    )
    record = state["hypotheses"]["long-1"]
    assert record["lifecycle"] == "active"
    assert record["terminal_candidate_key"] == "terminal-low-1"
    assert events == []

    crossed = copy.deepcopy(pending)
    crossed["local_invalidation"]["price"] = 97.0
    crossed["local_invalidation"]["triggered"] = True
    crossed["local_invalidation"]["triggered_at"] = "2026.09.22 09:31:30"
    crossed["candidate_extreme_broken"] = True
    crossed["terminal_candidate_key"] = "terminal-low-2"
    crossed["terminal_candidate_extreme"] = {
        "time": "2026.09.22 09:31:30",
        "price": 97.0,
    }
    state, events = reconcile_observation(
        state,
        observation(
            "2026-09-22T01:33:00Z", "l4", [crossed], price=99.0, blocked=True
        ),
    )
    assert state["hypotheses"]["long-1"]["lifecycle"] == "suspended"
    assert state["hypotheses"]["long-1"]["failed_at"] is None
    assert [event["type"] for event in events] == ["suspended"]

    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:34:00Z", "l5", [crossed], price=99.0),
    )
    record = state["hypotheses"]["long-1"]
    assert record["lifecycle"] == "failed"
    assert record["operation_eligible"] is False
    assert record["frozen_local_invalidation"]["price"] == 98.0
    assert record["terminal_candidate_key"] == "terminal-low-1"
    assert record["frozen_terminal_candidate_key"] == "terminal-low-1"
    assert events[-1]["type"] == "failed"
    assert events[-1]["reason"] == "local_price_invalidated"
    assert events[-1]["boundary_scope"] == "local"
    assert events[-1]["breach_observed_by"] == "closed_bar_path"
    assert events[-1]["broke_at"] == "2026.09.22 09:31:30"

    next_terminal = copy.deepcopy(pending)
    next_terminal["terminal_candidate_key"] = "terminal-low-2"
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:35:00Z", "l6", [next_terminal], price=99.0),
    )
    record = state["hypotheses"]["long-1"]
    assert record["current_episode"] == 2
    assert record["lifecycle"] == "active"
    assert record["first_seen"] == "2026-09-22T01:35:00Z"
    assert events[0]["type"] == "reopened"
    assert events[0]["reason"] == "terminal_candidate_changed"


def test_pretrigger_candidate_key_change_cannot_borrow_old_first_seen():
    old = hypothesis("prewatch")
    old["terminal_candidate_key"] = "terminal-low-old"
    state, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "k1", [old])
    )
    state, _ = reconcile_observation(
        state, observation("2026-09-22T01:35:00Z", "k2", [old])
    )

    new_trigger = hypothesis("triggered")
    new_trigger["terminal_candidate_key"] = "terminal-low-new"
    new_trigger["trigger_evidence_at"] = "2026.09.22 09:32:00"
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:36:00Z", "k3", [new_trigger], price=101.0),
    )
    record = state["hypotheses"]["long-1"]
    assert record["current_episode"] == 2
    assert record["first_seen_market_time"] == "2026.09.22 09:36:00"
    assert record["trigger_classification"] == "historical_discovery"
    assert record["operation_eligible"] is False
    assert [event["type"] for event in events] == [
        "candidate_replaced",
        "first_seen",
        "discovered_trigger",
    ]


def test_observation_time_drives_lifecycle_and_trigger_freezes_boundary():
    first_at = "2026-09-22T01:30:00+00:00"
    state, events = reconcile_observation(None, observation(first_at, "r1", [hypothesis()]))
    record = state["hypotheses"]["long-1"]
    assert record["first_seen"] == first_at
    assert record["first_seen"] != record["anchor"]["time"]
    assert [event["sequence"] for event in events] == [1]

    trigger_at = "2026-09-22T01:31:00+00:00"
    state, events = reconcile_observation(
        state, observation(trigger_at, "r2", [hypothesis("triggered")], price=101.5)
    )
    record = state["hypotheses"]["long-1"]
    assert record["triggered_at"] == trigger_at
    assert record["trigger_price"] == 101.5
    assert record["frozen_invalidation"] == {
        "price": 92.0,
        "comparison": "lt",
        "source": "trigger_invalidation",
    }
    assert [event["type"] for event in events] == ["fresh_trigger"]
    assert record["operation_eligible"] is True

    moved = hypothesis("triggered")
    moved["anchor"]["price"] = 98.0
    moved["policy_passed"] = False
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:32:00+00:00", "r3", [moved], price=99.0),
    )
    record = state["hypotheses"]["long-1"]
    assert record["trigger_price"] == 101.5
    assert record["frozen_invalidation"]["price"] == 92.0
    assert record["operation_eligible"] is False
    assert events[0]["type"] == "operation_eligibility_changed"
    assert events[0]["operation_blocked_reason"] == "upstream_policy_failed"


def test_idempotency_and_reverse_time_rejection():
    current = observation(
        "2026-09-22T01:30:00Z", {"snapshot": 1}, [hypothesis("prewatch")]
    )
    state, _ = reconcile_observation(None, current)
    before = copy.deepcopy(state)
    repeated, events = reconcile_observation(state, current)
    assert repeated == before
    assert events == []
    with pytest.raises(ValueError, match="moved backwards"):
        reconcile_observation(
            state,
            observation("2026-09-22T01:29:59Z", {"snapshot": 2}, []),
        )

    market_reversal = observation(
        "2026-09-22T01:31:00Z", {"snapshot": 3}, [hypothesis("prewatch")]
    )
    market_reversal["market_time"] = "2026.09.22 09:29:59"
    with pytest.raises(ValueError, match="market_time moved backwards"):
        reconcile_observation(state, market_reversal)


def test_warning_retraction_structure_revision_and_explicit_reopen_episode():
    state, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "r1", [hypothesis("armed")])
    )
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:31:00Z", "r2", [hypothesis("prewatch")]),
    )
    assert [event["type"] for event in events] == ["warning_retracted"]

    revoked_at = "2026-09-22T01:32:00Z"
    state, events = reconcile_observation(state, observation(revoked_at, "r3", []))
    record = state["hypotheses"]["long-1"]
    assert record["lifecycle"] == "revoked"
    assert record["revoked_at"] == revoked_at
    assert events[0]["type"] == "structure_revised"

    reopened_at = "2026-09-22T01:33:00Z"
    state, events = reconcile_observation(
        state,
        observation(reopened_at, "r4", [hypothesis("setup", reopened=True)]),
    )
    record = state["hypotheses"]["long-1"]
    assert record["current_episode"] == 2
    assert len(record["episodes"]) == 2
    assert record["episodes"][0]["revoked_at"] == revoked_at
    assert record["episodes"][1]["first_seen"] == reopened_at
    assert events[0]["type"] == "reopened"


def test_missing_trigger_is_retracted_unless_price_failed():
    def triggered_state():
        state, _ = reconcile_observation(
            None, observation("2026-09-22T01:30:00Z", "r1", [hypothesis("armed")])
        )
        return reconcile_observation(
            state,
            observation(
                "2026-09-22T01:31:00Z", "r2", [hypothesis("triggered")], price=101.0
            ),
        )[0]

    state, events = reconcile_observation(
        triggered_state(), observation("2026-09-22T01:32:00Z", "r3", [], price=96.0)
    )
    assert state["hypotheses"]["long-1"]["lifecycle"] == "retracted"
    assert events[0]["type"] == "retracted"
    assert events[0]["reason"] == "structure_revised"

    state, events = reconcile_observation(
        triggered_state(), observation("2026-09-22T01:32:00Z", "r3", [], price=91.0)
    )
    assert state["hypotheses"]["long-1"]["lifecycle"] == "failed"
    assert events[0]["type"] == "failed"
    assert events[0]["reason"] == "price_invalidated"

    confirmed, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "c1", [hypothesis("armed")])
    )
    confirmed, _ = reconcile_observation(
        confirmed,
        observation("2026-09-22T01:31:00Z", "c2", [hypothesis("confirmed")], price=101.0),
    )
    confirmed, events = reconcile_observation(
        confirmed, observation("2026-09-22T01:32:00Z", "c3", [], price=100.0)
    )
    assert confirmed["hypotheses"]["long-1"]["lifecycle"] == "retracted"
    assert confirmed["hypotheses"]["long-1"]["confirmed_at"] == "2026-09-22T01:31:00Z"
    assert events[0]["type"] == "retracted"


def test_quality_block_suspends_without_erasing_then_resumes():
    state, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "r1", [hypothesis("armed")])
    )
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:31:00Z", "r2", [], blocked=True, price=90.0),
    )
    record = state["hypotheses"]["long-1"]
    assert record["lifecycle"] == "suspended"
    assert record["eligible"] is False
    assert record["revoked_at"] is None
    assert [event["type"] for event in events] == ["suspended"]

    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:32:00Z", "r3", [hypothesis("armed")]),
    )
    assert state["hypotheses"]["long-1"]["lifecycle"] == "active"
    assert state["hypotheses"]["long-1"]["eligible"] is True
    assert [event["type"] for event in events] == ["resumed"]


def test_jsonl_store_flushes_events_and_restores_state(tmp_path):
    state, events = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "r1", [hypothesis("prewatch")])
    )
    store = JsonlJournalStore(tmp_path / "journal.jsonl")
    store.append_and_replace_state(state, events)

    restarted = JsonlJournalStore(tmp_path / "journal.jsonl")
    assert restarted.load_state() == state
    assert restarted.load_events() == events

    next_state, next_events = reconcile_observation(
        restarted.load_state(),
        observation("2026-09-22T01:31:00Z", "r2", [hypothesis("armed")]),
    )
    restarted.append_and_replace_state(next_state, next_events)
    assert [item["sequence"] for item in restarted.load_events()] == [1]
    assert restarted.load_state()["last_observed_at"] == "2026-09-22T01:31:00Z"



def test_historical_discovery_and_replay_mode_never_become_operation_eligible(tmp_path):
    discovered = observation(
        "2026-09-22T01:30:00Z", "r1", [hypothesis("triggered")], price=101.0
    )
    journal = NestedLiveJournal(tmp_path / "live_journal")
    state, events = journal.observe(discovered)
    record = state["hypotheses"]["long-1"]
    assert record["historical_discovery"] is True
    assert record["operation_eligible"] is False
    assert [event["type"] for event in events] == ["first_seen", "discovered_trigger"]

    replay_journal = NestedLiveJournal(tmp_path / "replay_journal")
    recovery_calls = 0
    original_recovery = replay_journal.store._recover_state_and_key_locked

    def counted_recovery():
        nonlocal recovery_calls
        recovery_calls += 1
        return original_recovery()

    replay_journal.store._recover_state_and_key_locked = counted_recovery
    replay = observation(
        "2026-09-22T01:31:00Z", "r2", [hypothesis("armed", hypothesis_id="long-2")]
    )
    replay["mode"] = "raw_bar_prefix_replay"
    replay_journal.observe(replay)
    triggered = hypothesis("triggered", hypothesis_id="long-2")
    triggered["trigger_evidence_at"] = "2026.09.22 09:31:00"
    replay_trigger = observation("2026-09-22T01:32:00Z", "r3", [triggered], price=101.0)
    replay_trigger["mode"] = "raw_bar_prefix_replay"
    state, events = replay_journal.observe(replay_trigger)
    record = state["hypotheses"]["long-2"]
    assert record["trigger_classification"] == "fresh_trigger"
    assert record["operation_eligible"] is False
    assert events[0]["operation_blocked_reason"] == "non_live_mode"
    assert recovery_calls == 1

    event_path = tmp_path / "replay_journal" / "observations.jsonl"
    with event_path.open("ab") as handle:
        handle.write(b'{"record_type":')
    restarted = NestedLiveJournal(tmp_path / "replay_journal")
    same_state, same_events = restarted.observe(replay_trigger)
    assert same_state == state
    assert same_events == []
    assert (tmp_path / "replay_journal" / "observations.jsonl").exists()
    assert (tmp_path / "replay_journal" / "state.json").exists()
    assert (tmp_path / "replay_journal" / "observations.jsonl.quarantine").exists()

    snapshot = observation("2026-09-22T01:30:00Z", "s1", [])
    snapshot["mode"] = "snapshot_review"
    snapshot_state, _ = NestedLiveJournal(tmp_path / "snapshot_journal").observe(snapshot)
    assert snapshot_state["last_mode"] == "snapshot_review"


def test_journal_rejects_symbol_and_mode_changes():
    state, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "r1", [hypothesis()])
    )
    changed_symbol = observation("2026-09-22T01:31:00Z", "r2", [hypothesis()])
    changed_symbol["symbol"] = "BTCUSDT"
    with pytest.raises(ValueError, match="symbol"):
        reconcile_observation(state, changed_symbol)

    changed_mode = observation("2026-09-22T01:31:00Z", "r2", [hypothesis()])
    changed_mode["mode"] = "raw_bar_prefix_replay"
    with pytest.raises(ValueError, match="mode"):
        reconcile_observation(state, changed_mode)


def test_old_trigger_evidence_blocks_operation_but_does_not_use_anchor_time():
    cases = [
        ({"trigger_evidence_at": "2026.09.22 09:29:59"}, "trigger_evidence_predates_episode"),
        ({"trigger_evidence_at": "2026.09.22 09:31:01"}, "trigger_evidence_is_in_the_future"),
        ({"operation_eligible": False}, "upstream_ineligible"),
        ({"policy_passed": False}, "upstream_policy_failed"),
        ({"trigger_evidence_at": None}, "missing_trigger_evidence_time"),
    ]
    for index, (changes, expected_reason) in enumerate(cases):
        state, _ = reconcile_observation(
            None,
            observation(
                "2026-09-22T01:30:00Z", f"r{index}-1", [hypothesis("armed")]
            ),
        )
        triggered = hypothesis("triggered")
        triggered.update(changes)
        state, events = reconcile_observation(
            state,
            observation(
                "2026-09-22T01:31:00Z", f"r{index}-2", [triggered], price=101.0
            ),
        )
        record = state["hypotheses"]["long-1"]
        assert record["operation_eligible"] is False
        assert record["anchor"]["time"] == "2026.09.22 09:00:00"
        assert events[0]["operation_blocked_reason"] == expected_reason

    growing = hypothesis("prewatch")
    growing["invalidation"]["active_before_trigger"] = False
    state, _ = reconcile_observation(
        None, observation("2026-09-22T01:30:00Z", "b1-1", [growing])
    )
    state, events = reconcile_observation(
        state,
        observation("2026-09-22T01:31:00Z", "b1-2", [growing], price=90.0),
    )
    assert state["hypotheses"]["long-1"]["lifecycle"] == "active"
    assert events == []
