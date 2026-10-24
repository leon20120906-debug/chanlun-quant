from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _event(
    *,
    event_id: str = "bsp_1",
    event_revision: str = "sha256:rev-1",
    bsp_code: str = "3B",
    family: str = "third",
    state: str = "STRUCTURAL_CANDIDATE",
    readiness: str = "NESTING_SCOPE_READY",
    current_tail: bool = False,
    structure_time: str = "2026-01-01 09:03:00",
    confirmed_at: str = "",
) -> dict:
    side = "buy" if bsp_code.endswith("B") else "sell"
    triggered = state == "TRIGGERED"
    effective_readiness = "NESTING_CONFIRMED" if triggered else readiness
    return {
        "schema_version": "chan_bsp_event_v1",
        "event_id": event_id,
        "event_revision": event_revision,
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": family,
        "bsp_type": {
            "1B": "first_buy",
            "1S": "first_sell",
            "2B": "second_buy",
            "2S": "second_sell",
            "3B": "third_buy",
            "3S": "third_sell",
        }[bsp_code],
        "bsp_code": bsp_code,
        "side": side,
        "analysis_state": state,
        "state": state,
        "structure_time": structure_time,
        "event_time": structure_time,
        "event_price": 100.0,
        "critical_leg": {
            "source_fingerprint": "sha256:critical",
            "root_l0_segment_indices": [1, 2, 3],
        },
        "center": {
            "source_fingerprint": "sha256:center",
            "zd": 95.0,
            "zg": 99.0,
        },
        "readiness": {"status": effective_readiness, "blocker": ""},
        "locator_confirmation": {
            "status": "CONFIRMED" if confirmed_at else "PENDING",
            "confirmed_at": confirmed_at,
            "is_current_snapshot_tail": current_tail,
            "confirmation_revision": "sha256:macd",
            "evidence_complete_at_root_l0_idx": 3 if confirmed_at else None,
        },
        "evidence_complete_at_root_l0_idx": 3 if confirmed_at else None,
        "revisions": {
            "bsp_rules_revision": "bsp-rules-v1",
            "structure_manifest_revision": "sha256:structure",
            "center_revision": "sha256:centers",
            "snapshot_revision": "sha256:snapshot",
            "macd_revision": "sha256:macd",
        },
        "as_of": {
            "root_l0_idx": 3,
            "snapshot_mode": "prefix_recomputed",
            "verified": True,
        },
        "formal_bsp": True,
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
        },
        "execution_authorization": (
            {
                "status": "BLOCKED",
                "local_audit_allowed": True,
                "ea_export_allowed": False,
                "reasons": [
                    "human_acceptance_not_recorded",
                    "original_text_entity_equivalence_unproven",
                ],
            }
            if triggered
            else {}
        ),
        "actionability": {
            "status": "LOCAL_AUDIT_ONLY" if triggered else "ANALYSIS_ONLY",
        },
        "trigger": {
            "status": "TRIGGERED" if triggered else "PENDING",
        },
        "delivery": {
            "status": "LOCAL_AUDIT_PENDING" if triggered else "PENDING"
        },
    }


def _as_ready(
    event: dict,
    *,
    confirmed_at: str,
    current_tail: bool = True,
) -> dict:
    ready = deepcopy(event)
    ready.update({"analysis_state": "TRIGGERED", "state": "TRIGGERED"})
    ready["readiness"] = {"status": "NESTING_CONFIRMED", "blocker": ""}
    ready["locator_confirmation"].update(
        {
            "status": "CONFIRMED",
            "confirmed_at": confirmed_at,
            "is_current_snapshot_tail": current_tail,
            "evidence_complete_at_root_l0_idx": 3,
        }
    )
    ready["evidence_complete_at_root_l0_idx"] = 3
    ready["formal_bsp"] = True
    ready["semantic_mapping"] = {
        "status": "engineering_only",
        "claims_original_text_equivalence": False,
    }
    ready["execution_authorization"] = {
        "status": "BLOCKED",
        "local_audit_allowed": True,
        "ea_export_allowed": False,
        "reasons": [
            "human_acceptance_not_recorded",
            "original_text_entity_equivalence_unproven",
        ],
    }
    ready["actionability"] = {"status": "LOCAL_AUDIT_ONLY"}
    ready["trigger"] = {"status": "TRIGGERED"}
    ready["delivery"] = {"status": "LOCAL_AUDIT_PENDING"}
    return ready


def _clock(
    seq: int,
    minute: int,
    *,
    generation: int | None = None,
    rules_revision: str = "bsp-rules-v1",
) -> dict:
    return {
        "as_of_bar_seq": seq,
        "as_of_bar_close_time": f"2026-01-01 09:{minute:02d}:00",
        "generation_seq": generation if generation is not None else seq,
        "snapshot_revision": f"sha256:snapshot-{seq}",
        "rules_revision": rules_revision,
    }


