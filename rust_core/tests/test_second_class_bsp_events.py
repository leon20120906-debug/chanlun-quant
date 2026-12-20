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

from test_first_class_bsp_events import _bind_metrics, _center_metrics, _downtrend_fixture, _run as _run_first, _segment


def _fixture(side="buy"):
    levels, centers, metrics = _downtrend_fixture()
    if side == "sell":
        for payload in levels.values():
            for row in payload["segments"]:
                old_direction = row["direction"]
                p1, p2 = 200 - float(row["p1"]), 200 - float(row["p2"])
                row.update({"p1": p1, "p2": p2, "low": min(p1, p2), "high": max(p1, p2), "direction": "up" if old_direction == "down" else "down", "dir": "UP" if old_direction == "down" else "DOWN"})
        for center in centers["L2"]:
            zd, zg = center["zd"], center["zg"]
            center.update({"zd": 200 - zg, "zg": 200 - zd, "parent_direction": "up"})
        metrics = {"L2": {
            **_center_metrics(4, 5, 6),
            3: {"positive_area": 10.0, "macd_positive_peak": 4.0, "dif_high": 5.0, "dea_high": 4.0, "bar_count": 30},
            7: {"positive_area": 4.0, "macd_positive_peak": 2.0, "dif_high": 2.0, "dea_high": 1.5, "bar_count": 24},
        }}
        _bind_metrics(levels, metrics)
    anchor = _run_first(levels, centers, metrics)[0]
    anchor["analysis_state"] = anchor["state"] = "NESTING_CONFIRMED"
    anchor["locator_confirmation"] = {"status": "CONFIRMED", "confirmation_id": "loc-test"}
    anchor["readiness"] = {"status": "NESTING_CONFIRMED", "blocker": ""}
    from chan_bsp.events import bsp_event_revision
    anchor["event_revision"] = bsp_event_revision(anchor)

    if side == "buy":
        return_direction, p1, p2 = "down", 88.0, 86.0
    else:
        return_direction, p1, p2 = "up", 112.0, 114.0
    levels["L2"]["segments"].append(_segment(9, return_direction, p1, p2, [25, 26, 27], children=[25, 26, 27], source_level="L1"))
    opposite = "up" if return_direction == "down" else "down"
    levels["L1"]["segments"].extend([
        _segment(25, return_direction, p1, (p1 + p2) / 2, [25]),
        _segment(26, opposite, (p1 + p2) / 2, p1, [26]),
        _segment(27, return_direction, p1, p2, [27], children=[27], source_level="L0"),
    ])
    for idx in (25, 26, 27):
        direction = return_direction if idx != 26 else opposite
        levels["L0"]["segments"].append(_segment(idx, direction, p1, p2, [idx]))
    return levels, [anchor]


def _run(levels, anchors, **overrides):
    from chan_bsp.second_class import detect_second_class_events

    kwargs = dict(
        symbol="XAUUSD", base_level="1M", target_level="L2", levels=levels,
        centers_by_level={}, first_class_events=anchors, as_of_root_l0_idx=27,
        input_snapshot_mode="prefix_recomputed", structure_manifest_revision="sha256:structure-2",
        algorithm_revision="same-level-v1", level_revision="sha256:l2-2", snapshot_revision="sha256:snapshot-2",
    )
    kwargs.update(overrides)
    return detect_second_class_events(**kwargs)


