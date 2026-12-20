from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "rust_core" / "src", ROOT / "delivery" / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def _seg(idx: int, direction: str, p1: float, p2: float, roots: list[int], *, t1: str | None = None, t2: str | None = None, sure: bool = True) -> dict:
    return {
        "idx": idx,
        "name": f"seg-{idx}",
        "dir": direction.upper(),
        "direction": direction,
        "p1": float(p1),
        "p2": float(p2),
        "low": float(min(p1, p2)),
        "high": float(max(p1, p2)),
        "t1": t1 or f"2026-06-01 {9 + idx // 60:02d}:{idx % 60:02d}:00",
        "t2": t2 or f"2026-06-01 {9 + (idx + 1) // 60:02d}:{(idx + 1) % 60:02d}:00",
        "is_sure": sure,
        "source_root_l0_segment_indices": list(roots),
    }


def test_decision_1_nine_segment_center_oscillation_completes_and_upgrades():
    """Decision 1 (1选①): Same-center 9 confirmed members automatically complete and upgrade."""
    from chan_recursive_engine.pipeline.v26_tail_scope import use_cold_full_initialization
    from chan_recursive_engine.production_api import (
        build_official_sidepath_snapshot,
        prepare_official_same_level_bundle,
        validate_l0_to_l4_sidepath_bundle,
    )

    # Entry (1: 90->105) + 9-member center oscillating inside [98, 104] + tail
    pts = [
        (90.0, 105.0, "up"),    # 1: entry up to 105 (or core start)
        (105.0, 99.0, "down"),  # 2: m1
        (99.0, 104.0, "up"),    # 3: m2
        (104.0, 99.5, "down"),  # 4: m3 (core ZG=104, ZD=99.5)
        (99.5, 103.8, "up"),    # 5: m4
        (103.8, 99.8, "down"),  # 6: m5
        (99.8, 103.6, "up"),    # 7: m6
        (103.6, 100.0, "down"), # 8: m7
        (100.0, 106.0, "up"),   # 9: m8 (p2=106 directional high before m9!)
        (106.0, 101.0, "down"), # 10: m9 (crosses back into [99.5, 104] -> 9th member!)
        (101.0, 103.0, "up"),   # 11
        (103.0, 100.5, "down"), # 12
    ]
    rows = [_seg(i, d, p1, p2, [i]) for i, (p1, p2, d) in enumerate(pts, start=1)]
    with use_cold_full_initialization(enabled=True):
        raw = build_official_sidepath_snapshot(rows, symbol="TEST_9SEG", base_level="5M")
    bundle = prepare_official_same_level_bundle(raw)
    validation = validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"] is True, validation["errors"]
    l1_segs = bundle["levels"]["L1"]["segments"]
    assert len(l1_segs) >= 1
    assert l1_segs[0]["is_sure"] is True
    assert float(l1_segs[0]["p2"]) == 106.0