def _bundle(
    *events: dict,
    snapshot_revision: str = "sha256:snapshot-1",
    cutoff: int = 3,
    market_structure_snapshot: dict | None = None,
) -> dict:
    from chan_bsp.events import bsp_event_revision

    normalized = []
    for raw in events:
        event = deepcopy(raw)
        event.setdefault("as_of", {})
        event["as_of"].update(
            {
                "root_l0_idx": cutoff,
                "snapshot_mode": "prefix_recomputed",
                "verified": True,
                "snapshot_revision": snapshot_revision,
            }
        )
        event.setdefault("revisions", {})["snapshot_revision"] = snapshot_revision
        if str(event.get("schema_version") or "") == "chan_bsp_event_v1":
            event["event_revision"] = bsp_event_revision(event)
        normalized.append(event)
    payload = {
        "schema_version": "chan_bsp_events_v1",
        "status": "ok",
        "official_engine": "sidepath_same_level",
        "input_validation": {"passed": True},
        "symbol": "XAUUSD",
        "base_level": "1M",
        "snapshot_revision": snapshot_revision,
        "as_of_root_l0_idx": cutoff,
        "events": normalized,
    }
    if market_structure_snapshot is not None:
        payload["market_structure_snapshot"] = deepcopy(
            market_structure_snapshot
        )
    return payload


def _market_snapshot(
    *,
    source_revision: str,
    close_time: str,
    close: float = 100.0,
) -> dict:
    return {
        "schema_version": "chan_market_structure_snapshot_v1",
        "rules_revision": "chan-l1-market-structure-lesson20-21-49-v1",
        "status": "ok",
        "scope": {
            "symbol": "XAUUSD",
            "base_level": "1M",
            "target_level": "L1",
        },
        "as_of": {
            "bar_close_time": close_time,
            "close": close,
            "root_l0_idx": 3,
            "source_structure_snapshot_revision": source_revision,
        },
        "reference_center": {"content_fingerprint": "center-current"},
        "price_position": {"code": "INSIDE_CENTER"},
        "third_point_status": {},
        "chan_state": {"code": "INSIDE_CENTER_EXTENSION"},
        "decision": {
            "action": "WAIT",
            "entry_authorized": False,
            "ea_export_allowed": False,
        },
        "snapshot_revision": f"sha256:market-{close_time}-{close}",
    }


def test_online_state_persists_current_market_structure_snapshot_and_reloads(
    tmp_path: Path,
) -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    path = tmp_path / "online-state.json"
    observer = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
        state_path=path,
    )
    market = _market_snapshot(
        source_revision="sha256:snapshot-1",
        close_time="2026-01-01 09:04:00",
    )
    state = observer.observe(
        event_bundle=_bundle(
            snapshot_revision="sha256:snapshot-1",
            market_structure_snapshot=market,
        ),
        clock=_clock(1, 4),
    )

    assert state["market_structure_snapshot"] == market
    restarted = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
        state_path=path,
    )
    assert restarted.snapshot()["market_structure_snapshot"] == market


def test_online_state_rejects_stale_market_structure_snapshot_binding() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    stale = _market_snapshot(
        source_revision="sha256:old",
        close_time="2026-01-01 09:04:00",
    )

    with pytest.raises(
        ValueError,
        match="market structure snapshot source revision mismatch",
    ):
        observer.observe(
            event_bundle=_bundle(
                snapshot_revision="sha256:snapshot-1",
                market_structure_snapshot=stale,
            ),
            clock=_clock(1, 4),
        )


def test_blocked_prefix_invalidates_market_structure_snapshot() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    market = _market_snapshot(
        source_revision="sha256:snapshot-1",
        close_time="2026-01-01 09:04:00",
    )
    observer.observe(
        event_bundle=_bundle(
            snapshot_revision="sha256:snapshot-1",
            market_structure_snapshot=market,
        ),
        clock=_clock(1, 4),
    )

    blocked = observer.record_blocked_observation(
        clock=_clock(2, 5),
        reason="official_bundle_invalid",
    )

    assert blocked["market_structure_snapshot"]["status"] == "blocked"
    assert blocked["market_structure_snapshot"]["as_of"][
        "bar_close_time"
    ] == "2026-01-01 09:05:00"
    assert blocked["market_structure_snapshot"]["decision"][
        "entry_authorized"
    ] is False


def test_online_state_machine_emits_once_and_records_all_four_times() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    candidate = _event(readiness="BLOCKED", current_tail=True)
    first = observer.observe(
        event_bundle=_bundle(candidate, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 4),
    )
    assert first["current_decision"]["emitted"] is False
    assert first["open_setups"][0]["state"] == "WATCH_L1"

    waiting = deepcopy(candidate)
    waiting["readiness"]["status"] = "NESTING_SCOPE_READY"
    second = observer.observe(
        event_bundle=_bundle(waiting, snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 5),
    )
    assert second["open_setups"][0]["state"] == "WAIT_L0_CONFIRM"

    ready = _as_ready(
        waiting,
        confirmed_at="2026-01-01 09:05:00",
    )
    third = observer.observe(
        event_bundle=_bundle(ready, snapshot_revision="sha256:snapshot-3"),
        clock=_clock(3, 6),
    )

    assert third["current_decision"]["emitted"] is True
    assert third["current_decision"]["signal"]["bsp_code"] == "3B"
    assert len(third["outbox"]) == 1
    emitted = third["outbox"][0]
    assert emitted["anchor_time"] == "2026-01-01 09:03:00"
    assert emitted["first_seen_time"] == "2026-01-01 09:04:00"
    assert emitted["evidence_complete_time"] == "2026-01-01 09:05:00"
    assert emitted["signal_time"] == emitted["decision_cutoff_time"] == "2026-01-01 09:06:00"
    assert emitted["first_seen_generation"] == 1
    assert emitted["is_backfilled"] is False
    assert emitted["delivery_status"] == "LOCAL_AUDIT_ONLY"
    assert emitted["execution_authorization"]["status"] == "BLOCKED"
    assert emitted["execution_authorization"]["ea_export_allowed"] is False
    assert emitted["semantic_mapping"]["status"] == "engineering_only"
    assert [row["to_state"] for row in third["signal_journal"]] == [
        "IDLE",
        "WATCH_L1",
        "WAIT_L0_CONFIRM",
        "READY_NOW",
        "TRIGGERED",
        "EMITTED",
    ]

    fourth = observer.observe(
        event_bundle=_bundle(ready, snapshot_revision="sha256:snapshot-4"),
        clock=_clock(4, 7),
    )
    assert fourth["current_decision"]["emitted"] is False
    assert len(fourth["outbox"]) == 1