def _production_l1_fixture(side: str):
    from chan_bsp.events import bsp_event_revision, source_fingerprint

    prices = [
        (100.0, 96.0),
        (96.0, 98.0),
        (98.0, 90.0),
        (90.0, 95.0),
        (95.0, 93.0),
        (93.0, 105.0),
        (105.0, 101.0),
        (101.0, 103.0),
        (103.0, 94.0),
    ]
    directions = ["down", "up", "down", "up", "down", "up", "down", "up", "down"]
    if side == "sell":
        prices = [(200.0 - p1, 200.0 - p2) for p1, p2 in prices]
        directions = ["up" if direction == "down" else "down" for direction in directions]
    l0 = [
        _segment(idx, directions[idx], p1, p2, [idx])
        for idx, (p1, p2) in enumerate(prices)
    ]
    l1_directions = ["down", "up", "down"] if side == "buy" else ["up", "down", "up"]
    l1_prices = [(100.0, 90.0), (90.0, 105.0), (105.0, 94.0)]
    if side == "sell":
        l1_prices = [(200.0 - p1, 200.0 - p2) for p1, p2 in l1_prices]
    l1 = []
    for idx, (direction, (p1, p2)) in enumerate(zip(l1_directions, l1_prices)):
        row = _segment(
            idx,
            direction,
            p1,
            p2,
            range(idx * 3, idx * 3 + 3),
            children=range(idx * 3, idx * 3 + 3),
            source_level="L0",
        )
        row.update(
            {
                "t1": f"2026.01.01 09:{idx * 3:02d}:00",
                "t2": f"2026.01.01 09:{(idx + 1) * 3:02d}:00",
            }
        )
        l1.append(row)
    anchor = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": f"production-l1-first-{side}",
        "event_revision": "",
        "scope": {"symbol": "XAUUSD", "base_level": "1M"},
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "bsp_family": "first",
        "bsp_code": "1B" if side == "buy" else "1S",
        "analysis_state": "NESTING_CONFIRMED",
        "state": "NESTING_CONFIRMED",
        "side": side,
        "critical_leg": {
            "segment_idx": 0,
            "source_fingerprint": source_fingerprint(l0[:3]),
            "root_l0_segment_indices": [0, 1, 2],
        },
        "as_of": {"verified": True, "snapshot_mode": "prefix_recomputed"},
        "locator_confirmation": {"status": "CONFIRMED"},
        "readiness": {"status": "NESTING_CONFIRMED"},
        "structural_candidate": {"first_extreme": 90.0 if side == "buy" else 110.0},
        "revisions": {},
    }
    anchor["event_revision"] = bsp_event_revision(anchor)
    return {"L0": {"segments": l0}, "L1": {"segments": l1}}, anchor


def _run_production_l1(side: str):
    from chan_bsp.second_class import detect_second_class_events

    levels, anchor = _production_l1_fixture(side)
    return detect_second_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L1",
        levels=levels,
        centers_by_level={},
        first_class_events=[anchor],
        as_of_root_l0_idx=8,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure-production-l1",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l1-production",
        snapshot_revision="sha256:snapshot-production",
    )


def test_production_l1_second_buy_completes_on_first_return_without_extra_confirm_leg():
    events = _run_production_l1("buy")

    assert len(events) == 1
    assert events[0]["bsp_code"] == "2B"
    assert events[0]["critical_leg"]["segment_idx"] == 2
    assert events[0]["structural_candidate"]["first_return_ordinal"] == 1
    assert events[0]["confirmation_path"] == []
    assert events[0]["interval_nesting"]["status"] == "NOT_EVALUATED"


def test_production_l1_second_sell_completes_on_first_return_without_extra_confirm_leg():
    events = _run_production_l1("sell")

    assert len(events) == 1
    assert events[0]["bsp_code"] == "2S"
    assert events[0]["critical_leg"]["segment_idx"] == 2
    assert events[0]["structural_candidate"]["first_return_ordinal"] == 1
    assert events[0]["confirmation_path"] == []
    assert events[0]["interval_nesting"]["status"] == "NOT_EVALUATED"


def test_detects_second_buy_anchored_to_confirmed_first_buy():
    levels, anchors = _fixture("buy")
    event = _run(levels, anchors)[0]

    assert event["bsp_code"] == "2B"
    assert event["anchor_first_event"]["event_id"] == anchors[0]["event_id"]
    assert event["structural_candidate"]["first_return_ordinal"] == 1
    assert event["structural_candidate"]["extreme_not_broken"] is True
    assert event["departure_leg"]["segment_idx"] == 8
    assert event["critical_leg"]["segment_idx"] == 9
    assert event["confirmation_path"] == []
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["trigger"]["status"] == "PENDING"
    assert all(
        "movement_proxy_qualification" in leg
        for leg in event["semantic_mapping"]["legs"]
    )


