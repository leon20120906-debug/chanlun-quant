from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from chan_bsp.bundle import _canonical_revision, build_official_bsp_event_bundle
from chan_bsp.macd import evaluate_center_zero_axis_pullback
from chan_bsp.macd_input import resolve_prefix_macd_rows
from chan_recursive_engine.signals import macd_divergence


def _fixture(side):
    sign = 1 if side == "buy" else -1
    prices = [130, 120, 125, 121, 124, 100, 106, 101, 105, 97, 99, 94]
    if side == "sell":
        prices = [230 - price for price in prices]
    times = [datetime(2026, 11, 20, 9, 0) + timedelta(minutes=i) for i in range(len(prices))]
    labels = [time.strftime("%Y-%m-%d %H:%M:%S") for time in times]

    def segment(idx, start, end):
        source_prices = prices[start:end + 1]
        direction = "down" if prices[end] < prices[start] else "up"
        return {
            "idx": idx, "direction": direction, "dir": direction.upper(),
            "p1": prices[start], "p2": prices[end],
            "low": min(source_prices), "high": max(source_prices),
            "t1": labels[start], "t2": labels[end], "is_sure": True,
            "source_root_l0_segment_indices": list(range(start + 1, end + 1)),
        }

    l0 = [segment(i, i - 1, i) for i in range(1, len(prices))]
    l1 = [segment(i, i - 1, i) for i in range(1, 9)] + [segment(9, 8, 11)]
    for row in l1:
        row.update({
            "source_level": "L0",
            "source_level_local_indices": list(row["source_root_l0_segment_indices"]),
        })
    parent = segment(1, 0, 11)
    parent.update({"source_level": "L1", "source_level_local_indices": list(range(1, 10))})
    centers = []
    for idx, members, bounds in (
        (1, [2, 3, 4], (121, 124)),
        (2, [6, 7, 8], (101, 105)),
    ):
        zd, zg = bounds if side == "buy" else (230 - bounds[1], 230 - bounds[0])
        centers.append({
            "center_id": idx, "zd": zd, "zg": zg,
            "start_seg_idx": members[0], "end_seg_idx": members[-1],
            "core_start_seg_idx": members[0], "core_end_seg_idx": members[-1],
            "core_segment_indices": members, "segment_indices": members,
            "connector_global_indices": [5], "leave_global_indices": [9],
            "leave_seg_idx": 5 if idx == 1 else 9,
            "source_level": "L1", "parent_level": "L2", "parent_segment_idx": 1,
            "parent_direction": parent["direction"], "parent_is_sure": True,
            "is_sure": True, "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE",
        })
    bundle = {
        "levels": {"L0": {"segments": l0}, "L1": {"segments": l1}, "L2": {"segments": [parent]}},
        "centers_by_level": {"L1": centers},
    }
    klines = [
        {"time": time, "open": price, "high": price, "low": price, "close": price, "is_closed": True}
        for time, price in zip(labels, prices)
    ]
    samples = {5: (-12, -5, -4), 9: (-3, -4, -3), 11: (-1, -2, -1)}
    macd_rows = []
    for idx, (bar, time) in enumerate(zip(klines, times)):
        histogram, dif, dea = samples.get(idx, (0, -0.1, -0.2))
        macd_rows.append({
            "time": bar["time"], "time_key": time, "close": bar["close"],
            "macd": sign * histogram, "dif": sign * dif, "dea": sign * dea,
        })
    return bundle, klines, macd_rows


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("variant", [
    "qualified", "too_far", "missing_field", "missing_member", "non_numeric", "nan", "inf",
    "partial_interval", "other_version", "all_metrics_other_version", "other_roots", "other_interval",
    "reused_wrong_prefix",
])
def test_official_first_class_requires_current_complete_center_proof(side, variant, monkeypatch):
    bundle, klines, macd_rows = _fixture(side)
    sign = 1 if side == "buy" else -1
    if variant == "too_far":
        for idx in (6, 7, 8):
            macd_rows[idx].update({"dif": sign * -4.2, "dea": sign * -4.0})
    elif variant == "missing_field":
        del macd_rows[6]["dif"]
    elif variant == "missing_member":
        del klines[6], macd_rows[6]
    elif variant in {"non_numeric", "nan", "inf"}:
        macd_rows[6]["dif"] = {"non_numeric": "invalid", "nan": float("nan"), "inf": float("inf")}[variant]
    elif variant == "partial_interval":
        earlier = macd_rows[6]["time_key"] - timedelta(seconds=30)
        time = earlier.strftime("%Y-%m-%d %H:%M:%S")
        klines[6]["time"] = time
        macd_rows[6].update({"time": time, "time_key": earlier})
    elif variant == "reused_wrong_prefix":
        macd_rows = resolve_prefix_macd_rows(klines, macd_rows)
        middle_bar = klines[6]
        middle_bar["close"] -= sign * 0.125
        middle_bar["low"] = min(middle_bar["open"], middle_bar["close"])
        middle_bar["high"] = max(middle_bar["open"], middle_bar["close"])
    elif variant in {"other_version", "all_metrics_other_version", "other_roots", "other_interval"}:
        original = macd_divergence.build_segment_macd_metrics_by_idx

        def stale_metric(**kwargs):
            metrics = original(**kwargs)
            if kwargs["segments"][0].get("source_level") == "L0":
                if variant == "other_version":
                    metrics[6]["macd_revision"] = "different-closed-prefix"
                elif variant == "all_metrics_other_version":
                    for metric in metrics.values():
                        metric["macd_revision"] = "different-closed-prefix"
                elif variant == "other_roots":
                    metrics[6]["source_root_l0_segment_indices"] = [5]
                else:
                    metrics[6]["segment_t2"] = bundle["levels"]["L1"][6]["t2"]
            return metrics

        monkeypatch.setattr(macd_divergence, "build_segment_macd_metrics_by_idx", stale_metric)

    payload = build_official_bsp_event_bundle(
        bundle=bundle, symbol="TEST", base_level="1M", klines=klines, macd_rows=macd_rows,
        contract_validation={"passed": True, "bundle_revision": _canonical_revision(bundle)},
    )
    first_events = [event for event in payload["events"] if event["bsp_family"] == "first"]
    if variant == "qualified":
        event, = first_events
        assert event["bsp_code"] == ("1B" if side == "buy" else "1S")
        proof = event["evidence"]["zero_axis_pullback"]
        assert (proof["status"], proof["available"], proof["passed"]) == ("passed", True, True)
        assert proof["center_member_root_l0_indices"] == [6, 7, 8]
        assert proof["macd_revision"] == event["revisions"]["macd_revision"]
        assert proof["as_of_root_l0_idx"] == 11
        assert event["evidence"]["previous_leg_macd_area"] == 12.0
        assert event["evidence"]["current_leg_macd_area"] == 4.0
        assert event["locator_confirmation"]["status"] == "CONFIRMED"
    else:
        assert first_events == []
        assert not any(event["bsp_family"] == "first" for event in payload["triggered_events"])
        assert not any(event["bsp_family"] == "first" for event in payload["historical_morphology_events"])


@pytest.mark.parametrize(
    ("value", "status", "available", "passed"),
    [(-0.1, "passed", True, True), (-4.9, "failed", True, False),
     (None, "insufficient", False, False), ("invalid", "insufficient", False, False),
     (float("nan"), "insufficient", False, False), (float("-inf"), "insufficient", False, False)],
)
def test_zero_axis_evidence_status(value, status, available, passed):
    metrics = [{"dif_high": value, "dif_low": value, "dea_high": value, "dea_low": value}]
    result = evaluate_center_zero_axis_pullback({"dif_low": -5.0}, metrics, direction="down")
    assert (result["status"], result["available"], result["passed"]) == (status, available, passed)