def test_ready_event_without_explicit_local_audit_authorization_fails_closed() -> None:
    from chan_bsp.online.observers import observe_event_state

    event = _as_ready(
        _event(current_tail=True),
        confirmed_at="2026-01-01 09:05:00",
    )
    event["_online_source_lane"] = "formal_events"
    event.pop("execution_authorization")

    assert observe_event_state(event) == "WATCH_L1"


def test_blocked_prefix_cancels_open_continuity_and_forces_recovery_warmup() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    candidate = _event(readiness="BLOCKED", current_tail=True)
    first = observer.observe(
        event_bundle=_bundle(
            candidate,
            snapshot_revision="sha256:snapshot-1",
        ),
        clock=_clock(1, 4),
    )
    hypothesis_id = first["open_setups"][0]["hypothesis_id"]

    blocked = observer.record_blocked_observation(
        clock=_clock(2, 5),
        reason="official_bundle_contract_failed",
        details={"errors": ["transient invalid official prefix"]},
    )

    assert blocked["last_clock"]["as_of_bar_seq"] == 2
    assert blocked["open_setups"] == []
    assert blocked["signal_journal"][-1]["reason"] == (
        "blocked_official_bundle_contract_failure"
    )
    assert blocked["blocked_observations"] == [
        {
            "schema_version": "chan_bsp_blocked_observation_v1",
            **_clock(2, 5),
            "reason": "official_bundle_contract_failed",
            "details": {"errors": ["transient invalid official prefix"]},
            "cancelled_open_setup_ids": [hypothesis_id],
            "barrier_active": True,
        }
    ]
    assert blocked["pending_blocked_gap_recovery"] is True

    ready = _as_ready(
        candidate,
        confirmed_at="2026-01-01 09:06:00",
    )
    recovered = observer.observe(
        event_bundle=_bundle(
            ready,
            snapshot_revision="sha256:snapshot-3",
        ),
        clock=_clock(3, 6),
    )

    assert recovered["current_decision"]["emitted"] is False
    assert recovered["outbox"] == []
    assert recovered["open_setups"] == []
    assert recovered["pending_blocked_gap_recovery"] is False
    assert recovered["blocked_observations"][0]["barrier_active"] is False
    assert recovered["blocked_observations"][0]["recovered_at"] == (
        "2026-01-01 09:06:00"
    )
    assert recovered["historical_annotations"][0]["state"] == (
        "BACKFILLED_HISTORICAL_ANCHOR"
    )
    assert recovered["historical_annotations"][0]["reason"] == (
        "blocked_gap_recovery_never_publish"
    )


def test_warmup_and_final_reconciliation_only_backfill_never_emit() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    historical = _event(state="TRIGGERED", current_tail=False, confirmed_at="2026-01-01 09:03:00")
    warmup = observer.observe(
        event_bundle=_bundle(historical, snapshot_revision="sha256:snapshot-10"),
        clock=_clock(10, 20),
        warmup=True,
    )
    assert warmup["outbox"] == []
    assert warmup["open_setups"] == []
    assert warmup["historical_annotations"][0]["state"] == "BACKFILLED_HISTORICAL_ANCHOR"
    assert warmup["historical_annotations"][0]["is_backfilled"] is True

    unseen = _event(event_id="bsp_late", event_revision="sha256:late", bsp_code="1B", family="first")
    reconciled = observer.reconcile_final(
        event_bundle=_bundle(historical, unseen, snapshot_revision="sha256:snapshot-11"),
        clock=_clock(11, 21),
    )
    assert len(reconciled["historical_annotations"]) == 2
    assert reconciled["outbox"] == []
    assert all(row["state"] == "BACKFILLED_HISTORICAL_ANCHOR" for row in reconciled["historical_annotations"])


def test_final_reconciliation_keeps_last_real_market_structure_snapshot() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    market = _market_snapshot(
        source_revision="sha256:snapshot-1",
        close_time="2026-01-01 09:04:00",
    )
    observed = observer.observe(
        event_bundle=_bundle(
            snapshot_revision="sha256:snapshot-1",
            market_structure_snapshot=market,
        ),
        clock=_clock(1, 4),
        warmup=True,
    )
    assert observed["market_structure_snapshot"] == market

    synthetic_clock = {
        **_clock(2, 4, generation=2),
        "as_of_bar_close_time": "2026-01-01 09:04:01",
    }
    reconciled = observer.reconcile_final(
        event_bundle=_bundle(
            snapshot_revision="sha256:snapshot-2",
            market_structure_snapshot=market,
        ),
        clock=synthetic_clock,
    )

    assert reconciled["last_clock"] == _clock(1, 4)
    assert reconciled["last_reconciliation_clock"] == synthetic_clock
    assert reconciled["market_structure_snapshot"] == market
    assert reconciled["market_structure_snapshot"]["as_of"][
        "bar_close_time"
    ] == "2026-01-01 09:04:00"


