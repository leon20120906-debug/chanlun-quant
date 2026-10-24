from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _segment(idx, direction, p1, p2, roots, *, t1, t2, children=None, source_level=None, is_sure=True):
    return {
        "idx": idx,
        "name": f"seg-{idx}",
        "dir": direction.upper(),
        "direction": direction,
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "t1": t1,
        "t2": t2,
        "is_sure": is_sure,
        "source_root_l0_segment_indices": list(roots),
        **(
            {
                "source_level": source_level,
                "source_level_local_indices": list(children),
            }
            if children is not None
            else {}
        ),
    }


def _third_buy_fixture():
    l2 = [
        _segment(1, "down", 110, 102, [1, 2, 3], t1="2026.01.01 09:00:00", t2="2026.01.01 09:10:00"),
        _segment(2, "up", 102, 108, [4, 5, 6], t1="2026.01.01 09:10:00", t2="2026.01.01 09:20:00"),
        _segment(3, "down", 108, 104, [7, 8, 9], t1="2026.01.01 09:20:00", t2="2026.01.01 09:30:00"),
        _segment(4, "up", 104, 120, [10, 11, 12], t1="2026.01.01 09:30:00", t2="2026.01.01 09:40:00"),
        _segment(5, "down", 120, 112, [13, 14, 15], t1="2026.01.01 09:40:00", t2="2026.01.01 09:50:00", children=[13, 14, 15], source_level="L1"),
    ]
    l1 = [
        _segment(13, "down", 120, 116, [13], t1="2026.01.01 09:40:00", t2="2026.01.01 09:43:00"),
        _segment(14, "up", 116, 118, [14], t1="2026.01.01 09:43:00", t2="2026.01.01 09:46:00"),
        _segment(15, "down", 118, 112, [15], t1="2026.01.01 09:46:00", t2="2026.01.01 09:50:00", children=[15], source_level="L0"),
    ]
    l0 = [
        _segment(idx, "down" if idx % 2 else "up", 120 - idx, 119 - idx, [idx], t1=f"2026.01.01 09:{idx:02d}:00", t2=f"2026.01.01 09:{idx + 1:02d}:00")
        for idx in range(1, 16)
    ]
    l0[11].update({"dir": "DOWN", "direction": "down"})
    center = {
        "center_id": 7,
        "zd": 104.0,
        "zg": 108.0,
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "segment_indices": [1, 2, 3],
        "leave_seg_idx": 4,
    }
    return {"L0": {"segments": l0}, "L1": {"segments": l1}, "L2": {"segments": l2}}, {"L2": [center]}


def test_detect_official_third_buy_candidate_and_build_nesting_scope():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    events = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )

    assert len(events) == 1
    event = events[0]
    assert event["bsp_type"] == "third_buy"
    assert event["bsp_code"] == "3B"
    assert event["side"] == "buy"
    assert event["state"] == "STRUCTURAL_CANDIDATE"
    assert event["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert event["trigger"]["status"] == "PENDING"
    assert event["actionability"]["status"] == "ANALYSIS_ONLY"
    assert event["event_revision"].startswith("sha256:")
    assert event["target_level"] == "L2"
    assert event["leave_leg"]["segment_idx"] == 4
    assert event['structural_candidate']['leave_leg'] == event['leave_leg']
    assert event["critical_leg"]["segment_idx"] == 5
    assert event["center"]["zg"] == 108.0
    assert event["invalidation"]["price"] == 108.0
    assert event["evidence"]["pullback_low"] == 112.0
    assert event["evidence"]["pullback_stays_outside_center"] is True
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["confirmation_path"] == []
    assert event["readiness"]["status"] == "MORPHOLOGY_CONFIRMED"
    assert event["structure_evidence"]["first_return_ordinal"] == 1
    assert event["semantic_mapping"]["status"] == "engineering_only"
    assert event["semantic_mapping"]["claims_original_text_equivalence"] is False
    assert event["semantic_mapping"]["interval_nesting_evidence"] == "engineering_positioning_evidence"
    assert all(
        "movement_proxy_qualification" in leg
        for leg in event["semantic_mapping"]["legs"]
    )


def test_third_buy_rejects_pullback_that_reenters_center():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    levels["L2"]["segments"][4]["p2"] = 107.0
    levels["L2"]["segments"][4]["low"] = 107.0
    events = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )

    assert events == []


