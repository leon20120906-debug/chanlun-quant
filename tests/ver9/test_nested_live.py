from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from chan_recursive_engine.signals import nested_live as live


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def stamp(minute: int) -> str:
    return (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%d %H:%M:%S")


def metric(area: float) -> dict:
    return {"bar_count": 2, "positive_area": area, "negative_area": area,
            "macd_positive_peak": area, "macd_negative_peak_abs": area,
            "dif_low": -area, "dif_high": area, "dea_low": -area, "dea_high": area}


def make_bundle(values: list[float], center_groups: list[list[int]], parent_end: int | None = None) -> tuple[dict, list[dict]]:
    l0: list[dict] = []
    l1: list[dict] = []
    for pos, (start, end) in enumerate(zip(values, values[1:]), 1):
        up = end > start
        span = abs(end - start)
        if up:
            knots = [start, start + .45 * span, start + .2 * span, end]
        else:
            knots = [start, start - .45 * span, start - .2 * span, end]
        ids: list[int] = []
        for left, right in zip(knots, knots[1:]):
            idx = len(l0) + 1
            ids.append(idx)
            l0.append({"idx": idx, "t1": stamp(100 + idx), "t2": stamp(101 + idx),
                       "p1": left, "p2": right, "direction": "up" if right > left else "down",
                       "is_sure": True, "source_level_local_indices": [idx],
                       "source_root_l0_segment_indices": [idx]})
        l1.append({"idx": pos, "t1": l0[ids[0] - 1]["t1"], "t2": l0[ids[-1] - 1]["t2"],
                   "p1": start, "p2": end, "direction": "up" if up else "down", "is_sure": True,
                   "source_level": "L0", "source_level_local_indices": ids,
                   "source_root_l0_segment_indices": ids})
    # A formal V24 L1 walk has odd source membership.  Its completion witness
    # is the immediately adjacent confirmed reverse L0 outside the source range.
    idx = len(l0) + 1
    last_direction = l1[-1]["direction"]
    start = float(l1[-1]["p2"])
    end = start + (1.0 if last_direction == "down" else -1.0)
    l0.append({"idx": idx, "t1": stamp(100 + idx), "t2": stamp(101 + idx),
               "p1": start, "p2": end, "direction": "up" if end > start else "down",
               "is_sure": True, "source_level_local_indices": [idx],
               "source_root_l0_segment_indices": [idx]})
    parent_end = parent_end or len(l1)
    roots = [root for row in l1[:parent_end] for root in row["source_root_l0_segment_indices"]]
    l2 = [{"idx": 1, "t1": l1[0]["t1"], "t2": l1[parent_end - 1]["t2"],
           "p1": l1[0]["p1"], "p2": l1[parent_end - 1]["p2"],
           "direction": "up" if l1[parent_end - 1]["p2"] > l1[0]["p1"] else "down",
           "is_sure": True, "source_level": "L1",
           "source_level_local_indices": list(range(1, parent_end + 1)),
           "source_root_l0_segment_indices": roots}]
    centers = []
    for cid, ids in enumerate(center_groups):
        rows = [l1[idx - 1] for idx in ids]
        centers.append({"center_id": cid, "parent_segment_idx": 1, "coordinate_lane": "formal",
                        "is_sure": True, "parent_is_sure": True,
                        "segment_indices": ids, "core_segment_indices": ids,
                        "zd": max(min(row["p1"], row["p2"]) for row in rows),
                        "zg": min(max(row["p1"], row["p2"]) for row in rows),
                        "dd": min(min(row["p1"], row["p2"]) for row in rows),
                        "gg": max(max(row["p1"], row["p2"]) for row in rows)})
    bundle = {"symbol": "SYN", "generated_at": "2026-01-01T04:00:00Z",
              "manifest": {"revision": "r1", "quality_gate": {
                  "structural_validation_passed": True, "sidepath_production_ready": True,
                  "strict_zero_audit_failure": True, "unresolved_failure_count": 0}},
              "levels": {level: {"segments": rows} for level, rows in
                         {"L0": l0, "L1": l1, "L2": l2, "L3": [], "L4": []}.items()},
              "centers_by_level": {"L1": centers},
              "watch_centers_by_level": {"L1": []}, "watch_segments_by_level": {"L1": l1}}
    bars = [{"time": stamp(i), "open": 100, "high": 101, "low": 99, "close": 100}
            for i in range(300)]
    return bundle, bars


@pytest.fixture
def known_macd(monkeypatch):
    def store(l0, l1, klines):
        l0_metrics = {int(row["idx"]): metric(12 if (int(row["idx"]) - 1) % 3 == 0 else 4) for row in l0}
        l1_metrics = {int(row["idx"]): metric(12 if int(row["idx"]) == 5 else 4) for row in l1}
        return l0_metrics, l1_metrics, []
    monkeypatch.setattr(live, "_macd_store", store)


def analyze(bundle: dict, bars: list[dict], **kwargs):
    return live.analyze_nested_live(bundle, klines=bars,
        observed_at="2026-01-02T00:00:00Z", market_time="2026-01-01 05:00:00",
        direction_policy="annotate_only", **kwargs)


def test_b1_has_strict_evidence_stable_identity_and_no_execution(known_macd):
    bundle, bars = make_bundle([110,100,106,101,105,90,96,91,95,80], [[2,3,4], [6,7,8]])
    result = analyze(bundle, bars)
    point = next(item for item in result["hypotheses"] if item["kind"] == "B1")
    assert point["stage"] == "confirmed"
    assert point["trigger_evidence_at"] is None
    assert point["operation_eligible"] is False
    assert point["operation_blockers"] == ["l0_internal_evidence_missing"]
    assert point["invalidation"]["active_before_trigger"] is False
    assert point["execution_enabled"] is False
    assert point["anchor"]["stable_identity"] == {"time": bundle["levels"]["L1"]["segments"][-1]["t1"], "price": 95.0}
    assert result["chart"]["segments"][-1]["idx"] == 9


def test_missing_macd_never_triggers(monkeypatch):
    bundle, bars = make_bundle([110,100,106,101,105,90,96,91,95,80], [[2,3,4], [6,7,8]])
    monkeypatch.setattr(live, "_macd_store", lambda l0, l1, klines: ({}, {}, ["klines_missing"]))
    result = analyze(bundle, bars)
    points = [item for item in result["hypotheses"] if item["kind"] == "B1"]
    assert points and all(item["stage"] == "prewatch" for item in points)
    assert not any(item["operation_eligible"] for item in points)


def test_two_member_watch_center_is_rejected(known_macd):
    bundle, bars = make_bundle([10,20,12,18,13,26,22], [[2,3,4]])
    bundle["watch_centers_by_level"]["L1"] = [{"segment_indices": [5,6],
        "core_segment_indices": [5,6], "parent_scope_fingerprint": "p"}]
    result = analyze(bundle, bars)
    assert any("member_or_core_count" in reason for reason in result["diagnostics"]["rejected_l1_centers"])


def test_b3_uses_first_retest_and_boundary_touch_invalidates(known_macd):
    bundle, bars = make_bundle([10,20,12,18,13,26,18,25], [[2,3,4]])
    result = analyze(bundle, bars)
    point = next(item for item in result["hypotheses"] if item["kind"] == "B3")
    assert point["structure_evidence"]["first_retest_only"] is True
    assert point["invalidation"]["triggered"] is True
    assert point["operation_eligible"] is False


def test_small_to_large_is_engineering_condition_and_needs_l0_timing(known_macd):
    bundle, bars = make_bundle([10,20,12,25,18], [])
    result = analyze(bundle, bars)
    point = next(item for item in result["hypotheses"] if item["kind"] == "B2")
    assert point["structure_evidence"]["classification"] == "engineering_condition_not_original_text_theorem"
    assert point["structure_evidence"]["first_l1_retest_only"] is True
    assert point["execution_enabled"] is False


def test_time_and_price_inputs_fail_closed(known_macd):
    bundle, bars = make_bundle([10,20,12,18,13,26,22], [[2,3,4]])
    with pytest.raises(ValueError, match="finite"):
        analyze(bundle, bars, current_price=float("nan"))
    future = deepcopy(bundle)
    future["generated_at"] = "2026-01-03T00:00:00Z"
    with pytest.raises(ValueError, match="future"):
        analyze(future, bars)



def test_with_trend_uses_l2_only_and_completed_higher_conflict_blocks(known_macd):
    bundle, bars = make_bundle([110,100,106,101,105,90,96,91,95,80], [[2,3,4], [6,7,8]])
    bundle["levels"]["L2"]["segments"][0]["direction"] = "up"
    aligned = live.analyze_nested_live(bundle, klines=bars,
        observed_at="2026-01-02T00:00:00Z", market_time="2026-01-01 05:00:00")
    point = next(item for item in aligned["hypotheses"] if item["kind"] == "B1")
    assert aligned["context"]["main_direction_source"] == "L2.completed"
    assert point["policy_passed"] is True
    l3 = deepcopy(bundle["levels"]["L2"]["segments"][0])
    l3.update(idx=1, direction="down", source_level="L2")
    bundle["levels"]["L3"]["segments"] = [l3]
    blocked = live.analyze_nested_live(bundle, klines=bars,
        observed_at="2026-01-02T00:00:00Z", market_time="2026-01-01 05:00:00")
    point = next(item for item in blocked["hypotheses"] if item["kind"] == "B1")
    assert blocked["context"]["conflicts"][0]["level"] == "L3"
    assert point["policy_passed"] is False



def test_watch_coordinate_offset_maps_members_and_parent_to_same_hypothesis(known_macd):
    bundle, bars = make_bundle([110,100,106,101,105,90,96,91,95,80], [[2,3,4], [6,7,8]])
    formal_result = analyze(bundle, bars)
    formal_point = next(item for item in formal_result["hypotheses"] if item["kind"] == "B1")
    watch_rows = []
    for row in bundle["levels"]["L1"]["segments"]:
        shifted = deepcopy(row)
        shifted["idx"] = int(row["idx"]) + 100
        watch_rows.append(shifted)
    watch_centers = []
    for center in bundle["centers_by_level"]["L1"]:
        shifted = deepcopy(center)
        shifted["segment_indices"] = [idx + 100 for idx in center["segment_indices"]]
        shifted["core_segment_indices"] = [idx + 100 for idx in center["core_segment_indices"]]
        shifted["parent_source_level_local_indices"] = list(range(101, 110))
        shifted["parent_scope_fingerprint"] = "same-watch-parent"
        shifted["coordinate_lane"] = "watch"
        watch_centers.append(shifted)
    bundle["centers_by_level"]["L1"] = []
    bundle["watch_segments_by_level"]["L1"] = watch_rows
    bundle["watch_centers_by_level"]["L1"] = watch_centers
    watch_result = analyze(bundle, bars)
    watch_point = next(item for item in watch_result["hypotheses"] if item["kind"] == "B1")
    assert (watch_point["id"], watch_point["stage"], watch_point["candidate_price"]) == (
        formal_point["id"], formal_point["stage"], formal_point["candidate_price"])


def mirror_prices(bundle: dict) -> dict:
    mirrored = deepcopy(bundle)
    for payload in mirrored["levels"].values():
        for row in payload["segments"]:
            row["p1"], row["p2"] = 300 - row["p1"], 300 - row["p2"]
            row["direction"] = "down" if row["direction"] == "up" else "up"
    for center in mirrored["centers_by_level"]["L1"]:
        center["zd"], center["zg"] = 300 - center["zg"], 300 - center["zd"]
        center["dd"], center["gg"] = 300 - center["gg"], 300 - center["dd"]
    mirrored["watch_segments_by_level"]["L1"] = deepcopy(mirrored["levels"]["L1"]["segments"])
    return mirrored


@pytest.mark.parametrize("mirror", [False, True])
def test_quote_new_extreme_cannot_reuse_old_l0_trigger_evidence(known_macd, mirror):
    bundle, bars = make_bundle([110,100,106,101,105,90,96,91,95,80], [[2,3,4], [6,7,8]])
    if mirror:
        bundle = mirror_prices(bundle)
    kind = "S1" if mirror else "B1"
    quote = 221.0 if mirror else 79.0
    result = analyze(bundle, bars, current_price=quote)
    point = next(item for item in result["hypotheses"] if item["kind"] == kind)
    assert point["candidate_price"] == quote
    assert point["stage"] == "prewatch"
    assert "live_quote_extended_unconfirmed_extreme" in point["missing_evidence"]
    assert point["operation_eligible"] is False
    assert point["trigger_evidence_at"] is None


def test_growing_l0_uses_its_own_internal_trigger_without_waiting_for_reverse_l0():
    row = {"idx": 1, "t1": stamp(100), "t2": stamp(110), "p1": 120, "p2": 99,
           "direction": "down", "is_sure": False, "source_root_l0_segment_indices": [1],
           "_terminal_source_supplied": True,
           "_terminal_observation": {"timing_ready": True, "local_reversal_triggered": True,
                                     "formal_ended": False, "missing_evidence": []}}
    anchor = {**row, "source_level_local_indices": [1], "source_root_l0_segment_indices": [1], "provisional": True}
    evidence, missing, ready = live._nested_timing(anchor, trend="down", l0_by_idx={1: row}, metrics={}, klines=[])
    assert ready and not missing
    assert evidence["terminal_evidence"]["formal_ended"] is False
    assert evidence["reverse_successor_confirmed"] is False
    row["_terminal_observation"] = {"timing_ready": False, "missing_evidence": ["weakening_not_present"]}
    assert live._nested_timing(anchor, trend="down", l0_by_idx={1: row}, metrics={}, klines=[])[2] is False
    row.pop("_terminal_observation")
    assert live._nested_timing(anchor, trend="down", l0_by_idx={1: row}, metrics={}, klines=[])[1] == ["l0_internal_evidence_missing"]


@pytest.mark.parametrize("mirror", [False, True])
def test_oscillation_needs_closed_return_and_internal_evidence(monkeypatch, mirror):
    bundle, _ = make_bundle([105,100,106,99], [[1,2,3]])
    if mirror:
        bundle = mirror_prices(bundle)
    l1 = bundle["levels"]["L1"]["segments"]
    centers, _ = live._validated_centers(bundle, l1)
    quote = 197 if mirror else 103
    terminal = {"timing_ready": True, "candidate_extreme": {"time": l1[-1]["t2"], "price": 201 if mirror else 99}}
    monkeypatch.setattr(live, "_nested_timing", lambda *args, **kwargs: ({"terminal_evidence": terminal}, [], True))
    bars = [{"time": stamp(130), "close": quote}]
    args = dict(symbol="SYN", l1=l1, centers=centers, thirds=[], l0_by_idx={}, l0_metrics={},
                klines=bars, context={"direction_policy": "annotate_only"}, quality_blocked=False, candidate_price=quote)
    point = live._oscillation(**args)[0]
    assert point["kind"] == ("OSC_SELL" if mirror else "OSC_BUY")
    assert point["stage"] == "confirmed" and point["operation_eligible"]
    assert point["structure_evidence"]["closed_return_confirmed"]
    bars[-1]["close"] = 201 if mirror else 99
    point = live._oscillation(**args)[0]
    assert not point["operation_eligible"]
    assert "center_return_closed_evidence_missing" in point["missing_evidence"]


def test_formal_child_coordinates_map_by_roots_and_require_matching_endpoints():
    rows = [{"idx": i, "t1": stamp(100+i), "t2": stamp(101+i), "p1": p1, "p2": p2,
             "direction": "up" if p2 > p1 else "down", "is_sure": True,
             "source_root_l0_segment_indices": [i]}
            for i, p1, p2 in [(11,120,100),(12,100,106),(13,106,99)]]
    rows[-1].update(_terminal_source_supplied=True,
                   _terminal_observation={"timing_ready": True, "missing_evidence": []})
    anchor = {"t1": rows[0]["t1"], "t2": rows[-1]["t2"], "p1": 120, "p2": 99,
              "source_level_local_indices": [10,11,12], "source_root_l0_segment_indices": [11,12,13]}
    evidence, missing, ready = live._nested_timing(anchor, trend="down",
        l0_by_idx={r["idx"]: r for r in rows}, metrics={}, klines=[])
    assert ready and not missing
    assert evidence["source_l0_indices"] == [11,12,13]
    assert evidence["declared_source_local_indices"] == [10,11,12]
    anchor["p2"] = 98
    assert live._nested_timing(anchor, trend="down",l0_by_idx={r["idx"]:r for r in rows},
                               metrics={},klines=[])[1] == ["l0_source_endpoint_mismatch"]