def test_lesson_24_zero_axis_pullback_and_consolidation_divergence_separation():
    """Lesson 24 zero-axis pullback + Lesson 15/29 1-center PZBC separated from 2-center 1B."""
    from chan_bsp.first_class import (
        detect_consolidation_divergence_events,
        detect_first_class_events,
    )
    from chan_bsp.macd import evaluate_center_zero_axis_pullback

    ok_pull = evaluate_center_zero_axis_pullback(
        {"dif_low": -4.0},
        [{"dif_high": -0.2, "dif_low": -2.0, "dea_high": -0.3, "dea_low": -1.8}],
        direction="down",
    )
    assert ok_pull["available"] is True and ok_pull["passed"] is True

    deep_underwater = evaluate_center_zero_axis_pullback(
        {"dif_low": -4.0},
        [{"dif_high": -3.2, "dif_low": -3.8, "dea_high": -3.3, "dea_low": -3.7}],
        direction="down",
    )
    assert deep_underwater["available"] is True and deep_underwater["passed"] is False

    # Build a 1-center consolidation walk: seg 1 (down 120->100), center [2,3,4] ([100..106]), seg 5 (down 105->94)
    l1 = [
        _seg(1, "down", 120.0, 100.0, [1, 2, 3]),
        _seg(2, "up", 100.0, 106.0, [4, 5, 6]),
        _seg(3, "down", 106.0, 101.0, [7, 8, 9]),
        _seg(4, "up", 101.0, 105.0, [10, 11, 12]),
        _seg(5, "down", 105.0, 94.0, [13, 14, 15]),
    ]
    l2 = [
        {
            **_seg(1, "down", 120.0, 94.0, list(range(1, 16)), t1=l1[0]["t1"], t2=l1[-1]["t2"]),
            "source_level": "L1",
            "source_level_local_indices": [1, 2, 3, 4, 5],
        }
    ]
    l0 = [_seg(i, "down" if i % 2 else "up", 130.0 - i, 129.0 - i, [i]) for i in range(1, 16)]
    center = {
        "center_id": 1,
        "parent_level": "L2",
        "parent_segment_idx": 1,
        "parent_direction": "down",
        "zd": 101.0,
        "zg": 105.0,
        "start_seg_idx": 2,
        "end_seg_idx": 4,
        "core_start_seg_idx": 2,
        "core_segment_indices": [2, 3, 4],
        "segment_indices": [2, 3, 4],
        "connector_global_indices": [],
        "leave_global_indices": [5],
        "leave_seg_idx": 5,
    }
    metrics = {
        "L1": {
            1: {
                "segment_idx": 1,
                "segment_t1": l1[0]["t1"],
                "segment_t2": l1[0]["t2"],
                "source_root_l0_segment_indices": [1, 2, 3],
                "macd_revision": "rev-1",
                "negative_area": 12.0,
                "dif_low": -3.0,
                "dea_low": -2.5,
                "bar_count": 20,
            },
            2: {
                "dif_high": 0.05,
                "dif_low": -1.5,
                "dea_high": 0.01,
                "dea_low": -1.2,
                "bar_count": 15,
            },
            5: {
                "segment_idx": 5,
                "segment_t1": l1[4]["t1"],
                "segment_t2": l1[4]["t2"],
                "source_root_l0_segment_indices": [13, 14, 15],
                "macd_revision": "rev-1",
                "negative_area": 4.0,
                "dif_low": -1.2,
                "dea_low": -1.0,
                "bar_count": 18,
            },
        }
    }
    levels = {"L0": {"segments": l0}, "L1": {"segments": l1}, "L2": {"segments": l2}}
    centers = {"L1": {"centers": [center]}}
    common = dict(
        symbol="SH.600000",
        base_level="5M",
        target_level="L1",
        levels=levels,
        centers_by_level=centers,
        macd_metrics_by_level=metrics,
        as_of_root_l0_idx=15,
        input_snapshot_mode="current_live_snapshot",
        structure_manifest_revision="m1",
        algorithm_revision="a1",
        level_revision="l1",
        macd_revision="rev-1",
        require_stable_parent_scope=True,
    )
    # 1-center consolidation NEVER emits a trend 1B
    assert detect_first_class_events(**common) == []
    # Instead it emits an explicit PZBC_B with formal_bsp=False
    pzbc = detect_consolidation_divergence_events(**common)
    assert len(pzbc) == 1
    assert pzbc[0]["bsp_code"] == "PZBC_B"
    assert pzbc[0]["formal_bsp"] is False


def test_decision_2_strict_non_contact_3b_3s_across_detectors():
    """Decision 2 (2选①): Exact touch low == ZG / high == ZD is rejected as returning to center."""
    from chan_bsp.third_class import detect_third_class_events

    l1 = [
        _seg(1, "down", 110.0, 100.0, [1, 2, 3]),
        _seg(2, "up", 100.0, 108.0, [4, 5, 6]),
        _seg(3, "down", 108.0, 102.0, [7, 8, 9]),
        _seg(4, "up", 102.0, 118.0, [10, 11, 12]),
        _seg(5, "down", 118.0, 108.0, [13, 14, 15]),  # exact touch == zg (108.0)
    ]
    l0 = [_seg(i, "down" if i % 2 else "up", 120.0 - i, 119.0 - i, [i]) for i in range(1, 16)]
    center = {
        "center_id": 1,
        "zd": 102.0,
        "zg": 108.0,
        "start_seg_idx": 1,
        "end_seg_idx": 3,
        "segment_indices": [1, 2, 3],
        "leave_seg_idx": 4,
    }
    kwargs = dict(
        symbol="SH.600000",
        base_level="5M",
        target_level="L1",
        centers_by_level={"L1": [center]},
        as_of_root_l0_idx=15,
        input_snapshot_mode="current_live_snapshot",
        structure_manifest_revision="m1",
        algorithm_revision="a1",
        level_revision="l1",
    )
    assert detect_third_class_events(levels={"L0": {"segments": l0}, "L1": {"segments": l1}}, **kwargs) == []

    l1_strict = deepcopy(l1)
    l1_strict[4].update({"p2": 108.05, "low": 108.05})
    accepted = detect_third_class_events(levels={"L0": {"segments": l0}, "L1": {"segments": l1_strict}}, **kwargs)
    assert len(accepted) == 1
    assert accepted[0]["bsp_code"] == "3B"
    assert accepted[0]["invalidation"]["operator"] == "<="


