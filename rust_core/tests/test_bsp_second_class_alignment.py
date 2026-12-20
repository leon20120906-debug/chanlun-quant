"""The same price and L0 evidence reach the prospective and formal 2B/2S lanes."""
from __future__ import annotations

from copy import deepcopy

import pytest

from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
from chan_bsp.online.second_class_observer import observe_prospective_second_class_setups
from chan_bsp.promoter import promote_with_locator_confirmation
from chan_bsp.second_class import detect_second_class_events
from chan_bsp.triggering import trigger_confirmed_bsp_event

from test_bsp_prospective_tail import _active_tail_metrics, _l0


def _case(side: str, return_price: float) -> tuple[dict, dict]:
    prices = [106.0, 96.0, 98.0, 95.0, 102.0, 100.0, 105.0, 95.5, 97.5, return_price]
    if side == "sell":
        prices = [200.0 - price for price in prices]
    l0 = [
        _l0(idx, p1, p2, "up" if p2 > p1 else "down")
        for idx, (p1, p2) in enumerate(zip(prices, prices[1:]), 1)
    ]
    l1 = []
    for idx, start in enumerate((0, 3, 6), 1):
        first, middle, last = l0[start : start + 3]
        atoms = (first, middle, last)
        l1.append({
            **first,
            "idx": idx,
            "p2": last["p2"],
            "t2": last["t2"],
            "low": min(row["low"] for row in atoms),
            "high": max(row["high"] for row in atoms),
            "source_level": "L0",
            "source_level_local_indices": [row["idx"] for row in atoms],
            "source_root_l0_segment_indices": [row["idx"] for row in atoms],
        })
    scope = {"symbol": "XAUUSD", "base_level": "1M"}
    revisions = {"bsp_rules_revision": BSP_RULES_REVISION}
    anchor = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": f"realtime-first-{side}",
        "bsp_family": "first",
        "bsp_code": "1B" if side == "buy" else "1S",
        "scope": scope,
        "target_level": "L1",
        "side": side,
        "analysis_state": "NESTING_CONFIRMED",
        "state": "NESTING_CONFIRMED",
        "critical_leg": {"source_fingerprint": source_fingerprint(l0[:3])},
        "structural_candidate": {"first_extreme": prices[3]},
        "as_of": {"root_l0_idx": 3, "snapshot_mode": "prefix_recomputed", "verified": True},
        "as_of_root_l0_idx": 3,
        "is_backfilled": False,
        "locator_confirmation": {"status": "CONFIRMED", "is_current_snapshot_tail": True},
        "readiness": {"status": "NESTING_CONFIRMED"},
        "revisions": revisions,
    }
    anchor["event_revision"] = bsp_event_revision(anchor)
    envelope = {
        "schema_version": "realtime_first_class_anchor_v1",
        "event_id": anchor["event_id"],
        "event_revision": anchor["event_revision"],
        "scope": scope,
        "signal_id": "anchor-signal",
        "signal_time": l0[2]["t2"],
        "decision_cutoff_time": l0[2]["t2"],
        "is_backfilled": False,
        "status": "ACTIVE",
        "state": "ACTIVE",
        "revisions": revisions,
        "event": anchor,
    }
    bundle = {"levels": {"L0": {"segments": l0}, "L1": {"segments": l1}}}
    return bundle, envelope


def _observe(
    bundle: dict, envelope: dict, metrics: dict, *, snapshot_revision: str = "current-prefix"
) -> list[dict]:
    prospective = deepcopy(bundle)
    unfinished = prospective["levels"]["L1"]["segments"].pop()
    prospective["levels"]["L0"]["segments"][-1]["is_sure"] = False
    prospective["analysis_report"] = {"levels": [{
        "level": "L0",
        "payload": {"final_boundary_pending_units": [{
            "unit_type": "boundary_pending",
            "boundary_pending_side": "suffix",
            "segment_indices": unfinished["source_level_local_indices"],
            "direction": unfinished["direction"],
        }]},
    }]}
    return observe_prospective_second_class_setups(
        bundle=prospective,
        first_class_events=[envelope],
        symbol="XAUUSD",
        base_level="1M",
        as_of_root_l0_idx=9,
        snapshot_revision=snapshot_revision,
        l0_macd_metrics_by_idx=metrics,
    )


