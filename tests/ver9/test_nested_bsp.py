from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from chan_recursive_engine.signals import nested_bsp as bsp


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def stamp(minute):
    return (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%d %H:%M:%S")


def segment(idx, start, end, minute, roots, level):
    return {"idx": idx, "name": f"{level}.{idx - 1}", "p1": start, "p2": end,
            "low": min(start, end), "high": max(start, end), "is_sure": True,
            "direction": "up" if end > start else "down", "source_level": level,
            "t1": stamp(minute), "t2": stamp(minute + 1),
            "source_level_local_indices": list(roots), "source_root_l0_segment_indices": list(roots)}


def market(values, center_groups, parent_end=None):
    l0, l1 = [], []
    for pos, (start, end) in enumerate(zip(values, values[1:]), 1):
        delta = end - start
        knots = [start, end - .3 * delta, start + .2 * delta, end]
        ids = list(range(3 * pos - 2, 3 * pos + 1))
        for idx, left, right in zip(ids, knots, knots[1:]):
            l0.append(segment(idx, left, right, 120 + idx, [idx], "L0_input"))
        item = segment(pos, start, end, 120 + ids[0], ids, "L0")
        item["t2"] = l0[-1]["t2"]
        l1.append(item)
    idx = len(l0) + 1
    end = values[-1] + (1 if values[-1] < values[-2] else -1)
    l0.append(segment(idx, values[-1], end, 120 + idx, [idx], "L0_input"))
    parent_end = parent_end or len(l1)
    parent = segment(1, values[0], values[parent_end], 121, range(1, parent_end + 1), "L1")
    parent["t2"] = l1[parent_end - 1]["t2"]
    parent["source_root_l0_segment_indices"] = list(range(1, parent_end * 3 + 1))
    centers = []
    for cid, ids in enumerate(center_groups):
        rows = [l1[i - 1] for i in ids]
        centers.append({"center_id": cid, "parent_segment_idx": 1, "parent_level": "L2",
            "source_level": "L1", "coordinate_lane": "formal", "is_sure": True,
            "parent_is_sure": True, "terminal_child_is_sure": True, "leave_is_sure": True,
            "lifecycle_state": "LEFT_INSIDE_PARENT", "eligible_for_leave_based_bsp": True,
            "segment_indices": list(ids), "core_segment_indices": list(ids),
            "start_seg_idx": ids[0], "end_seg_idx": ids[-1], "segment_count": len(ids),
            "leave_global_indices": [ids[-1] + 1],
            "zd": max(r["low"] for r in rows), "zg": min(r["high"] for r in rows),
            "dd": min(r["low"] for r in rows), "gg": max(r["high"] for r in rows)})
    observed = (BASE + timedelta(minutes=180)).isoformat()
    bundle = {"symbol": "SYNTHETIC", "generated_at": observed, "status": "ok",
        "manifest": {"status": "ok", "quality_gate": {"structural_validation_passed": True,
            "sidepath_production_ready": True, "strict_zero_audit_failure": True, "unresolved_failure_count": 0}},
        "levels": {k: {"segments": v} for k, v in {"L0": l0, "L1": l1, "L2": [parent], "L3": [], "L4": []}.items()},
        "centers_by_level": {"L1": centers}, "watch_centers_by_level": {"L1": []}}
    bars = [{"time": stamp(i), "open": 100, "high": 101, "low": 99, "close": 100} for i in range(181)]
    return bundle, bars, observed


def metrics(area):
    return {"bar_count": 3, "positive_area": area, "negative_area": area,
            "macd_positive_peak": area, "macd_negative_peak_abs": area,
            "dif_low": -area, "dif_high": area, "dea_low": -area, "dea_high": area}


@pytest.fixture
def known_momentum(monkeypatch):
    # Isolate structural rules with explicit leg evidence. The real CSV smoke
    # exercises the actual EMA/aggregation implementation without this seam.
    def store(l0, l1, klines, periods):
        return ({s["idx"]: metrics(12 if s["idx"] % 3 == 1 else 4) for s in l0},
                {s["idx"]: metrics({4: 12, 5: 12, 6: 4, 9: 4, 13: 2}.get(s["idx"], 10)) for s in l1}, [])
    monkeypatch.setattr(bsp, "_macd_store", store)


def mirrored(bundle):
    result = deepcopy(bundle)
    for level in result["levels"].values():
        for s in level["segments"]:
            s["p1"], s["p2"] = 300 - s["p1"], 300 - s["p2"]
            s["low"], s["high"] = 300 - s["high"], 300 - s["low"]
            s["direction"] = "down" if s["direction"] == "up" else "up"
    for c in result["centers_by_level"]["L1"]:
        c["zd"], c["zg"] = 300 - c["zg"], 300 - c["zd"]
        c["dd"], c["gg"] = 300 - c["gg"], 300 - c["dd"]
    return result


def analyze(case, **kwargs):
    bundle, bars, observed = case
    return bsp.analyze_nested_bsp(bundle, klines=bars, observed_at=observed, **kwargs)


@pytest.mark.parametrize("mirror", [False, True])
def test_first_and_first_retest_second_class(known_momentum, mirror):
    b, bars, observed = market([110,100,106,101,105,90,96,91,95,80,92,84], [[2,3,4],[6,7,8]], 9)
    if mirror:
        b = mirrored(b)
    result = analyze((b,bars,observed))
    expected = {"S1", "S2"} if mirror else {"B1", "B2"}
    signals = [s for s in result["signals"] if s["kind"] in expected]
    assert {s["kind"] for s in signals} == expected
    assert all(s["status"] == "confirmed" for s in signals)
    assert all(s["available_at"]["known_at"] is None for s in signals)
    assert all(s["execution_enabled"] is False for s in signals)


@pytest.mark.parametrize("mirror", [False, True])
def test_third_class_and_root_envelope_does_not_change_level_geometry(known_momentum, mirror):
    b,bars,observed = market([10,20,12,18,13,26,22], [[2,3,4]], 5)
    b["levels"]["L1"]["segments"][-1]["low"] = 0
    if mirror:
        b = mirrored(b)
    expected = "S3" if mirror else "B3"
    result = analyze((b,bars,observed), direction_policy="annotate_only")
    signals = [s for s in result["signals"] if s["kind"] == expected]
    assert len(signals) == 1
    assert signals[0]["status"] == "confirmed"
    assert signals[0]["eligibility"]["policy_passed"] is True
    assert not any(s["kind"].startswith("OSC") for s in result["signals"])


@pytest.mark.parametrize("mirror", [False, True])
def test_center_oscillation_is_separate_type(known_momentum, mirror):
    b,bars,observed = market([10,20,12,18,13,26,12,27], [[2,3,4]], 7)
    center = b["centers_by_level"]["L1"][0]
    center.update(segment_indices=[2,3,4,5,6], end_seg_idx=6, segment_count=5,
                  leave_global_indices=[7], dd=12, gg=26)
    if mirror:
        b = mirrored(b)
    result = analyze((b,bars,observed))
    kinds = {s["kind"]: s for s in result["signals"]}
    expected = "OSC_SELL" if mirror else "OSC_BUY"
    assert kinds[expected]["status"] == "confirmed"
    assert not {"B1", "S1", "B3", "S3"}.intersection(kinds)


@pytest.mark.parametrize("damage", ["missing_child", "pending_child", "wrong_root", "duplicate_idx", "pending_anchor"])
def test_invalid_provenance_never_confirms(known_momentum, damage):
    case = market([10,20,12,18,13,26,22], [[2,3,4]], 5)
    b = case[0]
    l0 = b["levels"]["L0"]["segments"]
    anchor = b["levels"]["L1"]["segments"][-1]
    if damage == "missing_child":
        del l0[16]
    elif damage == "pending_child":
        l0[16]["is_sure"] = False
    elif damage == "wrong_root":
        anchor["source_root_l0_segment_indices"] = [1,2,3]
    elif damage == "duplicate_idx":
        l0.append(deepcopy(l0[16]))
    else:
        anchor["confirmation_status"] = "pending"
    result = analyze(case)
    assert not any(s["status"] == "confirmed" for s in result["signals"])
    assert result["summary"]["entry_eligible_count"] == 0


def test_boundary_contact_is_not_third_class(known_momentum):
    result = analyze(market([10,20,12,18,13,26,18], [[2,3,4]], 5))
    assert not any(s["kind"] in {"B3", "S3"} for s in result["signals"])


def test_three_centers_only_compare_last_pair(known_momentum):
    result = analyze(market([110,100,106,101,105,90,96,91,95,80,86,81,85,70], [[2,3,4],[6,7,8],[10,11,12]], 13))
    firsts = [s for s in result["signals"] if s["kind"] == "B1"]
    assert len(firsts) == 1
    assert firsts[0]["structure_evidence"]["connector_l1_segment_indices"] == [9]
    assert firsts[0]["structure_evidence"]["outgoing_l1_segment_indices"] == [13]


def test_missing_ohlc_cannot_confirm():
    b,_,observed = market([10,20,12,18,13,26,22], [[2,3,4]], 5)
    result = bsp.analyze_nested_bsp(b, observed_at=observed)
    assert result["signals"]
    assert all(s["status"] != "confirmed" for s in result["signals"])


def test_future_snapshot_observation_rejected(known_momentum):
    b,bars,_ = market([10,20,12,18,13,26,22], [[2,3,4]], 5)
    try:
        result = bsp.analyze_nested_bsp(b, klines=bars, observed_at=BASE.isoformat())
    except ValueError:
        return
    assert not any(s["status"] == "confirmed" or s["entry_eligible"] for s in result["signals"])


def test_duplicate_bars_and_nonfinite_prices_fail_closed():
    b,bars,observed = market([10,20,12,18,13,26,22], [[2,3,4]], 5)
    for corrupt in [bars + [deepcopy(bars[80])], [dict(row, close=float("nan")) if i==80 else row for i,row in enumerate(bars)]]:
        result = bsp.analyze_nested_bsp(b, klines=corrupt, observed_at=observed)
        assert result["diagnostics"]["macd_missing"]
        assert not any(s["status"] == "confirmed" for s in result["signals"])


def test_failed_first_retest_cannot_be_replaced_by_later_retest(known_momentum):
    result = analyze(market([110,100,106,101,105,90,96,91,95,80,92,79,94,84], [[2,3,4],[6,7,8]], 9))
    assert not any(s["kind"] == "B2" for s in result["signals"])


def test_higher_conflict_filters_entry_without_erasing_exit_reference(known_momentum):
    b,bars,observed = market([10,20,12,18,13,26,22], [[2,3,4]], 5)
    high = deepcopy(b["levels"]["L2"]["segments"][0])
    high["p1"], high["p2"], high["direction"] = 40, 30, "down"
    high["source_level"] = "L2"
    b["levels"]["L3"]["segments"] = [high]
    result = analyze((b,bars,observed))
    point = next(s for s in result["signals"] if s["kind"] == "B3")
    assert point["status"] == "confirmed"
    assert point["higher_context"]["has_conflict"] is True
    assert point["eligibility"]["policy_passed"] is False
    assert point["entry_eligible"] is False
    assert point["exit_reference"] is True


def test_confirmed_l0_after_latest_l1_invalidates_without_new_l1(known_momentum):
    b,bars,observed = market([10,20,12,18,13,26,22], [[2,3,4]], 5)
    # L1 ends at 22; after its confirmed reverse L0, a new confirmed L0 drops
    # to the centre boundary before a new formal L1 has formed.
    l0 = b["levels"]["L0"]["segments"]
    idx = len(l0) + 1
    l0.append(segment(idx, l0[-1]["p2"], 17, 120 + idx, [idx], "L0_input"))
    result = analyze((b,bars,observed))
    point = next(s for s in result["signals"] if s["kind"] == "B3")
    assert point["status"] == "invalidated"
    assert point["structure_policy_eligible"] is False