def test_lesson_21_sub_anchor_2b_and_lesson_53_second_third_merge():
    """Lesson 21 sub-anchor 2B (with internal L0 divergence) + Lesson 53 二三买合一 (2B+3B)."""
    from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision, source_fingerprint
    from chan_bsp.second_class import detect_second_class_events
    from chan_bsp.triggering import trigger_confirmed_bsp_event

    l0 = [
        _seg(1, "down", 106.0, 96.0, [1], t1="2026-06-01 09:30:00", t2="2026-06-01 09:35:00"),
        _seg(2, "up", 96.0, 98.0, [2], t1="2026-06-01 09:35:00", t2="2026-06-01 09:40:00"),
        _seg(3, "down", 98.0, 95.0, [3], t1="2026-06-01 09:40:00", t2="2026-06-01 09:45:00"),
        _seg(4, "up", 95.0, 102.0, [4], t1="2026-06-01 09:45:00", t2="2026-06-01 09:50:00"),
        _seg(5, "down", 102.0, 100.0, [5], t1="2026-06-01 09:50:00", t2="2026-06-01 09:55:00"),
        _seg(6, "up", 100.0, 105.0, [6], t1="2026-06-01 09:55:00", t2="2026-06-01 10:00:00"),
        # Return leg [7, 8, 9]: pierces 95.0 slightly down to 94.2 (overshoot 0.8 <= 0.382 * 10 = 3.82)
        _seg(7, "down", 105.0, 95.5, [7], t1="2026-06-01 10:00:00", t2="2026-06-01 10:05:00"),
        _seg(8, "up", 95.5, 97.5, [8], t1="2026-06-01 10:05:00", t2="2026-06-01 10:10:00"),
        _seg(9, "down", 97.5, 94.2, [9], t1="2026-06-01 10:10:00", t2="2026-06-01 10:15:00"),
    ]
    l1 = [
        _seg(1, "down", 106.0, 95.0, [1, 2, 3], t1=l0[0]["t1"], t2=l0[2]["t2"]),
        _seg(2, "up", 95.0, 105.0, [4, 5, 6], t1=l0[3]["t1"], t2=l0[5]["t2"]),
        _seg(3, "down", 105.0, 94.2, [7, 8, 9], t1=l0[6]["t1"], t2=l0[8]["t2"]),
    ]
    anchor_fp = source_fingerprint(l0[:3])
    anchor = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": "bsp_first_anchor_test",
        "event_revision": "",
        "scope": {"symbol": "SH.600000", "base_level": "5M"},
        "symbol": "SH.600000",
        "base_level": "5M",
        "target_level": "L1",
        "bsp_family": "first",
        "bsp_code": "1B",
        "side": "buy",
        "analysis_state": "MORPHOLOGY_CONFIRMED",
        "state": "MORPHOLOGY_CONFIRMED",
        "critical_leg": {"segment_idx": 1, "direction": "down", "root_l0_segment_indices": [1, 2, 3], "source_fingerprint": anchor_fp},
        "structural_candidate": {"first_extreme": 95.0},
        "as_of": {"root_l0_idx": 3, "snapshot_mode": "current_live_snapshot", "verified": True},
        "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
    }
    anchor["event_revision"] = bsp_event_revision(anchor)

    # Without internal L0 divergence, sub-anchor break 94.2 < 95.0 is rejected
    assert (
        detect_second_class_events(
            symbol="SH.600000",
            base_level="5M",
            target_level="L1",
            levels={"L0": {"segments": l0}, "L1": {"segments": l1}},
            first_class_events=[anchor],
            as_of_root_l0_idx=9,
            input_snapshot_mode="current_live_snapshot",
            structure_manifest_revision="m1",
            algorithm_revision="a1",
            level_revision="l1",
        )
        == []
    )

    # With verified internal L0 MACD divergence (seg 9 < seg 7), Lesson 21 double-bottom 2B is rescued!
    l0_metrics = {
        "L0": {
            7: {
                "segment_idx": 7,
                "segment_t1": l0[6]["t1"],
                "segment_t2": l0[6]["t2"],
                "source_root_l0_segment_indices": [7],
                "macd_revision": "m-rev",
                "negative_area": 10.0,
                "macd_negative_peak_abs": 3.0,
                "dif_low": -2.5,
                "dea_low": -2.0,
                "bar_count": 12,
            },
            9: {
                "segment_idx": 9,
                "segment_t1": l0[8]["t1"],
                "segment_t2": l0[8]["t2"],
                "source_root_l0_segment_indices": [9],
                "macd_revision": "m-rev",
                "negative_area": 3.0,
                "macd_negative_peak_abs": 1.2,
                "dif_low": -1.0,
                "dea_low": -0.8,
                "bar_count": 10,
            },
        }
    }
    rescued = detect_second_class_events(
        symbol="SH.600000",
        base_level="5M",
        target_level="L1",
        levels={"L0": {"segments": l0}, "L1": {"segments": l1}},
        first_class_events=[anchor],
        as_of_root_l0_idx=9,
        input_snapshot_mode="current_live_snapshot",
        structure_manifest_revision="m1",
        algorithm_revision="a1",
        level_revision="l1",
        macd_metrics_by_level=l0_metrics,
    )
    assert len(rescued) == 1
    assert rescued[0]["quality"]["sub_anchor_l0_divergence_verified"] is True

    # Lesson 53 二三买合一 (2B+3B): departure breaks above center ZG=101 and pullback stays > ZG (101.5 > 101.0)
    l0_merge = deepcopy(l0)
    l0_merge[6].update({"p2": 102.0, "low": 102.0})
    l0_merge[7].update({"p1": 102.0, "p2": 103.0, "low": 102.0, "high": 103.0})
    l0_merge[8].update({"p1": 103.0, "p2": 101.5, "low": 101.5, "high": 103.0})
    l1_merge = deepcopy(l1)
    l1_merge[2].update({"p2": 101.5, "low": 101.5})
    preceding_center = {"center_id": 9, "end_seg_idx": 0, "zd": 98.0, "zg": 101.0}
    merged = detect_second_class_events(
        symbol="SH.600000",
        base_level="5M",
        target_level="L1",
        levels={"L0": {"segments": l0_merge}, "L1": {"segments": l1_merge}},
        centers_by_level={"L1": [preceding_center]},
        first_class_events=[anchor],
        as_of_root_l0_idx=9,
        input_snapshot_mode="current_live_snapshot",
        structure_manifest_revision="m1",
        algorithm_revision="a1",
        level_revision="l1",
    )
    assert len(merged) == 1
    assert merged[0]["second_third_merge"]["merged"] is True
    assert merged[0]["second_third_merge"]["merged_bsp_code"] == "2B+3B"

    ready_merge = deepcopy(merged[0])
    ready_merge["analysis_state"] = ready_merge["state"] = "NESTING_CONFIRMED"
    ready_merge["locator_confirmation"] = {"status": "CONFIRMED", "is_current_snapshot_tail": True, "confirmation_id": "loc_merge"}
    triggered = trigger_confirmed_bsp_event(
        event=ready_merge,
        levels={"L0": {"segments": l0_merge}, "L1": {"segments": l1_merge}},
        as_of_root_l0_idx=9,
        decision_revision="dec-1",
        max_context_level="L1",
    )
    assert triggered["analysis_state"] == "TRIGGERED"
    assert triggered["trigger"]["score_breakdown"]["setup_quality_adjustment"] == 10