def test_third_buy_accepts_boundary_touch_but_rejects_crossing_and_uses_whole_pullback_low():
    from chan_bsp.third_class import detect_third_class_events

    for low, expected_count in ((108.0, 1), (107.0, 0)):
        levels, centers = _third_buy_fixture()
        levels["L2"]["segments"][4]["p2"] = 112.0
        levels["L2"]["segments"][4]["low"] = low
        events = detect_third_class_events(
            symbol="XAUUSD",
            base_level="1M",
            target_level="L2",
            levels=levels,
            centers_by_level=centers,
            as_of_root_l0_idx=15,
            input_snapshot_mode="prefix_recomputed",
            structure_manifest_revision="sha256:structure",
            algorithm_revision="same-level-v1",
            level_revision="sha256:l2",
        )
        assert len(events) == expected_count


def test_third_buy_rejects_explicitly_unconfirmed_leave_or_pullback():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    levels["L2"]["segments"][3]["is_sure"] = False
    events = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )

    assert events == []


def test_third_buy_requires_leave_eligible_center_lifecycle() -> None:
    from chan_bsp.third_class import detect_third_class_events

    kwargs = {
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L2",
        "as_of_root_l0_idx": 15,
        "input_snapshot_mode": "prefix_recomputed",
        "structure_manifest_revision": "sha256:structure",
        "algorithm_revision": "same-level-v1",
        "level_revision": "sha256:l2",
    }
    for state in ("LIVE_TAIL_OPEN",):
        levels, centers = _third_buy_fixture()
        centers["L2"][0].update(
            {
                "lifecycle_state": state,
                "eligible_for_leave_based_bsp": False,
            }
        )
        assert detect_third_class_events(
            levels=levels,
            centers_by_level=centers,
            **kwargs,
        ) == []

    levels, centers = _third_buy_fixture()
    centers["L2"][0].update(
        {
            "lifecycle_state": "LEFT_INSIDE_PARENT",
            "eligible_for_leave_based_bsp": True,
        }
    )
    assert len(
        detect_third_class_events(levels=levels, centers_by_level=centers, **kwargs)
    ) == 1


def test_parent_boundary_center_accepts_continuous_confirmed_same_level_sequence() -> None:
    """A final upper-level cut does not hide a confirmed lower-level shape."""
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    assert levels["L2"]["segments"][3]["idx"] == centers["L2"][0]["leave_seg_idx"]
    assert levels["L2"]["segments"][3]["is_sure"] is True
    centers["L2"][0].update(
        {
            "lifecycle_state": "PARENT_BOUNDARY_NO_LEAVE",
            "eligible_for_leave_based_bsp": False,
            "leave_seg_idx": None,
        }
    )
    assert len(detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )) == 1


def test_third_buy_rejects_unspecified_completion_state():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    levels["L2"]["segments"][4].pop("is_sure")
    events = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )

    assert events == []


def test_third_buy_rejects_return_with_same_direction_as_departure():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    levels["L2"]["segments"][4].update({"dir": "UP", "direction": "up"})
    events = detect_third_class_events(
        symbol="XAUUSD", base_level="1M", target_level="L2",
        levels=levels, centers_by_level=centers, as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed", structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1", level_revision="sha256:l2",
    )
    assert events == []