def test_second_class_morphology_accepts_first_class_shape_without_nesting(
    monkeypatch,
):
    from chan_bsp import second_class
    from chan_bsp.events import bsp_event_revision

    def fail_if_called(**_kwargs):
        raise AssertionError("morphology detection must not evaluate interval nesting")

    monkeypatch.setattr(
        second_class,
        "build_terminal_interval_nesting_path",
        fail_if_called,
        raising=False,
    )
    levels, anchors = _fixture("buy")
    anchor = anchors[0]
    anchor["analysis_state"] = anchor["state"] = "MORPHOLOGY_CONFIRMED"
    anchor["readiness"] = {"status": "MORPHOLOGY_CONFIRMED", "blocker": ""}
    anchor["interval_nesting"] = {
        "status": "NOT_REQUIRED",
        "ready_for_confirmation": False,
    }
    anchor.pop("locator_confirmation", None)
    anchor["event_revision"] = bsp_event_revision(anchor)

    event = _run(levels, [anchor])[0]

    assert event["bsp_code"] == "2B"
    assert event["anchor_first_event"]["analysis_state"] == "MORPHOLOGY_CONFIRMED"
    assert event["structure_evidence"]["first_return_ordinal"] == 1
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["confirmation_path"] == []
    assert event["readiness"]["status"] == "MORPHOLOGY_CONFIRMED"


def test_detects_mirrored_second_sell():
    levels, anchors = _fixture("sell")
    event = _run(levels, anchors)[0]
    assert event["bsp_code"] == "2S"
    assert event["side"] == "sell"
    assert event["event_price"] == 114.0
    assert event["invalidation"]["operator"] == ">"


def test_rejects_non_morphology_or_wrong_scope_first_anchor():
    from chan_bsp.events import bsp_event_revision

    levels, anchors = _fixture()
    anchors[0]["analysis_state"] = anchors[0]["state"] = "PREWATCH"
    anchors[0]["event_revision"] = bsp_event_revision(anchors[0])
    assert _run(levels, anchors) == []
    levels, anchors = _fixture()
    anchors[0]["scope"]["symbol"] = "EURUSD"
    assert _run(levels, anchors) == []


def test_rejects_forged_revision_or_unverified_anchor_snapshot():
    levels, anchors = _fixture()
    anchors[0]["event_revision"] = "sha256:forged"
    assert _run(levels, anchors) == []
    levels, anchors = _fixture()
    anchors[0]["as_of"]["verified"] = False
    from chan_bsp.events import bsp_event_revision
    anchors[0]["event_revision"] = bsp_event_revision(anchors[0])
    assert _run(levels, anchors) == []


def test_first_buy_return_must_hold_or_equal_first_extreme():
    cases = [
        (94.0, "above", True),
        (90.0, "equal", True),
        (89.0, "below", False),
    ]
    for return_low, relation, holds_first_extreme in cases:
        levels, anchor = _production_l1_fixture("buy")
        levels["L1"]["segments"][-1].update({"p2": 94.0, "low": return_low})

        events = _run(levels, [anchor], target_level="L1", as_of_root_l0_idx=8)
        if not holds_first_extreme:
            assert events == []
            continue
        event = events[0]

        assert event["structural_candidate"]["relative_to_first_extreme"] == relation
        assert event["quality"] == {
            "holds_first_extreme": True,
            "classification_effect": "hard_structural_validity_gate",
        }
        assert event["invalidation"]["price"] == return_low


def test_first_sell_return_must_hold_or_equal_first_extreme():
    cases = [
        (106.0, "below", True),
        (110.0, "equal", True),
        (111.0, "above", False),
    ]
    for return_high, relation, holds_first_extreme in cases:
        levels, anchor = _production_l1_fixture("sell")
        levels["L1"]["segments"][-1].update({"p2": 106.0, "high": return_high})

        events = _run(levels, [anchor], target_level="L1", as_of_root_l0_idx=8)
        if not holds_first_extreme:
            assert events == []
            continue
        event = events[0]

        assert event["structural_candidate"]["relative_to_first_extreme"] == relation
        assert event["quality"] == {
            "holds_first_extreme": True,
            "classification_effect": "hard_structural_validity_gate",
        }
        assert event["invalidation"]["price"] == return_high


