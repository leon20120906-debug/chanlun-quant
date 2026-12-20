"""Display-only current parent observations; exercise the real V71 selector."""
from copy import deepcopy

import pytest

from chan_recursive_engine._release import R4F_ENABLED
from chan_recursive_engine.pipeline.r4f.production import level_entry
from mt5_sync_support import forming_centers as display

pytestmark = pytest.mark.skipif(not R4F_ENABLED, reason="Requires the MT5 V71 R4F profile")


def _entry(level, prices):
    rows = []
    for i, (a, b) in enumerate(zip(prices, prices[1:]), 1):
        direction = "up" if b > a else "down"
        rows.append(dict(idx=i, name=f"L{level}.{i-1}", p1=a, p2=b, low=min(a, b), high=max(a, b),
                         t1=f"2026-01-01 00:{i-1:02d}:00", t2=f"2026-01-01 00:{i:02d}:00",
                         direction=direction, dir=direction.upper(), is_sure=True,
                         source_level=f"L{level-1}" if level else "L0_input",
                         seen_root=i, confirmation_l0_seg_idx=i,
                         source_level_local_indices=[i], source_root_l0_segment_indices=[i]))
    return level_entry(rows, level, "TEST", metadata={"test": True})


@pytest.mark.parametrize("level", [0, 1, 2])
@pytest.mark.parametrize("sign", [1, -1])
def test_one_entry_three_real_members_no_duplicate_no_mutation(level, sign):
    prices = [sign * p for p in (100, 130, 110, 120, 114)]
    entry = _entry(level, prices)
    original = deepcopy(entry)
    box, = display._boxes(entry, level, [])
    assert (box["start_seg_idx"], box["end_seg_idx"]) == (2, 4)
    assert (box["zd"], box["zg"]) == ((114, 120) if sign > 0 else (-120, -114))
    assert box["watch_only"] and not box["is_sure"] and not box["eligible_for_leave_based_bsp"]
    assert box["start_time"].endswith("00:01:00") and box["end_time"].endswith("00:04:00")
    assert display._boxes(entry, level, [box]) == []
    assert display._boxes(entry, level, [dict(start_seg_idx=3, end_seg_idx=5)]) == []
    assert entry == original


def test_insufficient_members_and_ninth_are_not_promoted():
    assert not display._boxes(_entry(1, [100, 130, 110, 120]), 1, [])
    assert not display._boxes(_entry(1, [100, 120, 110, 130, 125]), 1, [])
    assert not display._boxes(_entry(1, [100, 130, 110, 120, 114, 119, 111, 123, 105, 116, 111]), 1, [])


def test_changed_evidence_and_unknown_clock_rejected():
    entry = _entry(1, [100, 130, 110, 120, 114])
    entry["payload"]["segments"][-1]["seen_root"] += 1
    with pytest.raises(RuntimeError, match="invalid_parent_clock"):
        display._boxes(entry, 1, [])
    entry = _entry(2, [100, 130, 110, 120, 114])
    entry["payload"]["segments"][1]["low"] -= 1
    with pytest.raises(RuntimeError, match="source_revision"):
        display._boxes(entry, 2, [])


def test_wrong_generation_or_altered_input_fails_closed(tmp_path):
    f = tmp_path / "display.json"
    f.write_bytes(b"{}")
    receipt = dict(generation="right", required_files=[
        dict(scope="mt5", name=f.name, generation="wrong", size=2, sha256="bad")])
    with pytest.raises(ValueError, match="unbound_source"):
        display._bound(f, receipt, "mt5")
    receipt["required_files"][0]["generation"] = "right"
    with pytest.raises(ValueError, match="source_changed"):
        display._bound(f, receipt, "mt5")