def _detect(bundle: dict, envelope: dict, metrics: dict) -> list[dict]:
    return detect_second_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        levels=bundle["levels"],
        first_class_events=[envelope["event"]],
        as_of_root_l0_idx=9,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="manifest",
        algorithm_revision="algorithm",
        level_revision="level",
        macd_metrics_by_level={"L0": metrics},
    )


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize(("price", "evidence", "watch_status", "formal_candidate"), [
    (95.4, "missing", "PROSPECTIVE_TAIL_WATCH", True),
    (94.2, "valid", "PROVISIONAL_L0_READY", True),
    (94.2, "missing", "WAIT_L0_POSITIONING", False),
    (94.2, "not_divergent", "WAIT_L0_POSITIONING", False),
    (94.2, "foreign_time", "WAIT_L0_POSITIONING", False),
    (91.0, "valid", None, False),
])
def test_forming_and_completed_second_class_agree_on_excursion_and_evidence(
    side: str, price: float, evidence: str, watch_status: str | None, formal_candidate: bool
) -> None:
    bundle, envelope = _case(side, price)
    metrics = _active_tail_metrics(bundle, previous_idx=7, terminal_idx=9, side=side)
    if evidence == "missing":
        metrics = {}
    elif evidence == "not_divergent":
        metrics[9]["negative_area" if side == "buy" else "positive_area"] = 11.0
    elif evidence == "foreign_time":
        metrics[9]["segment_t1"] = bundle["levels"]["L0"]["segments"][7]["t1"]

    prospective = _observe(bundle, envelope, metrics)
    completed = _detect(bundle, envelope, metrics)
    assert len(prospective) == int(watch_status is not None)
    assert len(completed) == int(formal_candidate)
    code = "2B" if side == "buy" else "2S"
    if prospective:
        watch = prospective[0]
        assert watch["bsp_code"] == code
        assert watch["readiness"]["status"] == watch_status
        assert watch["formal_bsp"] is False
        assert watch["trigger"]["status"] == watch["delivery"]["status"] == "BLOCKED"
        if watch_status == "PROVISIONAL_L0_READY":
            assert watch["locator_confirmation"]["terminal_leg_state"] == "ACTIVE_CURRENT_PREFIX"
        else:
            assert watch["locator_confirmation"]["status"] != "CONFIRMED"
    if completed:
        candidate = completed[0]
        assert candidate["bsp_code"] == code
        assert candidate["analysis_state"] == "STRUCTURAL_CANDIDATE"
        assert candidate["trigger"]["status"] == "PENDING"
        assert candidate["quality"].get("sub_anchor_l0_divergence_verified", False) is (price < 95.0)


def test_confirmed_second_class_rechecks_same_internal_evidence_before_trigger() -> None:
    bundle, envelope = _case("buy", 94.2)
    metrics = _active_tail_metrics(bundle, previous_idx=7, terminal_idx=9, side="buy")
    candidate = _detect(bundle, envelope, metrics)[0]
    promoted = promote_with_locator_confirmation(
        event=candidate,
        levels=bundle["levels"],
        macd_metrics_by_level={"L0": metrics},
        as_of_root_l0_idx=9,
        input_snapshot_mode="prefix_recomputed",
        locator_revision=metrics[9]["macd_revision"],
    )
    assert promoted["analysis_state"] == "NESTING_CONFIRMED"

    def trigger(current_metrics: dict) -> dict:
        return trigger_confirmed_bsp_event(
            event=promoted,
            levels=bundle["levels"],
            macd_metrics_by_level={"L0": current_metrics},
            as_of_root_l0_idx=9,
            decision_revision="decision",
        )

    assert trigger(metrics)["trigger"]["status"] == "TRIGGERED"
    metrics[9]["source_root_l0_segment_indices"] = [8]
    stale = trigger(metrics)
    assert stale["analysis_state"] == "INVALIDATED"
    assert stale["trigger"]["status"] == "BLOCKED"