def test_unfinished_warmup_setup_can_complete_later_without_becoming_backfill() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    waiting = _event(readiness="NESTING_SCOPE_READY", current_tail=True)
    warmup = observer.observe(
        event_bundle=_bundle(waiting, snapshot_revision="sha256:snapshot-10"),
        clock=_clock(10, 20),
        warmup=True,
    )
    assert warmup["historical_annotations"] == []
    assert warmup["open_setups"][0]["state"] == "WAIT_L0_CONFIRM"

    ready = _as_ready(
        waiting,
        confirmed_at="2026-01-01 09:20:00",
    )
    result = observer.observe(
        event_bundle=_bundle(ready, snapshot_revision="sha256:snapshot-11"),
        clock=_clock(11, 21),
    )

    assert result["current_decision"]["emitted"] is True
    assert len(result["outbox"]) == 1


def test_historical_unfinished_warmup_candidate_cannot_seed_realtime_signal() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    historical_waiting = _event(
        readiness="NESTING_SCOPE_READY",
        current_tail=False,
        structure_time="2025-12-01 09:03:00",
    )
    warmup = observer.observe(
        event_bundle=_bundle(
            historical_waiting,
            snapshot_revision="sha256:snapshot-10",
        ),
        clock=_clock(10, 20),
        warmup=True,
    )

    assert warmup["open_setups"] == []
    assert len(warmup["historical_annotations"]) == 1
    assert (
        warmup["historical_annotations"][0]["state"]
        == "BACKFILLED_HISTORICAL_ANCHOR"
    )
    assert warmup["historical_annotations"][0]["is_backfilled"] is True

    falsely_ready_now = _as_ready(
        historical_waiting,
        confirmed_at="2026-01-01 09:20:00",
    )
    result = observer.observe(
        event_bundle=_bundle(
            falsely_ready_now,
            snapshot_revision="sha256:snapshot-11",
        ),
        clock=_clock(11, 21),
    )

    assert result["current_decision"]["emitted"] is False
    assert result["outbox"] == []
    assert result["open_setups"] == []


def test_open_setup_is_retired_when_candidate_is_no_longer_current_tail() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    current_waiting = _event(readiness="NESTING_SCOPE_READY", current_tail=True)
    warmup = observer.observe(
        event_bundle=_bundle(
            current_waiting,
            snapshot_revision="sha256:snapshot-10",
        ),
        clock=_clock(10, 20),
        warmup=True,
    )
    assert len(warmup["open_setups"]) == 1

    stale_waiting = deepcopy(current_waiting)
    stale_waiting["event_revision"] = "sha256:stale"
    stale_waiting["locator_confirmation"]["is_current_snapshot_tail"] = False
    stale = observer.observe(
        event_bundle=_bundle(
            stale_waiting,
            snapshot_revision="sha256:snapshot-11",
        ),
        clock=_clock(11, 21),
    )

    assert stale["open_setups"] == []
    assert stale["outbox"] == []
    assert any(
        row["to_state"] == "CANCELLED"
        and row["reason"] == "candidate_no_longer_at_current_snapshot_tail"
        for row in stale["signal_journal"]
    )
    assert any(
        row["state"] == "BACKFILLED_HISTORICAL_ANCHOR"
        and row["reason"] == "non_current_tail_candidate_never_publish"
        for row in stale["historical_annotations"]
    )


def test_revision_change_supersedes_unpublished_candidate_and_missing_candidate_cancels() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    event = _event(readiness="BLOCKED", current_tail=True)
    observer.observe(
        event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 4),
    )

    revised = deepcopy(event)
    revised["event_price"] = 101.0
    result = observer.observe(
        event_bundle=_bundle(revised, snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 5),
    )
    assert not any(row["to_state"] == "SUPERSEDED" for row in result["signal_journal"])
    assert result["open_setups"][0]["event_revision"] != "sha256:rev-1"
    assert result["open_setups"][0]["first_seen_time"] == "2026-01-01 09:04:00"
    revision_history = [
        row["event_revision"]
        for row in result["open_setups"][0]["revision_history"]
    ]
    assert len(revision_history) == 2
    assert len(set(revision_history)) == 2

    cancelled = observer.observe(
        event_bundle=_bundle(snapshot_revision="sha256:snapshot-3"),
        clock=_clock(3, 6),
    )
    assert cancelled["open_setups"] == []
    assert cancelled["signal_journal"][-1]["to_state"] == "CANCELLED"


def test_cancelled_formal_hypothesis_is_a_tombstone_and_cannot_reopen_ready() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    waiting = _event(readiness="NESTING_SCOPE_READY", current_tail=True)
    first = observer.observe(
        event_bundle=_bundle(waiting, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 4),
    )
    hypothesis_id = first["open_setups"][0]["hypothesis_id"]

    cancelled = observer.observe(
        event_bundle=_bundle(snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 5),
    )
    assert cancelled["open_setups"] == []
    assert cancelled["signal_journal"][-1]["to_state"] == "CANCELLED"

    ready = _as_ready(
        waiting,
        confirmed_at="2026-01-01 09:06:00",
    )
    ready["event_revision"] = "sha256:ready-after-cancel"
    reappeared = observer.observe(
        event_bundle=_bundle(
            ready,
            snapshot_revision="sha256:snapshot-3",
        ),
        clock=_clock(3, 6),
    )

    assert reappeared["current_decision"]["emitted"] is False
    assert reappeared["outbox"] == []
    assert reappeared["open_setups"] == []
    transitions = [
        row["to_state"]
        for row in reappeared["signal_journal"]
        if row["hypothesis_id"] == hypothesis_id
    ]
    assert transitions[-1] == "CANCELLED"
    assert "EMITTED" not in transitions


