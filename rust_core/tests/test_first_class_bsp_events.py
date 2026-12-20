from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _segment(idx, direction, p1, p2, roots, *, children=None, source_level=None, sure=True):
    return {
        "idx": idx, "name": f"seg-{idx}", "dir": direction.upper(), "direction": direction,
        "p1": p1, "p2": p2, "low": min(p1, p2), "high": max(p1, p2),
        "t1": f"2026.01.01 09:{idx:02d}:00", "t2": f"2026.01.01 09:{idx + 1:02d}:00",
        "is_sure": sure, "source_root_l0_segment_indices": list(roots),
        **({"source_level": source_level, "source_level_local_indices": list(children)} if children is not None else {}),
    }


def _bind_metrics(levels, metrics, revision="sha256:macd"):
    by_idx = {row["idx"]: row for row in levels["L2"]["segments"]}
    for idx, metric in metrics["L2"].items():
        row = by_idx[idx]
        metric.update({
            "segment_idx": idx, "segment_t1": row["t1"], "segment_t2": row["t2"],
            "source_root_l0_segment_indices": list(row["source_root_l0_segment_indices"]),
            "macd_revision": revision,
            "macd_interval_source_complete": True,
            "macd_interval_line_values_complete": True,
        })
    return metrics


def _center_metrics(*indices):
    return {
        idx: {"dif_low": -0.2, "dif_high": 0.2, "dea_low": -0.1, "dea_high": 0.1, "bar_count": 1}
        for idx in indices
    }


def _downtrend_fixture():
    l2 = [
        _segment(1, "down", 118, 110, [1, 2, 3]),
        _segment(2, "up", 110, 116, [4, 5, 6]),
        _segment(3, "down", 116, 96, [7, 8, 9]),
        _segment(4, "up", 96, 102, [10, 11, 12]),
        _segment(5, "down", 102, 92, [13, 14, 15]),
        _segment(6, "up", 92, 100, [16, 17, 18]),
        _segment(7, "down", 100, 85, [19, 20, 21], children=[19, 20, 21], source_level="L1"),
        _segment(8, "up", 85, 88, [22, 23, 24]),
    ]
    l1 = [
        _segment(19, "down", 100, 92, [19]),
        _segment(20, "up", 92, 95, [20]),
        _segment(21, "down", 95, 85, [21], children=[21], source_level="L0"),
    ]
    l0 = [
        _segment(idx, "down" if idx % 2 else "up", 130 - idx, 129 - idx, [idx])
        for idx in range(1, 25)
    ]
    l0[20].update({"dir": "DOWN", "direction": "down"})
    centers = [
        {"center_id": 1, "parent_trend_id": 5, "parent_direction": "down", "zd": 110.0, "zg": 115.0, "start_seg_idx": 1, "end_seg_idx": 3, "core_start_seg_idx": 1, "core_segment_indices": [1, 2, 3], "segment_indices": [1, 2, 3], "leave_seg_idx": 4},
        {"center_id": 2, "parent_trend_id": 5, "parent_direction": "down", "zd": 90.0, "zg": 100.0, "start_seg_idx": 4, "end_seg_idx": 6, "core_start_seg_idx": 4, "core_segment_indices": [4, 5, 6], "segment_indices": [4, 5, 6], "leave_seg_idx": 7},
    ]
    metrics = {
        "L2": {
            **_center_metrics(4, 5, 6),
            3: {"negative_area": 10.0, "macd_negative_peak_abs": 4.0, "dif_low": -5.0, "dea_low": -4.0, "bar_count": 30},
            7: {"negative_area": 4.0, "macd_negative_peak_abs": 2.0, "dif_low": -2.0, "dea_low": -1.5, "bar_count": 24},
        }
    }
    levels = {"L0": {"segments": l0}, "L1": {"segments": l1}, "L2": {"segments": l2}}
    return levels, {"L2": centers}, _bind_metrics(levels, metrics)


def _run(levels, centers, metrics, **overrides):
    from chan_bsp.first_class import detect_first_class_events

    kwargs = dict(
        symbol="xauusd", base_level="1m", target_level="L2", levels=levels,
        centers_by_level=centers, macd_metrics_by_level=metrics,
        as_of_root_l0_idx=24, input_snapshot_mode="prefix_recomputed",
        structure_manifest_revision="sha256:structure", algorithm_revision="same-level-v1",
        level_revision="sha256:l2", snapshot_revision="sha256:snapshot",
        macd_revision="sha256:macd",
    )
    kwargs.update(overrides)
    return detect_first_class_events(**kwargs)