def test_second_class_does_not_skip_an_intervening_wrong_direction_segment():
    levels, anchors = _fixture()
    levels["L2"]["segments"][-1].update({"dir": "UP", "direction": "up"})
    assert _run(levels, anchors) == []


def test_rejects_discontinuous_roots_and_blocks_future_snapshot():
    levels, anchors = _fixture()
    levels["L2"]["segments"][-1]["source_root_l0_segment_indices"] = [25, 27]
    assert _run(levels, anchors) == []

    levels, anchors = _fixture()
    levels["L2"]["segments"][-1]["source_root_l0_segment_indices"] = [25, 25, 26, 27]
    assert _run(levels, anchors) == []

    levels, anchors = _fixture()
    levels["L0"]["segments"].append(_segment(28, "up", 86, 87, [28]))
    event = _run(levels, anchors)[0]
    assert event["analysis_state"] == "BLOCKED_UNVERIFIED_SNAPSHOT"
    assert event["as_of"]["verified"] is False


def test_second_event_id_is_stable_across_target_local_renumbering():
    levels, anchors = _fixture()
    original = _run(levels, anchors)[0]
    shifted = deepcopy(levels)
    for row in shifted["L2"]["segments"]:
        row["idx"] += 100
    revised = _run(shifted, deepcopy(anchors), algorithm_revision="same-level-v2")[0]
    assert revised["event_id"] == original["event_id"]
    assert revised["event_revision"] != original["event_revision"]


def test_persisted_first_anchor_relocates_after_root_l0_window_renumbering():
    levels, anchors = _fixture()
    original = _run(levels, anchors)[0]
    shifted = deepcopy(levels)
    for payload in shifted.values():
        for row in payload["segments"]:
            row["source_root_l0_segment_indices"] = [
                root + 100 for root in row["source_root_l0_segment_indices"]
            ]
    for row in shifted["L0"]["segments"]:
        row["idx"] += 100
        row["source_level_local_indices"] = [row["idx"]]
    for row in shifted["L1"]["segments"]:
        if row.get("source_level") == "L0":
            row["source_level_local_indices"] = [idx + 100 for idx in row["source_level_local_indices"]]

    relocated = _run(shifted, deepcopy(anchors), as_of_root_l0_idx=127)[0]

    assert relocated["event_id"] == original["event_id"]
    assert relocated["critical_leg"]["root_l0_segment_indices"] == [125, 126, 127]

    from chan_bsp.events import bsp_event_revision

    prior_window_anchor = deepcopy(anchors[0])
    prior_window_anchor["critical_leg"]["root_l0_segment_indices"] = [119, 120, 121]
    prior_window_anchor["as_of"]["root_l0_idx"] = 127
    prior_window_anchor["as_of_root_l0_idx"] = 127
    prior_window_anchor["event_revision"] = bsp_event_revision(prior_window_anchor)
    relocated_back = _run(levels, [prior_window_anchor])[0]
    assert relocated_back["event_id"] == original["event_id"]


def test_second_and_third_class_may_coexist_on_the_same_completed_return():
    from chan_bsp.third_class import detect_third_class_events

    levels, anchors = _fixture("buy")
    levels['L2']['segments'][7].update(p2=110.0, high=110.0)
    levels['L2']['segments'][8].update(p1=110.0, p2=106.0, low=106.0, high=110.0)
    second = _run(levels, anchors)[0]
    centers = {"L2": [{
        "center_id": 99,
        "zd": 92.0,
        "zg": 100.0,
        "start_seg_idx": 5,
        "end_seg_idx": 7,
        "segment_indices": [5, 6, 7],
        "leave_seg_idx": 8,
    }]}
    third = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=27,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure-2",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2-2",
    )[0]

    assert second["bsp_code"] == "2B"
    assert third["bsp_code"] == "3B"
    assert second["critical_leg"]["root_l0_segment_indices"] == third["critical_leg"]["root_l0_segment_indices"]
    assert second["event_id"] != third["event_id"]