def test_prospective_or_research_payload_can_never_cross_formal_publish_gate() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    prospective = _event(
        event_id="forged-prospective",
        event_revision="sha256:forged-prospective",
        state="NESTING_CONFIRMED",
        readiness="NESTING_CONFIRMED",
        current_tail=True,
        confirmed_at="2026-01-01 09:04:00",
    )
    prospective.update(
        {
            "schema_version": "chan_bsp_prospective_setup_v1",
            "is_prospective": True,
            "formal_bsp": False,
            "projection_layer": "prospective_tail",
            "actionability": {"status": "RESEARCH_ONLY"},
            "trigger": {"status": "BLOCKED"},
            "delivery": {"status": "BLOCKED"},
        }
    )
    bundle = _bundle(snapshot_revision="sha256:snapshot-1")
    bundle["prospective_tail_setups"] = [prospective]

    result = observer.observe(
        event_bundle=bundle,
        clock=_clock(1, 4),
    )

    assert result["current_decision"]["emitted"] is False
    assert result["outbox"] == []
    assert result["open_setups"][0]["state"] != "READY_NOW"


def test_formal_looking_event_in_prospective_lane_still_cannot_emit() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    forged = _as_ready(
        _event(current_tail=True),
        confirmed_at="2026-01-01 09:04:00",
    )
    forged.update({"is_prospective": False, "formal_bsp": True})
    bundle = _bundle(snapshot_revision="sha256:snapshot-1")
    bundle["prospective_tail_setups"] = [forged]

    result = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
    ).observe(
        event_bundle=bundle,
        clock=_clock(1, 4),
    )
    assert result["outbox"] == []
    assert result["current_decision"]["emitted"] is False
    assert result["open_setups"][0]["state"] != "READY_NOW"


def test_formal_lane_rejects_invalid_event_or_rules_revision() -> None:
    from chan_bsp.events import bsp_event_revision
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    ready = _as_ready(
        _event(current_tail=True),
        confirmed_at="2026-01-01 09:04:00",
    )
    invalid_revision = _bundle(
        ready,
        snapshot_revision="sha256:snapshot-1",
    )
    invalid_revision["events"][0]["event_price"] = 101.0
    with pytest.raises(ValueError, match="event revision"):
        OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M").observe(
            event_bundle=invalid_revision,
            clock=_clock(1, 4),
        )

    rules_mismatch = _bundle(
        ready,
        snapshot_revision="sha256:snapshot-1",
    )
    rules_mismatch["events"][0]["revisions"]["bsp_rules_revision"] = (
        "bsp-rules-other"
    )
    rules_mismatch["events"][0]["event_revision"] = bsp_event_revision(
        rules_mismatch["events"][0]
    )
    with pytest.raises(ValueError, match="rules revision"):
        OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M").observe(
            event_bundle=rules_mismatch,
            clock=_clock(1, 4),
        )


def test_restart_restores_idempotency_and_does_not_reemit(tmp_path: Path) -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    state_path = tmp_path / "online-state.json"
    event = _event(state="TRIGGERED", current_tail=True, confirmed_at="2026-01-01 09:05:00")
    first = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M", state_path=state_path)
    emitted = first.observe(
        event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 6),
    )
    assert emitted["current_decision"]["emitted"] is True
    assert state_path.is_file()

    restarted = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M", state_path=state_path)
    result = restarted.observe(
        event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 7),
    )
    assert result["current_decision"]["emitted"] is False
    assert len(result["outbox"]) == 1
    assert json.loads(state_path.read_text(encoding="utf-8"))["schema_version"] == "chan_bsp_online_state_v1"


def test_rule_upgrade_cancels_old_setup_and_forces_warmup_without_backfill_emission(
    tmp_path: Path,
) -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    state_path = tmp_path / "online-state.json"
    waiting_v1 = _event(
        event_id="third-v1",
        event_revision="sha256:third-v1-waiting",
        readiness="NESTING_SCOPE_READY",
        current_tail=True,
    )
    observer = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
    )
    first = observer.observe(
        event_bundle=_bundle(
            waiting_v1,
            snapshot_revision="sha256:snapshot-1",
        ),
        clock=_clock(1, 4, rules_revision="bsp-rules-v1"),
    )
    old_hypothesis_id = first["open_setups"][0]["hypothesis_id"]
    assert first["open_setups"][0]["state"] == "WAIT_L0_CONFIRM"

    ready_v2 = _as_ready(
        waiting_v1,
        confirmed_at="2026-01-01 09:05:00",
    )
    ready_v2.update(
        {
            "event_id": "third-v2",
            "event_revision": "sha256:third-v2-ready",
        }
    )
    ready_v2["revisions"]["bsp_rules_revision"] = "bsp-rules-v2"

    upgraded = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
    ).observe(
        event_bundle=_bundle(
            ready_v2,
            snapshot_revision="sha256:snapshot-2",
        ),
        clock=_clock(2, 5, rules_revision="bsp-rules-v2"),
    )

    assert upgraded["current_decision"]["emitted"] is False
    assert upgraded["outbox"] == []
    assert upgraded["open_setups"] == []
    assert any(
        row["hypothesis_id"] == old_hypothesis_id
        and row["to_state"] == "CANCELLED"
        and row["reason"] == "rules_revision_changed"
        for row in upgraded["signal_journal"]
    )
    assert len(upgraded["historical_annotations"]) == 1
    assert (
        upgraded["historical_annotations"][0]["state"]
        == "BACKFILLED_HISTORICAL_ANCHOR"
    )
    assert (
        upgraded["historical_annotations"][0]["reason"]
        == "initial_or_upgrade_warmup_never_publish"
    )