def test_detects_strict_first_buy_from_two_center_downtrend():
    levels, centers, metrics = _downtrend_fixture()
    event = _run(levels, centers, metrics)[0]

    assert event["bsp_code"] == "1B"
    assert event["side"] == "buy"
    assert event["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert event["structural_candidate"]["entry_leg"]["segment_idx"] == 3
    assert event["critical_leg"]["segment_idx"] == 7
    assert event["evidence"]["price_extreme_break"] is True
    assert event["evidence"]["strict_macd_divergence"] is True
    assert event["trigger"]["status"] == "PENDING"
    assert event["actionability"]["status"] == "ANALYSIS_ONLY"
    assert event["confirmation_path"] == []
    assert all(
        "movement_proxy_qualification" in leg
        for leg in event["semantic_mapping"]["legs"]
    )
    # Proxy qualification is read-only until human entity-mapping acceptance;
    # a failed proxy audit must not delete or promote the formal event.
    assert event["semantic_mapping"]["target_legs_all_official_proxy_qualified"] is False
    assert event["event_id"].startswith("bsp_")


def test_first_class_morphology_detection_does_not_evaluate_interval_nesting(
    monkeypatch,
):
    from chan_bsp import first_class

    def fail_if_called(**_kwargs):
        raise AssertionError("morphology detection must not evaluate interval nesting")

    monkeypatch.setattr(
        first_class,
        "build_terminal_interval_nesting_path",
        fail_if_called,
        raising=False,
    )
    levels, centers, metrics = _downtrend_fixture()

    event = _run(levels, centers, metrics)[0]

    assert event["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert event["structure_evidence"]["status"] == "MORPHOLOGY_CONFIRMED"
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["confirmation_path"] == []
    assert event["readiness"]["status"] == "MORPHOLOGY_CONFIRMED"


def test_first_class_compares_complete_connecting_leg_when_centers_are_separated():
    """A trend may contain a complete connecting walk between two centers.

    The comparable pre-terminal leg is the same-direction leg immediately
    before the current center core.  It does not have to be the previous
    center's final member.
    """
    levels, centers, _ = _downtrend_fixture()
    levels["L2"]["segments"].append(
        _segment(9, "down", 88, 70, [25, 26, 27])
    )
    levels["L0"]["segments"].extend(
        [
            _segment(25, "down", 88, 80, [25]),
            _segment(26, "up", 80, 84, [26]),
            _segment(27, "down", 84, 70, [27]),
        ]
    )
    centers["L2"][1].update(
        {
            "zd": 70.0,
            "zg": 100.0,
            "start_seg_idx": 6,
            "end_seg_idx": 8,
            "core_start_seg_idx": 6,
            "core_segment_indices": [6, 7, 8],
            "segment_indices": [6, 7, 8],
            "leave_seg_idx": 9,
        }
    )
    metrics = {
        "L2": {
            **_center_metrics(6, 7, 8),
            5: {
                "negative_area": 10.0,
                "macd_negative_peak_abs": 4.0,
                "dif_low": -5.0,
                "dea_low": -4.0,
                "bar_count": 30,
            },
            9: {
                "negative_area": 4.0,
                "macd_negative_peak_abs": 2.0,
                "dif_low": -2.0,
                "dea_low": -1.5,
                "bar_count": 24,
            },
        }
    }
    _bind_metrics(levels, metrics)

    event = _run(
        levels,
        centers,
        metrics,
        as_of_root_l0_idx=27,
    )[0]

    assert centers["L2"][0]["end_seg_idx"] == 3
    assert event["structural_candidate"]["entry_leg"]["segment_idx"] == 5
    assert event["critical_leg"]["segment_idx"] == 9
    assert event["evidence"]["strict_macd_divergence"] is True


def test_production_first_class_rejects_legacy_rolling_parent_scope():
    levels, centers, metrics = _downtrend_fixture()

    assert _run(
        levels,
        centers,
        metrics,
        require_stable_parent_scope=True,
    ) == []


def test_detects_mirrored_first_sell_from_two_center_uptrend():
    levels, centers, _ = _downtrend_fixture()
    for level_payload in levels.values():
        for row in level_payload["segments"]:
            p1, p2 = 200 - float(row["p1"]), 200 - float(row["p2"])
            row.update({
                "p1": p1, "p2": p2, "low": min(p1, p2), "high": max(p1, p2),
                "direction": "up" if row["direction"] == "down" else "down",
                "dir": "UP" if row["direction"] == "down" else "DOWN",
            })
    for center in centers["L2"]:
        old_zd, old_zg = center["zd"], center["zg"]
        center.update({"zd": 200 - old_zg, "zg": 200 - old_zd})
        center["parent_direction"] = "up"
    metrics = {"L2": {
        **_center_metrics(4, 5, 6),
        3: {"positive_area": 10.0, "macd_positive_peak": 4.0, "dif_high": 5.0, "dea_high": 4.0, "bar_count": 30},
        7: {"positive_area": 4.0, "macd_positive_peak": 2.0, "dif_high": 2.0, "dea_high": 1.5, "bar_count": 24},
    }}
    _bind_metrics(levels, metrics)

    event = _run(levels, centers, metrics)[0]
    assert event["bsp_code"] == "1S"
    assert event["side"] == "sell"
    assert event["critical_leg"]["segment_idx"] == 7
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["readiness"]["status"] == "MORPHOLOGY_CONFIRMED"


def test_rejects_one_center_or_overlapping_centers():
    levels, centers, metrics = _downtrend_fixture()
    assert _run(levels, {"L2": centers["L2"][:1]}, metrics) == []
    centers["L2"][1].update({"zd": 112.0, "zg": 114.0})
    assert _run(levels, centers, metrics) == []


def test_consolidation_divergence_cannot_masquerade_as_formal_trend_first_class():
    """Strict price/MACD divergence alone cannot promote overlapping centers."""
    levels, centers, metrics = _downtrend_fixture()
    assert _run(levels, centers, metrics)
    centers["L2"][1].update(
        {
            # The two official centers now overlap, so the parent structure is
            # consolidation rather than a two-center directional trend.
            "zd": 112.0,
            "zg": 114.0,
        }
    )
    # The fixture still has a new low and strict MACD divergence.  Those
    # strength facts must not replace the missing trend definition.
    assert _run(levels, centers, metrics) == []


def test_rejects_live_tail_center_as_completed_first_class_component():
    levels, centers, metrics = _downtrend_fixture()
    centers["L2"][1].update(
        {
            "lifecycle_state": "LIVE_TAIL_OPEN",
            "is_live_tail": True,
        }
    )
    assert _run(levels, centers, metrics) == []


def test_rejects_without_new_extreme_or_strict_macd_divergence():
    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"][6].update({"p2": 98, "low": 98})
    assert _run(levels, centers, metrics) == []

    levels, centers, metrics = _downtrend_fixture()
    metrics["L2"][7]["negative_area"] = 12.0
    assert _run(levels, centers, metrics) == []


def test_rejects_wrong_comparison_leg_direction_and_unconfirmed_exit():
    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"][2].update({"dir": "UP", "direction": "up"})
    assert _run(levels, centers, metrics) == []

    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"][6]["is_sure"] = False
    assert _run(levels, centers, metrics) == []


def test_rejects_unconfirmed_center_member_or_noncontiguous_comparison_binding():
    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"][4]["is_sure"] = False
    assert _run(levels, centers, metrics) == []

    levels, centers, metrics = _downtrend_fixture()
    centers["L2"][1]["core_start_seg_idx"] = 5
    assert _run(levels, centers, metrics) == []


def test_first_class_price_extreme_uses_whole_leg_not_only_p2():
    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"][6].update({"p2": 98.0, "low": 84.0})

    event = _run(levels, centers, metrics)[0]

    assert event["event_price"] == 84.0
    assert event["evidence"]["current_price_extreme"] == 84.0


def test_first_class_event_time_is_structure_time_not_later_observation_cutoff():
    levels, centers, metrics = _downtrend_fixture()
    levels["L0"]["segments"][-1]["t2"] = "2026.01.01 10:30:00"

    event = _run(levels, centers, metrics)[0]

    assert event["event_time"] == event["structure_time"]
    assert event["observed_at"] == "2026.01.01 10:30:00"
    assert event["event_time"] != event["observed_at"]


def test_first_buy_morphology_ignores_nested_provenance_but_blocks_future_snapshot():
    levels, centers, metrics = _downtrend_fixture()
    levels["L1"]["segments"][1]["source_root_l0_segment_indices"] = [999]
    event = _run(levels, centers, metrics)[0]
    assert event["interval_nesting"]["status"] == "NOT_EVALUATED"
    assert event["readiness"]["status"] == "MORPHOLOGY_CONFIRMED"

    levels, centers, metrics = _downtrend_fixture()
    levels["L0"]["segments"].append(_segment(25, "up", 85, 86, [25]))
    event = _run(levels, centers, metrics)[0]
    assert event["analysis_state"] == "BLOCKED_UNVERIFIED_SNAPSHOT"
    assert event["as_of"]["verified"] is False


def test_first_event_id_survives_local_renumber_and_algorithm_revision():
    levels, centers, metrics = _downtrend_fixture()
    original = _run(levels, centers, metrics)[0]
    shifted_levels, shifted_centers, shifted_metrics = deepcopy(levels), deepcopy(centers), deepcopy(metrics)
    for row in shifted_levels["L2"]["segments"]:
        old = row["idx"]
        row["idx"] += 100
        if old in shifted_metrics["L2"]:
            shifted_metrics["L2"][old + 100] = shifted_metrics["L2"].pop(old)
            shifted_metrics["L2"][old + 100]["segment_idx"] = old + 100
    for center in shifted_centers["L2"]:
        center["start_seg_idx"] += 100; center["end_seg_idx"] += 100; center["leave_seg_idx"] += 100; center["core_start_seg_idx"] += 100
        center["core_segment_indices"] = [x + 100 for x in center["core_segment_indices"]]
        center["segment_indices"] = [x + 100 for x in center["segment_indices"]]
    shifted = _run(shifted_levels, shifted_centers, shifted_metrics)[0]
    revised = _run(levels, centers, metrics, algorithm_revision="same-level-v2")[0]
    assert shifted["event_id"] == original["event_id"] == revised["event_id"]
    assert revised["event_revision"] != original["event_revision"]


def test_live_detector_only_evaluates_terminal_center_pair_per_parent_trend():
    levels, centers, metrics = _downtrend_fixture()
    levels["L2"]["segments"].extend([
        _segment(9, "down", 88, 78, [25, 26, 27]),
        _segment(10, "up", 78, 82, [28, 29, 30]),
        _segment(11, "down", 82, 70, [31, 32, 33]),
    ])
    centers["L2"].append({
        "center_id": 3, "parent_trend_id": 5, "parent_direction": "down",
        "zd": 70.0, "zg": 80.0, "start_seg_idx": 8, "end_seg_idx": 10,
        "core_start_seg_idx": 8, "core_segment_indices": [8, 9, 10],
        "segment_indices": [8, 9, 10], "leave_seg_idx": 11,
    })
    # The old 1-2 pair is no longer the live terminal pair and must not leak
    # through merely because it had historical divergence evidence.
    assert _run(levels, centers, metrics) == []


def test_first_class_binds_same_final_parent_by_provenance_not_rolling_parent_trend_id():
    levels, centers, metrics = _downtrend_fixture()
    levels["L3"] = {
        "segments": [
            _segment(
                40,
                "down",
                118,
                85,
                list(range(1, 25)),
                children=list(range(1, 9)),
                source_level="L2",
            )
        ]
    }
    for center in centers["L2"]:
        center.update(
            {
                "parent_level": "L3",
                "parent_segment_idx": 40,
                "parent_segment_name": "L3.40",
            }
        )
    # Rolling rescans may renumber parent_trend_id.  The immutable final parent
    # provenance remains the same and must be the binding authority.
    centers["L2"][0]["parent_trend_id"] = 100
    centers["L2"][1]["parent_trend_id"] = 101

    event = _run(levels, centers, metrics)[0]

    assert event["bsp_code"] == "1B"
    assert event["structural_candidate"]["parent_scope"]["binding"] == "final_parent_provenance"
