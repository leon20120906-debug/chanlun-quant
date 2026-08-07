from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _segment(idx, direction, p1, p2, roots, *, children=None, source_level=None):
    return {
        "idx": idx, "name": f"seg-{idx}", "direction": direction, "dir": direction.upper(),
        "p1": p1, "p2": p2, "low": min(p1, p2), "high": max(p1, p2), "is_sure": True,
        "t1": f"2026.01.01 09:{idx:02d}:00", "t2": f"2026.01.01 09:{idx + 1:02d}:00",
        "source_root_l0_segment_indices": list(roots),
        **({"source_level": source_level, "source_level_local_indices": list(children)} if children is not None else {}),
    }


def _fixture(side="buy"):
    directions = ["down", "up", "down", "up", "down", "up"] if side == "buy" else ["up", "down", "up", "down", "up", "down"]
    l0 = [_segment(idx, directions[idx - 1], 100 + idx, 99 + idx, [idx]) for idx in range(1, 7)]
    if side == "sell":
        for row in l0:
            row["p2"] = row["p1"] + 1
            row["low"], row["high"] = min(row["p1"], row["p2"]), max(row["p1"], row["p2"])
    l1 = [_segment(1, "down" if side == "buy" else "up", 110, 95 if side == "buy" else 125, [1, 2, 3, 4, 5], children=[1, 2, 3, 4, 5], source_level="L0")]
    l1[0].update({"t1": l0[0]["t1"], "t2": l0[4]["t2"]})
    from chan_bsp.events import source_fingerprint
    critical_fp = source_fingerprint(l0[:5])
    event = {
        "schema_version": "chan_bsp_event_v1", "event_id": "bsp-test", "event_revision": "sha256:old",
        "scope": {"symbol": "XAUUSD", "base_level": "1M"}, "target_level": "L1",
        "bsp_family": "first", "bsp_code": "1B" if side == "buy" else "1S", "side": side,
        "state": "STRUCTURAL_CANDIDATE", "analysis_state": "STRUCTURAL_CANDIDATE",
        "critical_leg": {"segment_idx": 1, "source_fingerprint": critical_fp, "root_l0_segment_indices": [1, 2, 3, 4, 5]},
        "trigger": {"status": "PENDING"}, "delivery": {"status": "PENDING"}, "revisions": {},
    }
    if side == "buy":
        metrics = {3: {"negative_area": 10, "macd_negative_peak_abs": 4, "dif_low": -5, "dea_low": -4, "bar_count": 8}, 5: {"negative_area": 4, "macd_negative_peak_abs": 2, "dif_low": -2, "dea_low": -1, "bar_count": 7}}
    else:
        metrics = {3: {"positive_area": 10, "macd_positive_peak": 4, "dif_high": 5, "dea_high": 4, "bar_count": 8}, 5: {"positive_area": 4, "macd_positive_peak": 2, "dif_high": 2, "dea_high": 1, "bar_count": 7}}
    for idx, metric in metrics.items():
        row = l0[idx - 1]
        metric.update({
            "segment_idx": idx, "segment_t1": row["t1"], "segment_t2": row["t2"],
            "source_root_l0_segment_indices": list(row["source_root_l0_segment_indices"]),
            "macd_revision": "sha256:macd-l0",
        })
    return {"L0": {"segments": l0}, "L1": {"segments": l1}}, event, {"L0": metrics}


def _run(levels, event, metrics):
    from chan_bsp.promoter import promote_with_locator_confirmation
    return promote_with_locator_confirmation(event=event, levels=levels, macd_metrics_by_level=metrics, as_of_root_l0_idx=6, input_snapshot_mode="prefix_recomputed", locator_revision="locator-v1")


def test_promotes_buy_candidate_from_internal_l0_divergence():
    levels, event, metrics = _fixture("buy")
    promoted = _run(levels, event, metrics)
    assert promoted["analysis_state"] == "NESTING_CONFIRMED"
    assert promoted["locator_confirmation"]["status"] == "CONFIRMED"
    assert promoted["locator_confirmation"]["previous_leg_segment_idx"] == 3
    assert promoted["locator_confirmation"]["terminal_leg_segment_idx"] == 5
    assert promoted["locator_confirmation"]["external_reversal_required"] is False
    assert "reversal_segment_idx" not in promoted["locator_confirmation"]
    assert promoted["trigger"]["status"] == "PENDING"
    assert promoted["actionability"]["status"] == "HISTORICAL_ANCHOR_ONLY"
    assert promoted["detected_at"] == levels["L0"]["segments"][-2]["t2"]
    assert promoted["evidence_complete_at_root_l0_idx"] == 5