@pytest.mark.parametrize("failure", ["source", "extreme", "invalidated"])
def test_second_class_rejects_lost_first_anchor_in_both_lanes(failure: str) -> None:
    bundle, envelope = _case("buy", 94.2)
    metrics = _active_tail_metrics(bundle, previous_idx=7, terminal_idx=9, side="buy")
    anchor = envelope["event"]
    if failure == "source":
        bundle["levels"]["L0"]["segments"][0]["t1"] = "2026-01-01 08:59:00"
    elif failure == "extreme":
        anchor["structural_candidate"]["first_extreme"] = 96.0
    else:
        anchor["analysis_state"] = anchor["state"] = "INVALIDATED"
        envelope["status"] = envelope["state"] = "REVOKED"
    envelope["event_revision"] = anchor["event_revision"] = bsp_event_revision(anchor)

    assert _observe(bundle, envelope, metrics) == []
    assert _detect(bundle, envelope, metrics) == []


def test_online_second_class_withdraws_failed_location_and_cancels_excess_return() -> None:
    from chan_bsp.online.orchestrator import OnlineBspOrchestrator

    online = OnlineBspOrchestrator(symbol="XAUUSD", base_level="1M")
    bundle, envelope = _case("buy", 94.2)
    metrics = _active_tail_metrics(bundle, previous_idx=7, terminal_idx=9, side="buy")

    def prefix(seq: int, minute: int, setups: list[dict], *, cutoff: int = 9) -> dict:
        revision = f"prefix-{seq}"
        return online.observe(
            event_bundle={
                "schema_version": "chan_bsp_events_v1",
                "status": "ok",
                "official_engine": "sidepath_same_level",
                "input_validation": {"passed": True},
                "symbol": "XAUUSD",
                "base_level": "1M",
                "snapshot_revision": revision,
                "as_of_root_l0_idx": cutoff,
                "events": [],
                "prospective_tail_setups": setups,
            },
            clock={
                "as_of_bar_seq": seq,
                "as_of_bar_close_time": f"2026-01-01 09:{minute:02d}:00",
                "generation_seq": seq,
                "snapshot_revision": revision,
                "rules_revision": BSP_RULES_REVISION,
            },
        )

    prefix(1, 6, [], cutoff=6)
    located = prefix(2, 9, _observe(bundle, envelope, metrics, snapshot_revision="prefix-2"))
    setup = located["open_setups"][0]
    assert setup["last_event"]["locator_confirmation"]["status"] == "CONFIRMED"
    assert not located["outbox"]

    waiting = prefix(3, 10, _observe(bundle, envelope, {}, snapshot_revision="prefix-3"))
    pending = waiting["open_setups"][0]
    assert pending["hypothesis_id"] == setup["hypothesis_id"]
    assert pending["last_event"]["readiness"]["status"] == "WAIT_L0_POSITIONING"
    assert pending["last_event"]["locator_confirmation"]["status"] != "CONFIRMED"
    assert not waiting["outbox"]

    too_deep, _ = _case("buy", 91.0)
    cancelled = prefix(4, 11, _observe(too_deep, envelope, {}, snapshot_revision="prefix-4"))
    assert not cancelled["open_setups"] and not cancelled["outbox"]
    assert cancelled["signal_journal"][-1]["to_state"] == "CANCELLED"
    assert cancelled["signal_journal"][-1]["reason"] == "candidate_absent_from_next_prefix"