def test_loading_v10_state_forces_v11_warmup_even_when_pending_flag_is_false(
    tmp_path: Path,
) -> None:
    from chan_bsp.events import BSP_RULES_REVISION
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    old_revision = "chan-l1-bsp-history-all-families-current-nesting-l0-movement-v10"
    state_path = tmp_path / "v10-state.json"
    state_path.write_text(
        json.dumps(
            {
                "schema_version": "chan_bsp_online_state_v1",
                "scope": {"symbol": "XAUUSD", "base_level": "1M"},
                "last_clock": {"rules_revision": old_revision},
                "setups": {},
                "signal_journal": [],
                "outbox": [],
                "emitted_signal_ids": [],
                "historical_annotations": [],
                "realtime_first_class_anchor_ledger": [],
                "realtime_l0_trend_turn_anchor_ledger": [],
                "pending_rules_upgrade": False,
            }
        ),
        encoding="utf-8",
    )
    observer = OnlineBspOrchestrator(
        symbol="XAUUSD", base_level="1M", state_path=state_path
    )
    assert observer._state["pending_rules_upgrade"] is True
    assert BSP_RULES_REVISION.endswith("-v11")


def test_warmup_records_l0_turn_candidate_for_next_prefix_only() -> None:
    from test_bsp_original_style_first_second import _causal_anchor
    from test_second_class_bsp_events import _production_l1_fixture

    from chan_bsp.events import BSP_RULES_REVISION
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    levels, _ = _production_l1_fixture("buy")
    candidate = _causal_anchor(levels, as_of_root=2)["event"]
    bundle = {
        "schema_version": "chan_bsp_events_v1",
        "status": "ok",
        "official_engine": "sidepath_same_level",
        "input_validation": {"passed": True},
        "symbol": "XAUUSD",
        "base_level": "1M",
        "snapshot_revision": "sha256:snap",
        "as_of_root_l0_idx": 2,
        "events": [],
        "realtime_l0_trend_turn_anchor_candidates": [candidate],
    }
    clock = _clock(1, 4, rules_revision=BSP_RULES_REVISION)
    clock["snapshot_revision"] = "sha256:snap"
    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")

    warmup = observer.observe(event_bundle=bundle, clock=clock, warmup=True)

    assert warmup["outbox"] == []
    assert [
        row["event_id"]
        for row in warmup["realtime_l0_trend_turn_anchor_ledger"]
    ] == [candidate["event_id"]]

    next_bundle = dict(bundle)
    next_bundle.update(
        {
            "snapshot_revision": "sha256:snap-next",
            "as_of_root_l0_idx": 3,
            "realtime_l0_trend_turn_anchor_candidates": [],
        }
    )
    next_clock = _clock(2, 5, rules_revision=BSP_RULES_REVISION)
    next_clock["snapshot_revision"] = "sha256:snap-next"
    later = observer.observe(event_bundle=next_bundle, clock=next_clock)
    assert [
        row["event_id"]
        for row in later["realtime_l0_trend_turn_anchor_ledger"]
    ] == [candidate["event_id"]]


def test_rule_upgrade_can_seed_only_current_unfinished_new_rule_setup_then_emit_later(
    tmp_path: Path,
) -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    state_path = tmp_path / "online-state.json"
    waiting = _event(
        event_id="third-waiting",
        event_revision="sha256:waiting-v1",
        readiness="NESTING_SCOPE_READY",
        current_tail=True,
    )
    observer = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
    )
    observer.observe(
        event_bundle=_bundle(waiting, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 4, rules_revision="bsp-rules-v1"),
    )

    waiting_v2 = deepcopy(waiting)
    waiting_v2["event_revision"] = "sha256:waiting-v2"
    waiting_v2["revisions"]["bsp_rules_revision"] = "bsp-rules-v2"
    upgraded = observer.observe(
        event_bundle=_bundle(
            waiting_v2,
            snapshot_revision="sha256:snapshot-2",
        ),
        clock=_clock(2, 5, rules_revision="bsp-rules-v2"),
    )
    assert upgraded["current_decision"]["emitted"] is False
    assert upgraded["historical_annotations"] == []
    assert len(upgraded["open_setups"]) == 1
    assert upgraded["open_setups"][0]["state"] == "WAIT_L0_CONFIRM"
    assert (
        upgraded["open_setups"][0]["first_seen_time"]
        == "2026-01-01 09:05:00"
    )

    ready_v2 = _as_ready(
        waiting_v2,
        confirmed_at="2026-01-01 09:06:00",
    )
    ready_v2["event_revision"] = "sha256:ready-v2"
    emitted = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
    ).observe(
        event_bundle=_bundle(
            ready_v2,
            snapshot_revision="sha256:snapshot-3",
        ),
        clock=_clock(3, 6, rules_revision="bsp-rules-v2"),
    )

    assert emitted["current_decision"]["emitted"] is True
    assert len(emitted["outbox"]) == 1
    assert emitted["outbox"][0]["rules_revision"] == "bsp-rules-v2"
    assert emitted["outbox"][0]["first_seen_time"] == "2026-01-01 09:05:00"


