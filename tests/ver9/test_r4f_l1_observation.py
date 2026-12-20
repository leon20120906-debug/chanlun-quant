"""V71 common L1 boxes are revocable display observations."""
from copy import deepcopy

import pytest

from chan_recursive_engine._release import R4F_ENABLED, R4F_RULE
from chan_recursive_engine.pipeline.r4f.l1_watch import observe_pending_l1
from chan_recursive_engine.pipeline.same_level_delivery import _rescan_centers_within_official_boundary_pending_parent
from chan_bsp.live_generator import generate_live_bsp_snapshot

pytestmark = pytest.mark.skipif(not R4F_ENABLED, reason="Requires the CHAN_MT5_R4F production profile")


def _case():
    prices = [15, 19, 17, 27.258, 24.852, 26.006, 24.948, 26.781, 22.419,
              24.447, 22.676, 24.111, 21.705, 23.315, 22.351, 22.79, 21.346, 23.806]
    clocks = [1, 2, 8, 8, 8, 9, 10, 11, 12, 13, 13, 14, 14, 15, 15, 16, 17]
    rows = []
    for i, (a, b) in enumerate(zip(prices, prices[1:]), 1):
        direction = "up" if a < b else "down"
        rows.append(dict(idx=i, name=f"L1.{i-1}", p1=a, p2=b, low=min(a, b), high=max(a, b),
                         t1=f"2026-01-01 00:{i-1:02d}:00", t2=f"2026-01-01 00:{i:02d}:00",
                         direction=direction, dir=direction.upper(), is_sure=True, source_level="L0",
                         seen_root=clocks[i-1], confirmation_l0_seg_idx=clocks[i-1],
                         source_level_local_indices=[i], source_root_l0_segment_indices=[i]))
    rows[14].update(low=21.997, high=22.813)
    unit = dict(final_unit_id=1, unit_type="boundary_pending", direction="down",
                boundary_pending_side="suffix", forming_kind="raw_pending",
                segment_indices=list(range(4, 18)), r4f_tail_status="waiting")
    edge = dict(hi=3, at=8, independent=True, direction="up")
    return dict(base_level="L1", rule_version=R4F_RULE, segments=rows,
                rules=dict(engine=R4F_RULE, endpoint_policy="legacy_compatible"),
                r4f=dict(status="complete", tail_status="waiting", read=17, frozen=3),
                final_units=[dict(unit_type="walk", r4f_edge=edge), unit])


def _observe(payload):
    note = {}
    boxes = _rescan_centers_within_official_boundary_pending_parent(
        source_level="L1", parent_level="L2", source_segments=payload["segments"],
        final_parent_segments=[{"idx": 1}], level_payload=payload, center_id_offset=0,
        l1_observation=note,
    )
    return boxes, note


def test_upgrade_retains_only_the_independent_common_box_and_never_grants_a_signal():
    payload = _case()
    saved = deepcopy(payload)
    boxes, note = _observe(payload)
    assert saved == payload
    assert note["path_count"] == 3 and note["disputed_count"] == 2
    box, = boxes
    assert box["segment_indices"] == [5, 6, 7]
    assert (box["zd"], box["zg"]) == (24.948, 26.006)
    assert box["watch_only"] and not box["is_sure"] and not box["eligible_for_leave_based_bsp"]
    assert not box["has_in_parent_leave"] and not box["leave_global_indices"]
    rows = payload["segments"]
    start = rows[3]["t1"]
    parent = dict(idx=1, t1=rows[0]["t1"], t2=start, p1=15, p2=27.258, direction="up", is_sure=True)
    pending = dict(idx=2, t1=start, t2=rows[-2]["t2"], p1=27.258, p2=21.346, direction="down",
                   is_sure=False, source_start_segment_idx=4)
    bundle = dict(levels={"L1": dict(segments=rows, r4f_center_observation=note),
                          "L2": dict(segments=[parent], preview_segments=[pending])},
                  watch_centers_by_level={"L1": boxes})
    snap = generate_live_bsp_snapshot(bundle=bundle, klines=[dict(time=rows[-1]["t2"], close=23.806)])
    l1 = snap["dimension_1_trend_state"]["l1"]
    assert l1["center_observation"]["boxes"][0]["start_seg_idx"] == 5
    assert l1["active_centers"] == [] and l1["reference_center"] is None
    assert not snap["expectation_first_anchors"]
    assert snap["dimension_2_bsp_expectation"]["primary"]["bsp_type"] == "WAIT"
    assert snap["dimension_3_interval_nesting"]["final_stage"] == "WAIT_STRUCTURE"


def test_no_partial_clock_or_mismatched_source_can_restore_a_box():
    payload = _case()
    rows = payload["segments"]
    for row in rows[7:]:
        row["confirmation_l0_seg_idx"] = row["seen_root"] = 17
    assert _observe(payload)[0] == []
    payload = _case()
    by_idx = {r["idx"]: dict(r) for r in payload["segments"]}
    by_idx[6]["low"] -= .01
    ids = payload["final_units"][-1]["segment_indices"]
    assert observe_pending_l1(payload, ids, by_idx, 2, {}) == []
    payload["segments"][-1]["is_sure"] = False
    # The existing, confirmed 13-row prefix still has two ordinary boxes.
    boxes, note = _observe(payload)
    assert not note and len(boxes) == 2
    assert all(c["watch_reason"] != "r4f_common_watch_only" and c["end_seg_idx"] < 17 for c in boxes)