def test_decision_3_single_l1_level_config_and_stroke_interval_nesting():
    """Decision 3 (3选①): Production configs target L1 and promoter attaches L1->L0->stroke nesting."""
    from a_share_scanner import workbench
    from chan_bsp.promoter import _build_stroke_interval_nesting

    wb_cfg = workbench.load_workbench_config()
    assert wb_cfg["recommendation_level"] == "L1"
    daily_cfg = json.loads((ROOT / "rust_core" / "config" / "a_share_daily_scanner.json").read_text(encoding="utf-8"))
    assert daily_cfg["recommendation_level"] == "L1"

    terminal_leg = _seg(9, "down", 103.0, 101.5, [9], t1="2026-06-01 10:10:00", t2="2026-06-01 10:15:00")
    terminal_source = {
        "schema_version": 1,
        "segments": [
            {
                "idx": 9,
                "t1": "2026-06-01 10:10:00",
                "t2": "2026-06-01 10:15:00",
                "p1": 103.0,
                "p2": 101.5,
                "constituent_stroke_indices": [1, 2, 3],
            }
        ],
        "strokes": [
            {"idx": 1, "direction": "down", "t1": "2026-06-01 10:10:00", "t2": "2026-06-01 10:12:00", "p1": 103.0, "p2": 102.0},
            {"idx": 2, "direction": "up", "t1": "2026-06-01 10:12:00", "t2": "2026-06-01 10:13:00", "p1": 102.0, "p2": 102.6},
            {"idx": 3, "direction": "down", "t1": "2026-06-01 10:13:00", "t2": "2026-06-01 10:15:00", "p1": 102.6, "p2": 101.5},
        ],
        "fractals": [{"time": "2026-06-01 10:15:00", "is_sure": True}],
    }
    nesting = _build_stroke_interval_nesting(
        terminal_leg=terminal_leg,
        terminal_source=terminal_source,
        side="buy",
    )
    assert nesting["available"] is True
    assert nesting["nesting_chain"] == "L1->L0->stroke"
    assert nesting["stroke_count"] == 3
    assert nesting["terminal_stroke_matches_expected"] is True
    assert nesting["terminal_stroke_extreme_break"] is True
    assert nesting["endpoint_fractal_confirmed"] is True