def test_current_second_class_uses_the_same_interval_nesting_promoter():
    levels, event, metrics = _fixture("buy")
    event["bsp_family"] = "second"
    event["bsp_code"] = "2B"

    promoted = _run(levels, event, metrics)

    assert promoted["analysis_state"] == "NESTING_CONFIRMED"
    assert promoted["interval_nesting"]["status"] == "ready_for_confirmation"
    assert promoted["locator_confirmation"]["status"] == "CONFIRMED"
    assert promoted["readiness"]["status"] == "NESTING_CONFIRMED"


def test_l1_locator_confirms_from_internal_l0_divergence_without_future_reversal():
    """The L0 confirmation window is the BSP's critical L1 leg, not its future."""
    from chan_bsp.promoter import promote_with_locator_confirmation

    levels, event, metrics = _fixture("buy")
    critical_l1_roots = list(event["critical_leg"]["root_l0_segment_indices"])
    levels["L0"]["segments"] = levels["L0"]["segments"][:5]

    promoted = promote_with_locator_confirmation(
        event=event,
        levels=levels,
        macd_metrics_by_level=metrics,
        as_of_root_l0_idx=5,
        input_snapshot_mode="prefix_recomputed",
        locator_revision="locator-v1",
    )

    assert promoted["analysis_state"] == "NESTING_CONFIRMED"
    assert promoted["locator_confirmation"]["status"] == "CONFIRMED"
    assert promoted["locator_confirmation"]["confirmation_scope"] == "critical_l1_internal_l0_divergence"
    assert promoted["locator_confirmation"]["critical_parent_root_l0_indices"] == critical_l1_roots
    assert promoted["locator_confirmation"]["external_reversal_required"] is False
    assert "reversal_segment_idx" not in promoted["locator_confirmation"]
    assert promoted["detected_at"] == levels["L0"]["segments"][-1]["t2"]
    assert promoted["evidence_complete_at_root_l0_idx"] == 5


def test_promotes_mirrored_sell_candidate():
    levels, event, metrics = _fixture("sell")
    promoted = _run(levels, event, metrics)
    assert promoted["analysis_state"] == "NESTING_CONFIRMED"
    assert promoted["side"] == "sell"


def test_promotes_committed_official_l0_input_without_explicit_is_sure():
    levels, event, metrics = _fixture("buy")
    for row in levels["L0"]["segments"]:
        row["is_sure"] = None
        row["source_level"] = "L0_input"
    promoted = _run(levels, event, metrics)
    assert promoted["analysis_state"] == "NESTING_CONFIRMED"
    assert promoted["locator_confirmation"]["status"] == "CONFIRMED"