def test_only_realtime_emitted_first_class_event_enters_anchor_ledger() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    backfilled = _event(
        event_id="first-old",
        bsp_code="1B",
        family="first",
        state="TRIGGERED",
        current_tail=False,
        confirmed_at="2026-01-01 09:03:00",
    )
    observer.observe(
        event_bundle=_bundle(backfilled, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 10),
        warmup=True,
    )
    assert observer.snapshot()["realtime_first_class_anchor_ledger"] == []

    realtime = _event(
        event_id="first-now",
        event_revision="sha256:first-now",
        bsp_code="1B",
        family="first",
        state="TRIGGERED",
        current_tail=True,
        confirmed_at="2026-01-01 09:11:00",
    )
    result = observer.observe(
        event_bundle=_bundle(realtime, snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 12),
    )
    assert [row["event_id"] for row in result["realtime_first_class_anchor_ledger"]] == ["first-now"]
    assert result["realtime_first_class_anchor_ledger"][0]["is_backfilled"] is False


def test_observation_clock_rejects_non_monotonic_or_future_evidence() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    event = _event()
    event["source_bar_seq"] = 2
    try:
        observer.observe(
            event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-1"),
            clock=_clock(1, 4),
        )
    except ValueError as exc:
        assert "future" in str(exc)
    else:
        raise AssertionError("future evidence must fail closed")

    event["source_bar_seq"] = 1
    observer.observe(
        event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 5),
    )
    try:
        observer.observe(
            event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-2"),
            clock=_clock(2, 6),
        )
    except ValueError as exc:
        assert "monotonic" in str(exc)
    else:
        raise AssertionError("duplicate/non-monotonic bar sequence must fail closed")


def test_online_publish_gate_rejects_future_nested_confirmation_time() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    event = _as_ready(
        _event(current_tail=True),
        confirmed_at="2026-01-01 10:00:00",
    )
    with pytest.raises(ValueError, match="future locator_confirmation.confirmed_at"):
        OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M").observe(
            event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-1"),
            clock=_clock(1, 4),
        )


@pytest.mark.parametrize(
    ("field_path", "future_value"),
    [
        (("evidence_complete_at_root_l0_idx",), 4),
        (("locator_confirmation", "evidence_complete_at_root_l0_idx"), 4),
        (("critical_leg", "root_l0_segment_indices"), [1, 2, 4]),
        (("leave_leg", "root_l0_segment_indices"), [1, 4]),
        (("return_leg", "root_l0_segment_indices"), [4]),
        (("departure_leg", "root_l0_segment_indices"), [2, 4]),
        (("center", "core_root_l0_segment_indices"), [1, 2, 4]),
        (("locator_confirmation", "critical_parent_root_l0_indices"), [1, 4]),
    ],
)
def test_online_publish_gate_rejects_nested_future_root_evidence(
    field_path: tuple[str, ...],
    future_value: object,
) -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    event = _as_ready(
        _event(current_tail=True),
        confirmed_at="2026-01-01 09:04:00",
    )
    target = event
    for key in field_path[:-1]:
        target = target.setdefault(key, {})
    target[field_path[-1]] = future_value

    with pytest.raises(ValueError, match="future root-L0 evidence"):
        OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M").observe(
            event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-1"),
            clock=_clock(1, 4),
        )


def test_online_publish_gate_rejects_fake_current_tail_root_summary() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    event = _as_ready(
        _event(current_tail=True),
        confirmed_at="2026-01-01 09:04:00",
    )
    event["locator_confirmation"]["evidence_complete_at_root_l0_idx"] = 2
    with pytest.raises(ValueError, match="current-tail locator evidence root"):
        OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M").observe(
            event_bundle=_bundle(event, snapshot_revision="sha256:snapshot-1"),
            clock=_clock(1, 4),
        )


def test_historical_nested_evidence_before_cutoff_is_legal_warmup_backfill() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    historical = _as_ready(
        _event(
            current_tail=False,
            structure_time="2026-01-01 09:01:00",
        ),
        confirmed_at="2026-01-01 09:02:00",
        current_tail=False,
    )
    historical["evidence_complete_at_root_l0_idx"] = 2
    historical["locator_confirmation"]["evidence_complete_at_root_l0_idx"] = 2
    result = OnlineBspOrchestrator(
        symbol="XAUUSD",
        base_level="1M",
    ).observe(
        event_bundle=_bundle(historical, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 4),
        warmup=True,
    )
    assert result["outbox"] == []
    assert result["historical_annotations"][0]["state"] == (
        "BACKFILLED_HISTORICAL_ANCHOR"
    )


