"""Production BSP bundle into the durable, prefix-only opportunity outbox."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from chan_bsp.bundle import _canonical_revision, build_ea_signal_from_official_events, build_official_bsp_event_bundle
from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
from chan_bsp.online.orchestrator import OnlineBspOrchestrator


def _market(
    *, side="buy", symbol="TEST", base="1M", renumber=0, shift=0.0, extend=False,
    center_pending=False, center_missing=False, center_price_offset=0.0, return_wick=0.0, list_centers=False,
):
    prices = [110, 104, 107, 98, 102, 100, 104, 100, 103, 95, 106, 103, 112, 107, 109, 105.5]
    prices[0] += center_price_offset
    prices.extend([108, 106][:int(extend)])
    if side == "sell":
        prices = [230 - price for price in prices]
    prices = [price + shift for price in prices]
    times = [datetime(2026, 11, 20, 9) + timedelta(minutes=idx) for idx in range(len(prices))]
    labels = [time.strftime("%Y-%m-%d %H:%M:%S") for time in times]

    def segment(idx, start, end):
        part = prices[start:end + 1]
        direction = "up" if part[0] < part[-1] else "down"
        return {
            "idx": idx + renumber, "direction": direction, "dir": direction.upper(),
            "low": min(part), "high": max(part), "p1": part[0], "p2": part[-1],
            "t1": labels[start], "t2": labels[end], "is_sure": True,
            "source_root_l0_segment_indices": list(range(start + 1 + renumber, end + 1 + renumber)),
        }

    l0 = [segment(idx, idx - 1, idx) for idx in range(1, len(prices))]
    for row in l0:
        row.update(source_level="L0_input", source_level_local_indices=[row["idx"]])
    l0[13]["high"] += return_wick
    l1 = [segment(idx, 3 * (idx - 1), 3 * idx) for idx in range(1, 6)]
    for row in l1:
        row.update(source_level="L0", source_level_local_indices=row["source_root_l0_segment_indices"])
    parent = segment(1, 0, 15)
    parent.update(source_level="L1", source_level_local_indices=[row["idx"] for row in l1])
    members = [row["idx"] for row in l1[:3]]
    zd, zg = (98, 104) if side == "buy" else (126, 132)
    center = {
        "center_id": 1 + renumber, "zd": zd + shift, "zg": zg + shift, "dd": min(row["low"] for row in l1[:3]),
        "gg": max(row["high"] for row in l1[:3]), "start_seg_idx": members[0], "end_seg_idx": members[-1],
        "core_start_seg_idx": members[0], "core_end_seg_idx": members[-1],
        "core_segment_indices": members, "segment_indices": members, "is_sure": True,
        "leave_seg_idx": l1[3]["idx"], "parent_level": "L2", "parent_segment_idx": parent["idx"],
        "parent_direction": parent["direction"], "parent_is_sure": True, "parent_pending": center_pending,
        "source_level": "L1", "lifecycle_state": "CLOSED_BY_THIRD_BSP",
    }
    bundle = {"levels": {"L0": {"segments": l0}, "L1": {"segments": l1}, "L2": {"segments": [parent]}},
              "centers_by_level": {"L1": [center] if list_centers else {"centers": [center]}}}
    if center_missing:
        bundle["centers_by_level"] = {}
    scope = {"symbol": symbol, "base_level": base}
    revisions = {"bsp_rules_revision": BSP_RULES_REVISION}
    anchor_leg = l1[2]
    anchor = {
        "schema_version": "chan_bsp_event_v1", **scope, "scope": scope, "target_level": "L1",
        "event_id": "realtime-anchor-" + source_fingerprint(l0[6:9]), "bsp_family": "first",
        "bsp_code": "1B" if side == "buy" else "1S", "side": side,
        "analysis_state": "NESTING_CONFIRMED", "state": "NESTING_CONFIRMED",
        "is_backfilled": False, "as_of_root_l0_idx": 9 + renumber,
        "as_of": {"verified": True, "root_l0_idx": 9 + renumber, "snapshot_mode": "prefix_recomputed"},
        "structural_candidate": {"first_extreme": anchor_leg["p2"]},
        "critical_leg": {"source_fingerprint": source_fingerprint(l0[6:9]),
                         "root_l0_segment_indices": anchor_leg["source_root_l0_segment_indices"]},
        "readiness": {"status": "NESTING_CONFIRMED"},
        "locator_confirmation": {"status": "CONFIRMED", "is_current_snapshot_tail": True},
        "revisions": revisions,
    }
    anchor["event_revision"] = bsp_event_revision(anchor)
    ledger = {
        "schema_version": "realtime_first_class_anchor_v1", "scope": scope,
        "event_id": anchor["event_id"], "event_revision": anchor["event_revision"], "event": anchor,
        "signal_id": "anchor-outbox", "status": "ACTIVE", "state": "ACTIVE", "is_backfilled": False,
        "signal_time": labels[9], "decision_cutoff_time": labels[9], "revisions": revisions,
    }
    klines = [
        {"time": time, "open": price, "high": price, "low": price, "close": price, "is_closed": True}
        for time, price in zip(labels, prices)
    ]
    sign = 1 if side == "buy" else -1
    sample = {13: (-10, -6, -5), 15: (-3, -2, -1)}
    macd = [
        {"time": label, "time_key": time, "close": price,
         "macd": sign * sample.get(idx, (0, -0.1, -0.2))[0],
         "dif": sign * sample.get(idx, (0, -0.1, -0.2))[1],
         "dea": sign * sample.get(idx, (0, -0.1, -0.2))[2]}
        for idx, (label, time, price) in enumerate(zip(labels, times, prices))
    ]
    return bundle, ledger, klines, macd


def _production_payload(*, prior=None, include_second=True, **options):
    bundle, ledger, klines, macd = _market(**options)
    prior_args = {"prior_trade_opportunities": prior} if prior is not None else {}
    return build_official_bsp_event_bundle(
        bundle=bundle, symbol=ledger["scope"]["symbol"], base_level=ledger["scope"]["base_level"],
        klines=klines, macd_rows=macd, first_class_anchor_ledger=[ledger] if include_second else [],
        contract_validation={"passed": True, "bundle_revision": _canonical_revision(bundle)}, **prior_args,
    )


def _observe(observer, payload, generation, *, warmup=False, revision=BSP_RULES_REVISION, component=False):
    if component:
        payload = {key: value for key, value in payload.items() if key != "market_structure_snapshot"}
    return observer.observe(event_bundle=payload, warmup=warmup, clock={
        "as_of_bar_seq": generation, "generation_seq": generation,
        "as_of_bar_close_time": f"2026-11-20 09:{15 + generation:02d}:00",
        "snapshot_revision": payload["snapshot_revision"], "rules_revision": revision,
    })


@pytest.mark.parametrize(("side", "codes", "list_centers"), [
    ("buy", ["2B", "3B"], False), ("sell", ["2S", "3S"], True),
])
def test_real_bundle_retains_both_reasons_and_online_emits_only_once(side, codes, list_centers):
    payload = _production_payload(side=side, list_centers=list_centers)
    assert sorted(event["bsp_code"] for event in payload["triggered_events"]) == codes
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M")
    emitted = _observe(observer, payload, 1)
    signal, = emitted["outbox"]
    assert signal["bsp_codes"] == codes
    assert signal["merged_bsp_code"] == "+".join(codes)
    assert signal["signal_id"] == signal["opportunity_id"]
    assert signal["signal_time"] == "2026-11-20 09:16:00"
    assert signal["evidence_complete_time"] == "2026-11-20 09:15:00"
    sources = signal["source_events"]
    assert sorted(row["bsp_code"] for row in sources) == codes
    assert len({row["event_id"] for row in sources}) == 2
    assert all(row["event"]["structure_evidence"] for row in sources)
    assert all(row["event"]["locator_confirmation"]["status"] == "CONFIRMED" for row in sources)
    assert payload["triggered_opportunity_count"] == 1
    candidate, = payload["trade_opportunities"]
    assert candidate["opportunity_id"] == signal["opportunity_id"]
    assert candidate["bsp_codes"] == codes
    assert build_ea_signal_from_official_events(payload)["status"] == "no_signal"

    reversed_payload = {**payload, "events": list(reversed(payload["events"]))}
    result = _observe(OnlineBspOrchestrator(symbol="TEST", base_level="1M"), reversed_payload, 1)
    assert result == emitted


@pytest.mark.parametrize("first_code", ["2B", "3B"])
def test_late_label_uses_the_same_opportunity_after_restart_and_renumbering(tmp_path, first_code):
    from chan_bsp.online.orchestrator import current_observation_signals

    path = tmp_path / "trade-state.json"
    options = {"center_pending": first_code == "2B", "include_second": first_code == "2B"}
    initial = _production_payload(**options)
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    emitted = _observe(observer, initial, 1)
    signal, = emitted["outbox"]
    assert signal["bsp_codes"] == [first_code]
    simultaneous = _production_payload()
    assert signal["opportunity_id"] == simultaneous["trade_opportunities"][0]["opportunity_id"]
    next_payload = _production_payload(prior=emitted["outbox"], extend=True, renumber=40)
    late, = next_payload["opportunity_evidence_updates"]
    assert late["bsp_code"] == ("3B" if first_code == "2B" else "2B")
    assert late["locator_confirmation"]["is_current_snapshot_tail"] is False

    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    updated = _observe(observer, next_payload, 2)
    merged, = updated["outbox"]
    assert merged["signal_id"] == signal["signal_id"]
    assert merged["signal_time"] == signal["signal_time"]
    assert merged["bsp_codes"] == ["2B", "3B"]
    assert merged["evidence_updated_at"] == "2026-11-20 09:17:00"
    assert updated["current_signals"] == []
    assert len(updated["emitted_signal_ids"]) == 1
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    duplicate = _production_payload(prior=updated["outbox"], extend=2, renumber=40)
    repeated = _observe(observer, duplicate, 3)
    assert repeated["outbox"] == updated["outbox"]
    assert current_observation_signals(repeated) == []


@pytest.mark.parametrize("historical", [False, True])
def test_newly_known_center_enriches_the_previously_unpaired_second(tmp_path, historical):
    path = tmp_path / "initially-unpaired.json"
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    first = _observe(observer, _production_payload(center_missing=True), 1)
    initial, = first["outbox"]
    assert initial["bsp_codes"] == ["2B"]
    assert "trade_opportunity_id" not in initial
    current = _production_payload(prior=first["outbox"], extend=historical, renumber=40)
    assert {event["bsp_code"] for event in current["opportunity_evidence_updates"]} == {"2B", "3B"}
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    next_state = _observe(observer, current, 2, component=not historical)
    updated, = next_state["outbox"]
    assert updated["opportunity_id"] == initial["opportunity_id"]
    assert updated["signal_id"] == initial["signal_id"]
    assert updated["signal_time"] == initial["signal_time"]
    assert updated["bsp_codes"] == ["2B", "3B"]
    assert updated["trade_opportunity_id"]
    assert next_state["current_signals"] == []


def test_existing_second_event_does_not_suppress_a_third_with_different_center():
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M")
    initial = _observe(observer, _production_payload(center_pending=True), 1)
    previous, = initial["outbox"]
    alternate_center = _production_payload(center_price_offset=0.5, prior=initial["outbox"])
    assert alternate_center["opportunity_evidence_updates"] == []
    current = _observe(observer, alternate_center, 2, component=True)
    assert sorted(signal["bsp_codes"] for signal in current["outbox"]) == [["2B"], ["3B"]]
    new, = current["current_signals"]
    assert new["trade_opportunity_id"] != previous["trade_opportunity_id"]


def test_late_evidence_preserves_the_first_watch_timestamp():
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M")
    payload = _production_payload()
    second = next(event for event in payload["events"] if event["bsp_code"] == "2B")
    second.update(analysis_state="STRUCTURAL_CANDIDATE", state="STRUCTURAL_CANDIDATE")
    second["locator_confirmation"]["status"] = "PENDING"
    second["event_revision"] = bsp_event_revision(second)
    previous = _observe(observer, payload, 1)
    assert previous["outbox"][0]["bsp_codes"] == ["3B"]
    assert previous["open_setups"][0]["first_seen_time"] == "2026-11-20 09:16:00"
    current = _observe(observer, _production_payload(prior=previous["outbox"], extend=True), 2)
    signal, = current["outbox"]
    second_source = next(source for source in signal["source_events"] if source["bsp_code"] == "2B")
    assert second_source["first_seen_time"] == "2026-11-20 09:16:00"
    assert second_source["confirmed_at"] == "2026-11-20 09:15:00"
    assert signal["evidence_updated_at"] == "2026-11-20 09:17:00"
    assert current["current_signals"] == []


def test_independent_same_time_opportunities_and_single_signal_compatibility():
    from chan_bsp.online.orchestrator import current_observation_signals

    payload = _production_payload()
    opposite = _production_payload(side="sell")
    separate_return = _production_payload(center_pending=True, shift=0.25)
    different_center = _production_payload(center_price_offset=0.5, include_second=False)
    events = [*payload["events"], *opposite["events"], *separate_return["events"], *different_center["events"]]
    for event in events:
        event["as_of"]["snapshot_revision"] = payload["snapshot_revision"]
        event["revisions"]["snapshot_revision"] = payload["snapshot_revision"]
        event["event_revision"] = bsp_event_revision(event)
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M")
    state = _observe(observer, {**payload, "events": events}, 1)
    assert sorted(signal["bsp_codes"] for signal in state["outbox"]) == [
        ["2B"], ["2B", "3B"], ["2S", "3S"], ["3B"],
    ]
    assert len(current_observation_signals(state)) == 4
    assert state["current_decision"]["signal"] == state["current_signals"][0]
    assert state["current_decision"]["signal"]["signal_id"] == max(state["emitted_signal_ids"])
    foreign = _production_payload(symbol="FOREIGN")
    foreign_state = _observe(OnlineBspOrchestrator(symbol="FOREIGN", base_level="1M"), foreign, 1)
    assert foreign_state["outbox"][0]["signal_id"] not in state["emitted_signal_ids"]


def test_cancelled_third_does_not_reopen_after_renumbering_and_restart(tmp_path):
    path = tmp_path / "cancelled.json"
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    payload = _production_payload(include_second=False)
    event = deepcopy(payload["events"][0])
    event.update(analysis_state="STRUCTURAL_CANDIDATE", state="STRUCTURAL_CANDIDATE")
    event["locator_confirmation"]["status"] = "PENDING"
    event["event_revision"] = bsp_event_revision(event)
    _observe(observer, {**payload, "events": [event]}, 1)
    cancelled = _observe(observer, {**payload, "events": []}, 2, component=True)
    assert event["event_id"] in cancelled["retired_event_ids"]
    same_sources = _production_payload(include_second=False, renumber=40)
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    assert _observe(observer, same_sources, 3, component=True)["outbox"] == []


@pytest.mark.parametrize("variant", ["hint_only", "incompatible_source_range"])
def test_incomplete_or_incompatible_evidence_keeps_both_events_independent(variant):
    payload = _production_payload()
    if variant == "hint_only":
        for event in payload["events"]:
            event.pop("trade_opportunity_evidence", None)
            event["event_revision"] = bsp_event_revision(event)
    else:
        second = next(event for event in payload["events"] if event["bsp_code"] == "2B")
        incompatible = _production_payload(return_wick=0.25, include_second=False)
        event, = incompatible["events"]
        assert event["critical_leg"]["source_fingerprint"] == second["critical_leg"]["source_fingerprint"]
        event["as_of"]["snapshot_revision"] = payload["snapshot_revision"]
        event["revisions"]["snapshot_revision"] = payload["snapshot_revision"]
        event["event_revision"] = bsp_event_revision(event)
        payload["events"] = [second, event]
    result = _observe(OnlineBspOrchestrator(symbol="TEST", base_level="1M"), payload, 1)
    assert sorted(signal["bsp_codes"] for signal in result["outbox"]) == [["2B"], ["3B"]]


def test_warmup_rule_upgrade_and_revocation_preserve_isolation(tmp_path):
    payload = _production_payload()
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M")
    isolated = _observe(observer, payload, 1, warmup=True)
    assert isolated["outbox"] == []
    assert _observe(observer, payload, 2, component=True)["outbox"] == []

    ready = next(event for event in payload["events"] if event["bsp_code"] == "2B")
    waiting = deepcopy(ready)
    waiting.update(analysis_state="STRUCTURAL_CANDIDATE", state="STRUCTURAL_CANDIDATE")
    waiting["locator_confirmation"]["status"] = "PENDING"
    waiting["event_revision"] = bsp_event_revision(waiting)
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M")
    _observe(observer, {**payload, "events": [waiting]}, 1)
    cancelled = _observe(observer, {**payload, "events": []}, 2, component=True)
    assert any(row["to_state"] == "CANCELLED" for row in cancelled["signal_journal"])
    assert _observe(observer, {**payload, "events": [ready]}, 3, component=True)["outbox"] == []

    path = tmp_path / "old-rules-state.json"
    old_revision = "chan-l1-bsp-complete-ac-ddgg-second-anchor-v13"
    old_event = deepcopy(ready)
    old_event.pop("trade_opportunity_evidence")
    old_event.pop("trade_opportunity_id")
    old_event["revisions"]["bsp_rules_revision"] = old_revision
    old_event["event_revision"] = bsp_event_revision(old_event)
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    old_signal, = _observe(observer, {**payload, "events": [old_event]}, 1, revision=old_revision)["outbox"]
    observer = OnlineBspOrchestrator(symbol="TEST", base_level="1M", state_path=path)
    upgraded = _observe(observer, payload, 2, component=True)
    assert upgraded["current_signals"] == []
    assert upgraded["emitted_signal_ids"] == [old_signal["signal_id"]]
    assert _observe(observer, payload, 3, component=True)["emitted_signal_ids"] == upgraded["emitted_signal_ids"]
