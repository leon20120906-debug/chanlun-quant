"""Replay saved A50 L0 prefixes through the production MT5 publisher."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from chan_recursive_engine import production_api as api


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "a50_l2_centers_jan2025.json"


@pytest.fixture(scope="module")
def market():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _publish(market, count, tmp_path):
    symbol = market["symbol"]
    bundle = api.build_authoritative_sidepath_outcome(
        market["segments"][:count], symbol=symbol, base_level=market["base_level"],
        force_full=True, output_scope=api.MT5_L2_OUTPUT_SCOPE,
    )["bundle"]
    validation = api.validate_l0_to_l4_sidepath_bundle(bundle)
    assert validation["passed"], validation["errors"]

    chart = tmp_path / "mt5"
    stub = f"{symbol}_KL_TYPE_K_1M"
    api.publish_official_sidepath_bundle(
        bundle, output_dir=tmp_path / "local", mt5_dir=chart, stub=stub, write_full=False,
    )
    errors, summary = api.validate_mt5_output_contract(chart, [stub])
    assert not errors, errors
    assert summary["complete_count"] == 1

    def read(suffix):
        return json.loads((chart / f"{stub}_{suffix}.json").read_text(encoding="utf-8"))

    main = next(row for row in read("L2")["preview_segments"] if row["name"] == "pending_L2")
    payload = read("L1_centers")
    assert read("generation")["center_level_revisions"]["L1"] == payload["revision"]
    assert bundle["mt5_combined_display"]["preview_centers"]["L1"] == payload["preview_centers"]
    center, = payload["preview_centers"]
    assert center["parent_direction"] == main["direction"]
    assert center["watch_only"] and center["is_sure"] is False
    assert center["eligible_for_leave_based_bsp"] is False

    children = {row["idx"]: row for row in bundle["watch_segments_by_level"]["L1"]}
    owner_start = children[center["parent_source_level_local_indices"][0]]
    assert owner_start["t1"].replace("-", ".") == main["t1"]
    fact, = [
        row for row in bundle["watch_centers_by_level"]["L1"]
        if row.get("parent_pending") and row["start_seg_idx"] == center["start_seg_idx"]
        and row["end_seg_idx"] == center["end_seg_idx"] and row.get("segment_count", 0) >= 3
    ]
    core = fact["core_segment_indices"]
    members = fact["segment_indices"]
    direction = main["direction"]
    assert len(core) == 3 and members[:3] == core
    assert [children[i]["direction"] for i in core] == (
        ["down", "up", "down"] if direction == "up" else ["up", "down", "up"]
    )
    assert all(children[i]["is_sure"] is True for i in members)
    assert center["start_time"] == children[core[0]]["t1"].replace("-", ".")
    assert center["end_time"] == children[members[-1]]["t2"].replace("-", ".")
    assert (center["zd"], center["zg"]) == (
        max(children[i]["low"] for i in core), min(children[i]["high"] for i in core),
    )
    return main, center, core, payload


def _identity(center):
    # Official and watch rows have separate IDs and lifecycle fields.
    keys = ("parent_direction", "start_time", "end_time", "zd", "zg", "dd", "gg",
            "start_seg_idx", "end_seg_idx", "segment_count")
    return tuple(center[k] for k in keys)


def test_a50_entry_and_three_confirmed_members_already_make_a_watch_box(market, tmp_path):
    main, center, core, displayed = _publish(market, 97, tmp_path)
    assert main["direction"] == "up"
    assert center["parent_source_level_local_indices"] == [10, 11, 12, 13]
    assert core == [11, 12, 13] and center["segment_count"] == 3
    assert (center["start_time"], center["zd"], center["zg"]) == (
        "2025.01.16 03:45:00", 12985, 13077,
    )
    assert all(row["start_time"] != center["start_time"] for row in displayed["centers"])


def test_a50_pullback_then_direction_change_republishes_both_centers(market, tmp_path):
    up, first, core, _ = _publish(market, 102, tmp_path)
    assert up["direction"] == "up" and core == [11, 12, 13]
    assert (first["start_time"], first["zd"], first["zg"]) == (
        "2025.01.16 03:45:00", 12985, 13080,
    )
    assert first["end_seg_idx"] == 13

    before, extended, core, old = _publish(market, 129, tmp_path)
    assert (before["direction"], before["t1"]) == (up["direction"], up["t1"])
    assert core == [11, 12, 13] and extended["start_time"] == first["start_time"]
    assert extended["end_seg_idx"] == 17 and extended["segment_count"] == 7
    assert not any(c["start_time"] == first["start_time"] for c in old["centers"])

    # One additional root changes the main parent. Reuse the publication
    # directory so a stale up watch rectangle would fail this test.
    down, new, core, switched = _publish(market, 130, tmp_path)
    assert down["direction"] == "down" and down["t1"] == "2025.01.20 16:47:00"
    assert core == [16, 17, 18] and new["end_seg_idx"] == 18
    assert (new["start_time"], new["zd"], new["zg"]) == (
        "2025.01.22 07:39:00", 12872, 12942,
    )
    assert switched["revision"] != old["revision"]
    assert [_identity(c) for c in switched["centers"]].count(_identity(first)) == 1

    _, _, _, later = _publish(market, 152, tmp_path)
    formal = [_identity(c) for c in later["centers"]]
    assert formal.count(_identity(first)) == formal.count(_identity(new)) == 1
    assert all(c["is_sure"] is True for c in later["centers"])
    assert all(c["start_time"] not in {first["start_time"], new["start_time"]}
               for c in later["preview_centers"])


def test_a50_same_down_parent_may_revise_the_observed_start(market, tmp_path):
    first, earlier, core, old = _publish(market, 42, tmp_path)
    assert (first["direction"], first["t1"]) == ("down", "2025.01.02 03:01:00")
    assert core == [2, 3, 4] and earlier["start_time"] == "2025.01.03 09:45:00"
    second, later, core, revised = _publish(market, 47, tmp_path)
    assert (second["direction"], second["t1"]) == (first["direction"], first["t1"])
    assert core == [4, 5, 6] and later["start_time"] == "2025.01.07 04:54:00"
    assert old["revision"] != revised["revision"]