def test_backfilled_hypothesis_keeps_one_annotation_across_event_revisions() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    historical = _event(
        event_id="third-history",
        state="STRUCTURAL_CANDIDATE",
        current_tail=False,
    )

    first = observer.observe(
        event_bundle=_bundle(
            historical,
            snapshot_revision="sha256:snapshot-1",
        ),
        clock=_clock(1, 4),
    )
    second = observer.observe(
        event_bundle=_bundle(
            historical,
            snapshot_revision="sha256:snapshot-2",
        ),
        clock=_clock(2, 5),
    )

    assert len(first["historical_annotations"]) == 1
    assert len(second["historical_annotations"]) == 1
    annotation = second["historical_annotations"][0]
    assert annotation["first_seen_time"] == "2026-01-01 09:04:00"
    assert len(annotation["revision_history"]) == 2
    assert annotation["event_revision"] == annotation["revision_history"][-1][
        "event_revision"
    ]


def test_third_hypothesis_uses_full_stable_center_content_identity() -> None:
    from chan_bsp.online.identity import stable_hypothesis_id

    event = _event()
    event["center"] = {
        "source_fingerprint": "sha256:legacy-atoms",
        "content_fingerprint": "center_full_a",
        "zd": 95.0,
        "zg": 99.0,
    }
    first = stable_hypothesis_id(event, rules_revision="rules")
    event["center"]["content_fingerprint"] = "center_full_b"
    second = stable_hypothesis_id(event, rules_revision="rules")

    assert first != second


def test_identical_prefixes_have_identical_decisions_before_future_branches_diverge() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    left = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    right = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    candidate = _event(readiness="NESTING_SCOPE_READY", current_tail=True)

    left_prefix = left.observe(
        event_bundle=_bundle(candidate, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 4),
    )
    right_prefix = right.observe(
        event_bundle=_bundle(candidate, snapshot_revision="sha256:snapshot-1"),
        clock=_clock(1, 4),
    )
    assert left_prefix["current_decision"] == right_prefix["current_decision"]
    assert left_prefix["outbox"] == right_prefix["outbox"] == []
    assert left_prefix["signal_journal"] == right_prefix["signal_journal"]

    ready = _as_ready(
        candidate,
        confirmed_at="2026-01-01 09:05:00",
    )
    left_future = left.observe(
        event_bundle=_bundle(ready, snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 5),
    )
    right_future = right.observe(
        event_bundle=_bundle(candidate, snapshot_revision="sha256:snapshot-2"),
        clock=_clock(2, 5),
    )
    assert left_future["current_decision"]["emitted"] is True
    assert right_future["current_decision"]["emitted"] is False


def test_bundle_and_clock_must_bind_the_same_verified_snapshot() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    event = _event()

    with pytest.raises(ValueError, match="snapshot revision"):
        observer.observe(
            event_bundle=_bundle(event, snapshot_revision="sha256:bundle"),
            clock={**_clock(1, 4), "snapshot_revision": "sha256:clock"},
        )

    bad_cutoff = _bundle(event, snapshot_revision="sha256:snapshot-1", cutoff=4)
    bad_cutoff["events"][0]["as_of"]["root_l0_idx"] = 3
    from chan_bsp.events import bsp_event_revision

    bad_cutoff["events"][0]["event_revision"] = bsp_event_revision(
        bad_cutoff["events"][0]
    )
    with pytest.raises(ValueError, match="cutoff"):
        observer.observe(event_bundle=bad_cutoff, clock=_clock(1, 4))


def test_bundle_must_be_contract_validated_official_sidepath_output() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    event = _event()
    payload = _bundle(event)
    payload["input_validation"] = {"passed": False}
    with pytest.raises(ValueError, match="contract"):
        observer.observe(event_bundle=payload, clock=_clock(1, 4))


def test_prospective_watch_keeps_first_seen_when_same_formal_event_arrives() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    observer = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    prospective = _event(
        event_id="tail-third",
        event_revision="sha256:tail",
        readiness="BLOCKED",
        current_tail=True,
    )
    prospective.update(
        {
            "schema_version": "chan_bsp_prospective_setup_v1",
            "is_prospective": True,
            "projection_layer": "prospective_tail",
        }
    )
    prospective["center"]["content_fingerprint"] = "center-stable"
    prospective["as_of"].update(
        {
            "root_l0_idx": 3,
            "verified": True,
            "snapshot_revision": "sha256:snapshot-1",
        }
    )
    first_bundle = _bundle(snapshot_revision="sha256:snapshot-1")
    first_bundle["prospective_tail_setups"] = [prospective]
    first = observer.observe(
        event_bundle=first_bundle,
        clock=_clock(1, 4),
        warmup=True,
    )
    assert first["open_setups"][0]["state"] == "WATCH_L1"
    assert first["open_setups"][0]["first_seen_time"] == "2026-01-01 09:04:00"

    formal = _event(
        event_id="formal-third",
        event_revision="sha256:formal",
        state="TRIGGERED",
        current_tail=True,
        confirmed_at="2026-01-01 09:05:00",
    )
    formal["center"]["content_fingerprint"] = "center-stable"
    second = observer.observe(
        event_bundle=_bundle(
            formal,
            snapshot_revision="sha256:snapshot-2",
        ),
        clock=_clock(2, 5),
    )
    assert second["current_decision"]["emitted"] is True
    assert second["outbox"][0]["first_seen_time"] == "2026-01-01 09:04:00"
    assert not any(
        row["to_state"] in {"CANCELLED", "SUPERSEDED"}
        for row in second["signal_journal"]
    )