def test_third_class_event_id_is_stable_when_local_indices_are_renumbered():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    kwargs = dict(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )
    original = detect_third_class_events(levels=levels, centers_by_level=centers, **kwargs)[0]

    shifted_levels = deepcopy(levels)
    shifted_centers = deepcopy(centers)
    for row in shifted_levels["L2"]["segments"]:
        row["idx"] += 100
        if row.get("source_level_local_indices"):
            row["source_level_local_indices"] = list(row["source_level_local_indices"])
    shifted_centers["L2"][0]["center_id"] = 107
    shifted_centers["L2"][0]["start_seg_idx"] += 100
    shifted_centers["L2"][0]["end_seg_idx"] += 100
    shifted_centers["L2"][0]["segment_indices"] = [idx + 100 for idx in shifted_centers["L2"][0]["segment_indices"]]
    shifted_centers["L2"][0]["leave_seg_idx"] += 100
    shifted = detect_third_class_events(levels=shifted_levels, centers_by_level=shifted_centers, **kwargs)[0]

    assert shifted["event_id"] == original["event_id"]
    revised = detect_third_class_events(
        levels=levels,
        centers_by_level=centers,
        **{**kwargs, "algorithm_revision": "same-level-v2"},
    )[0]
    assert revised["event_id"] == original["event_id"]
    assert revised["event_revision"] != original["event_revision"]


def test_detect_official_third_sell_candidate():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    for payload in levels.values():
        for row in payload['segments']:
            p1, p2 = 200 - row['p1'], 200 - row['p2']
            direction = 'up' if row['direction'] == 'down' else 'down'
            row.update(p1=p1, p2=p2, low=min(p1, p2), high=max(p1, p2), direction=direction, dir=direction.upper())
    centers["L2"][0].update({"zd": 92.0, "zg": 96.0})

    events = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )

    assert len(events) == 1
    assert events[0]["bsp_type"] == "third_sell"
    assert events[0]["side"] == "sell"
    assert events[0]["evidence"]["pullback_high"] == 88.0
    assert events[0]["invalidation"]["price"] == 92.0
    assert events[0]["invalidation"]["operator"] == ">"


def test_third_class_morphology_is_independent_of_nested_provenance():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    levels["L1"]["segments"][1]["source_root_l0_segment_indices"] = [999]
    event = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )[0]

    assert event["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["readiness"]["status"] == "MORPHOLOGY_CONFIRMED"
    assert event["trigger"]["status"] == "PENDING"


def test_third_class_candidate_rejects_snapshot_newer_than_as_of_cutoff():
    from chan_bsp.third_class import detect_third_class_events

    levels, centers = _third_buy_fixture()
    levels["L0"]["segments"].append(
        _segment(16, "up", 108, 109, [16], t1="2026.01.01 09:51:00", t2="2026.01.01 09:52:00")
    )
    event = detect_third_class_events(
        symbol="XAUUSD",
        base_level="1M",
        target_level="L2",
        levels=levels,
        centers_by_level=centers,
        as_of_root_l0_idx=15,
        input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure",
        algorithm_revision="same-level-v1",
        level_revision="sha256:l2",
    )[0]

    assert event["analysis_state"] == "BLOCKED_UNVERIFIED_SNAPSHOT"
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["interval_nesting"]["snapshot_as_of_verified"] is False
    assert event["as_of"]["verified"] is False
    assert event["readiness"]["status"] == "BLOCKED_UNVERIFIED_SNAPSHOT"


def test_third_buy_rejects_broken_departure_return_provenance():
    from chan_bsp.third_class import detect_third_class_events

    for patch in ({'source_root_l0_segment_indices': [12, 14, 15]},
                  {'t1': '2026.01.01 09:41:00'}, {'p1': 121.0}):
        levels, centers = _third_buy_fixture()
        levels['L2']['segments'][4].update(patch)
        assert detect_third_class_events(
            symbol='XAUUSD', base_level='1M', target_level='L2', levels=levels,
            centers_by_level=centers, as_of_root_l0_idx=15,
            input_snapshot_mode='prefix_recomputed', structure_manifest_revision='sha256:structure',
            algorithm_revision='same-level-v1', level_revision='sha256:l2',
        ) == []