def test_does_not_promote_without_strict_internal_macd_divergence():
    levels, event, metrics = _fixture()
    metrics["L0"][5]["negative_area"] = 12
    pending = _run(levels, event, metrics)
    assert pending["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert pending["locator_confirmation"]["status"] == "PENDING"
    assert pending["readiness"]["status"] == "WAIT_L0_CONFIRM"


def test_future_l0_direction_does_not_change_internal_confirmation():
    levels, event, metrics = _fixture()
    levels["L0"]["segments"][-1].update({"direction": "down", "dir": "DOWN"})
    promoted = _run(levels, event, metrics)
    assert promoted["analysis_state"] == "NESTING_CONFIRMED"
    assert promoted["locator_confirmation"]["critical_parent_root_l0_indices"] == [1, 2, 3, 4, 5]


def test_does_not_promote_on_incomplete_parent_child_provenance():
    levels, event, metrics = _fixture()
    levels["L0"]["segments"][3]["source_root_l0_segment_indices"] = [999]
    blocked = _run(levels, event, metrics)
    assert blocked["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert blocked["locator_confirmation"]["status"] == "BLOCKED"
    assert blocked["readiness"]["status"] == "BLOCKED"


def test_confirmation_id_is_stable_but_event_revision_changes_with_evidence():
    levels, event, metrics = _fixture()
    first = _run(levels, event, metrics)
    second = _run(deepcopy(levels), deepcopy(event), deepcopy(metrics))
    assert first["locator_confirmation"]["confirmation_id"] == second["locator_confirmation"]["confirmation_id"]
    assert first["event_revision"] == second["event_revision"]


def test_future_l0_extension_does_not_rewrite_internal_confirmation_identity():
    from chan_bsp.promoter import promote_with_locator_confirmation

    levels, event, metrics = _fixture()
    first = _run(levels, event, metrics)
    levels["L0"]["segments"].extend([
        _segment(7, "down", 106, 105, [7]),
        _segment(8, "up", 105, 106, [8]),
    ])
    extended = promote_with_locator_confirmation(
        event=event,
        levels=levels,
        macd_metrics_by_level=metrics,
        as_of_root_l0_idx=8,
        input_snapshot_mode="current_live_snapshot",
        locator_revision="locator-v1",
    )

    assert extended["locator_confirmation"]["confirmation_id"] == first["locator_confirmation"]["confirmation_id"]
    assert extended["locator_confirmation"]["evidence_complete_at_root_l0_idx"] == 5
    assert extended["locator_confirmation"]["is_current_snapshot_tail"] is False
    assert extended["actionability"]["status"] == "HISTORICAL_ANCHOR_ONLY"


def test_current_live_snapshot_keeps_historical_locator_only_as_an_anchor():
    from chan_bsp.promoter import promote_with_locator_confirmation

    levels, event, metrics = _fixture()
    levels["L0"]["segments"].append(_segment(7, "down", 106, 105, [7]))
    result = promote_with_locator_confirmation(
        event=event,
        levels=levels,
        macd_metrics_by_level=metrics,
        as_of_root_l0_idx=7,
        input_snapshot_mode="current_live_snapshot",
        locator_revision="locator-v1",
    )

    assert result["analysis_state"] == "NESTING_CONFIRMED"
    assert result["locator_confirmation"]["status"] == "CONFIRMED"
    assert result["locator_confirmation"]["is_current_snapshot_tail"] is False
    assert result["actionability"]["status"] == "HISTORICAL_ANCHOR_ONLY"
    assert result["detected_at"] == levels["L0"]["segments"][4]["t2"]
    assert result["observed_at"] == levels["L0"]["segments"][6]["t2"]


def test_multilevel_interval_nesting_requires_divergence_at_every_child_level():
    from chan_bsp.events import source_fingerprint
    from chan_bsp.promoter import promote_with_locator_confirmation

    levels, event, metrics = _fixture("buy")
    l0 = levels["L0"]["segments"]
    levels["L1"]["segments"] = [
        _segment(1, "down", 110, 104, [1], children=[1], source_level="L0"),
        _segment(2, "up", 104, 108, [2], children=[2], source_level="L0"),
        _segment(3, "down", 108, 95, [3, 4, 5], children=[3, 4, 5], source_level="L0"),
    ]
    levels["L1"]["segments"][0].update({"t1": l0[0]["t1"], "t2": l0[0]["t2"]})
    levels["L1"]["segments"][1].update({"t1": l0[1]["t1"], "t2": l0[1]["t2"]})
    levels["L1"]["segments"][2].update({"t1": l0[2]["t1"], "t2": l0[4]["t2"]})
    levels["L2"] = {"segments": [
        _segment(1, "down", 110, 95, [1, 2, 3, 4, 5], children=[1, 2, 3], source_level="L1")
    ]}
    levels["L2"]["segments"][0].update({"t1": l0[0]["t1"], "t2": l0[4]["t2"]})
    event["target_level"] = "L2"
    event["critical_leg"] = {
        "segment_idx": 1,
        "source_fingerprint": source_fingerprint(l0[:5]),
        "root_l0_segment_indices": [1, 2, 3, 4, 5],
    }

    missing_l1 = promote_with_locator_confirmation(
        event=event, levels=levels, macd_metrics_by_level=metrics,
        as_of_root_l0_idx=6, input_snapshot_mode="prefix_recomputed",
        locator_revision="locator-v1",
    )
    assert missing_l1["analysis_state"] == "STRUCTURAL_CANDIDATE"
    assert missing_l1["locator_confirmation"]["reason"] == "nested_divergence_not_confirmed_at_L1"

    l1_metrics = {
        1: {"negative_area": 10, "macd_negative_peak_abs": 4, "dif_low": -5, "dea_low": -4, "bar_count": 8},
        3: {"negative_area": 4, "macd_negative_peak_abs": 2, "dif_low": -2, "dea_low": -1, "bar_count": 7},
    }
    for idx, metric in l1_metrics.items():
        row = levels["L1"]["segments"][idx - 1]
        metric.update({
            "segment_idx": idx,
            "segment_t1": row["t1"],
            "segment_t2": row["t2"],
            "source_root_l0_segment_indices": list(row["source_root_l0_segment_indices"]),
            "macd_revision": "sha256:macd-l1",
        })
    confirmed = promote_with_locator_confirmation(
        event=event, levels=levels, macd_metrics_by_level={**metrics, "L1": l1_metrics},
        as_of_root_l0_idx=6, input_snapshot_mode="prefix_recomputed",
        locator_revision="locator-v1",
    )
    assert confirmed["analysis_state"] == "NESTING_CONFIRMED"
    assert [item["level"] for item in confirmed["locator_confirmation"]["nested_divergence_evidence"]] == ["L1", "L0"]
