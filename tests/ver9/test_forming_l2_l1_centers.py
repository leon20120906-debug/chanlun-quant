"""L1 centers inside one live L2 parent, including the right side of its extreme."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from chan_recursive_engine import production_api as api
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
from chan_recursive_engine.pipeline.same_level_delivery import (
    _mt5_center_payload,
    _rescan_centers_within_official_boundary_pending_parent,
    _watch_center,
)


def _rows(prices):
    return [
        {
            "idx": i, "p1": left, "p2": right, "low": min(left, right),
            "high": max(left, right), "direction": "up" if right > left else "down",
            "t1": f"2026-11-30 00:{i - 1:02d}:00", "t2": f"2026-11-30 00:{i:02d}:00",
            "is_sure": True, "source_root_l0_segment_indices": [100 + i],
        }
        for i, (left, right) in enumerate(zip(prices, prices[1:]), 1)
    ]


def _watch(rows, *, scope=None, side="suffix", formed_end=None, kind="boundary_pending"):
    ids = scope if scope is not None else [r["idx"] for r in rows]
    direction = next(r["direction"] for r in rows if r["idx"] == ids[0])
    unit = {
        "final_unit_id": 7, "unit_type": kind, "direction": direction,
        "boundary_pending_side": side, "segment_indices": ids,
        "forming_kind": "raw_pending",
    }
    if formed_end is not None:
        unit.update(forming_kind="formed_live", formed_live_structure_evidence={
            "range": [ids[0], formed_end], "hard_structure_gate": "pass",
        })
    return [
        _watch_center(c, reason="official_boundary_pending_parent")
        for c in _rescan_centers_within_official_boundary_pending_parent(
            source_level="L1", parent_level="L2", source_segments=rows,
            final_parent_segments=[], center_id_offset=0,
            level_payload={"rule_version": RULE_VERSION, "rules": {"endpoint_policy": "legacy_compatible"},
                           "final_units": [unit]},
        )
    ]


@pytest.mark.parametrize("sign", [1, -1], ids=["up", "down"])
def test_three_confirmed_members_after_extreme_suffice_and_extend_in_pairs(sign):
    rows = _rows([sign * p for p in (100, 125, 112, 121, 115, 119, 107)])
    assert not _watch(rows[:3])  # Entry and only two core members.
    expected_core = (115.0, 121.0) if sign == 1 else (-121.0, -115.0)
    for length, member_count in [(4, 3), (5, 3), (6, 5)]:
        observation, = _watch(rows[:length])
        assert observation["core_segment_indices"] == [2, 3, 4]
        assert observation["segment_indices"] == list(range(2, 2 + member_count))
        assert (observation["zd"], observation["zg"]) == expected_core
        members = rows[1:1 + member_count]
        assert (observation["dd"], observation["gg"]) == (
            min(r["low"] for r in members), max(r["high"] for r in members),
        )
        assert observation["watch_only"] and observation["is_live_tail"]
        assert not observation["is_sure"] and not observation["eligible_for_leave_based_bsp"]
        assert observation["parent_pending_unit_id"] == 7
        chart = _mt5_center_payload(
            [], preview_centers=[observation], level="L1", symbol="TEST", base_level="1M",
            level_segments=[], watch_level_segments=rows, generated_at=rows[length-1]["t2"],
        )
        assert chart["centers"] == []
        rectangle, = chart["preview_centers"]
        assert rectangle["start_time"] == members[0]["t1"].replace("-", ".")
        assert rectangle["end_time"] == members[-1]["t2"].replace("-", ".")


def test_actual_member_envelopes_supply_core_and_confirmed_prefix_stops_at_first_gap():
    rows = _rows([100, 125, 112, 121, 115, 119, 107])
    rows[3]["low"] = 114
    rows[3]["high"] = 124
    rows[4]["is_sure"] = False
    center, = _watch(rows)
    assert center["segment_indices"] == [2, 3, 4]
    assert (center["zd"], center["zg"]) == (114, 121)
    rows[3]["is_sure"] = False
    assert _watch(rows) == []


def test_zero_centers_nine_member_upgrade_and_parent_boundaries():
    no_overlap = _rows([100, 120, 110, 130, 125])
    assert _watch(no_overlap) == []
    crowded = _rows([100, 120, 105, 116, 108, 115, 107, 114, 106, 113, 105])
    assert len(_watch(crowded[:8])[0]["segment_indices"]) == 7
    assert _watch(crowded) == []
    rows = _rows([100, 125, 112, 121, 115, 119, 107])
    assert _watch(rows, side="prefix") == []
    assert _watch(rows, kind="walk") == []
    assert _watch(rows, scope=[2, 3, 4]) == []
    assert _watch(rows, scope=[1, 2, 4, 5]) == []


def test_formed_parent_keeps_its_selected_core_and_adds_a_separate_later_core():
    rows = _rows([100, 110, 104, 109, 105, 120, 111, 118, 113, 116])
    centers = _watch(rows, formed_end=5)
    assert [c["core_segment_indices"] for c in centers] == [[2, 3, 4], [6, 7, 8]]
    assert [c["segment_indices"] for c in centers] == [[2, 3, 4], [6, 7, 8]]
    # This new pair tries to absorb the qualified shape's leave. The qualified
    # portion already has selected roles, so the pair cannot overwrite them.
    contested = _rows([100, 110, 104, 109, 105, 115, 107])
    retained, = _watch(contested, formed_end=5)
    assert retained["segment_indices"] == [2, 3, 4]
    assert retained["leave_seg_idx"] == 5


def test_explicit_zero_center_formed_range_can_be_followed_by_a_new_center():
    crossing = _rows([100, 110, 104, 121, 109])
    first, = _watch(crossing, formed_end=3)
    assert first["core_segment_indices"] == [2, 3, 4]
    rows = _rows([100, 110, 104, 124, 112, 122, 114])
    center, = _watch(rows, formed_end=3)
    assert center["core_segment_indices"] == [4, 5, 6]
    assert _watch(rows, formed_end=99) == []


def test_real_frontier_publishes_then_removes_the_observation(tmp_path):
    fixture = Path(__file__).resolve().parents[2] / "delivery/tests/fixtures/ver9_xauusd_l0.json"
    source = json.loads(fixture.read_text(encoding="utf-8"))["segments"]
    stub = "XAUUSD_KL_TYPE_K_1M"
    chart_dir = tmp_path / "chart"
    revisions = []
    for length, expected in [(42, [(2, 6)]), (46, [])]:
        bundle = api.build_authoritative_sidepath_outcome(
            source[:length], symbol="XAUUSD", base_level="1M", force_full=True,
            output_scope=api.MT5_L2_OUTPUT_SCOPE,
        )["bundle"]
        validation = api.validate_l0_to_l4_sidepath_bundle(bundle)
        assert validation["passed"], validation["errors"]
        assert bundle["mt5_segments_by_level"]["L2"]["preview_segments"]
        assert bundle["centers_by_level"]["L1"] == []
        api.publish_official_sidepath_bundle(
            bundle, output_dir=tmp_path / "local", mt5_dir=chart_dir, stub=stub, write_full=False,
        )
        payload = json.loads((chart_dir / f"{stub}_L1_centers.json").read_text(encoding="utf-8"))
        assert payload["centers"] == []
        assert [(c["start_seg_idx"], c["end_seg_idx"]) for c in payload["preview_centers"]] == expected
        assert bundle["mt5_combined_display"]["preview_centers"]["L1"] == payload["preview_centers"]
        if expected:
            rect, = payload["preview_centers"]
            assert (rect["zd"], rect["zg"]) == (2649.64, 2650.83)
        revisions.append(payload["revision"])
        generation = json.loads((chart_dir / f"{stub}_generation.json").read_text(encoding="utf-8"))
        assert generation["center_level_revisions"]["L1"] == payload["revision"]
        errors, summary = api.validate_mt5_output_contract(chart_dir, [stub])
        assert not errors and summary["complete_count"] == 1
    assert revisions[0] != revisions[1]


def test_same_observed_core_is_published_once_when_its_l2_is_confirmed():
    fixture = Path(__file__).resolve().parents[2] / "delivery/tests/fixtures/ver9_xauusd_l0.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))["segments"][700:]
    identity = ("2025.03.14 07:03:00", "2025.03.17 19:40:00", 2980.71, 2993.76)
    for n, official in [(38, False), (140, True)]:
        bundle = api.build_authoritative_sidepath_outcome(
            rows[:n], symbol="XAUUSD", base_level="1M", force_full=True,
            output_scope=api.MT5_L2_OUTPUT_SCOPE,
        )["bundle"]
        validation = api.validate_l0_to_l4_sidepath_bundle(bundle)
        assert validation["passed"], validation["errors"]
        payload = bundle["mt5_centers_by_level"]["L1"]
        for group, expected in [("centers", int(official)), ("preview_centers", int(not official))]:
            matches = [r for r in payload[group]
                       if (r["start_time"], r["end_time"], r["zd"], r["zg"]) == identity]
            assert len(matches) == expected
            assert all(r["is_sure"] is official for r in matches)