def test_causal_observer_outbox_integrates_with_l1_daily_candidates(tmp_path: Path):
    """Causal 2B verified by online outbox passes extract_daily_candidates with zero lookahead."""
    from a_share_scanner import scanner
    from a_share_scanner.causal import CausalObserver

    obs = CausalObserver(
        symbol="SH.600000",
        base_level="5M",
        state_root=tmp_path,
        strategy={"engine": "sidepath_same_level", "v": "v66"},
        enabled=True,
    )
    assert obs.capability == "enabled"

    # Construct a verified outbox entry using the observer's own strategy_fingerprint
    fp = obs.strategy_fp
    provenance = {
        "schema_version": "a_share_causal_observer_v1",
        "confirmed_source": "online_outbox_only",
        "strategy_fingerprint": fp,
    }
    ev_2b = {
        "event_id": "bsp_v66_2b_live",
        "event_revision": "sha256:rev2b",
        "bsp_code": "2B",
        "bsp_family": "second",
        "side": "buy",
        "target_level": "L1",
        "analysis_lane": "current_growth",
        "analysis_state": "TRIGGERED",
        "state": "TRIGGERED",
        "formal_bsp": True,
        "event_time": "2026-06-01 14:55:00",
        "event_price": 10.25,
        "readiness": {"status": "NESTING_CONFIRMED"},
        "trigger": {"status": "TRIGGERED", "triggered_at": "2026-06-01 14:55:00"},
        "freshness": {"fresh": True, "age_minutes": 5},
        "actionability": {"status": "LOCAL_AUDIT_ONLY"},
        "strategy_fingerprint": fp,
        "online_provenance": provenance,
    }
    gate_eval = obs.gate.evaluate(outbox=[ev_2b])
    assert gate_eval["passed"] is True and gate_eval["publishable"] is True

    candidates = scanner.extract_daily_candidates(
        event_bundle={
            "events": [ev_2b],
            "causal_observer": {
                "schema_version": "a_share_causal_observer_v1",
                "capability": "enabled",
                "gate": gate_eval,
                "outbox": [dict(ev_2b)],
            },
        },
        symbol="sh.600000",
        name="浦发银行",
        market_data_date="2026-06-01",
    )
    assert len(candidates) == 1
    assert candidates[0]["bsp_code"] == "2B"
    assert candidates[0]["target_level"] == "L1"
    assert candidates[0]["formal_bsp"] is True

