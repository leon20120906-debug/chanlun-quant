from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from chan_recursive_engine import production_api
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.fixed_core_member_continuity import (
    FAILED_BREAKOUT_RETURN_PAIR,
    fixed_core_pair_facts,
)
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level
from chan_recursive_engine.pipeline.l0_whole_priority import classify_l0_whole_priority
from chan_recursive_engine.pipeline.same_level_sidepath_contracts import validate_l0_to_l4_sidepath_bundle


CHANNEL = "formal_center_member_overlap_bridge_completion"


@pytest.fixture(autouse=True)
def _rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")


def _case(name: str) -> list[dict]:
    path = Path(__file__).parent / "fixtures/v65_failed_breakout_return_cases.json"
    return deepcopy(json.loads(path.read_text(encoding="utf-8"))["cases"][name]["segments"])


def _entry(rows: list[dict], symbol: str = "GENERIC_V65") -> dict:
    return _classify_recursive_level(rows, symbol=symbol, level_name="L1")


def _assert_a50(entry: dict, *, shift: int = 0, mirrored: bool = False) -> None:
    units = entry["payload"]["final_units"]
    assert [(u["start_seg_idx"], u["end_seg_idx"], u["completion_state"]) for u in units] == [
        (152 + shift, 160 + shift, "complete"),
        (161 + shift, 163 + shift, "complete"),
        (164 + shift, 166 + shift, "forming"),
    ]
    first = units[0]
    witness = first["completion_confirmation_witness"]
    assert witness["confirmation_channel"] == CHANNEL
    assert first["completion_confirming_seg_idx"] == 163 + shift
    bridge = witness["formal_center_member_overlap_bridge"]
    assert bridge["strict_whole_core_crossing"] is False
    assert bridge["failed_breakout_global_idx"] == 160 + shift
    assert bridge["return_global_idx"] == 161 + shift
    transition = witness["fixed_core_nine_member_transition"]
    assert transition["center_member_global_indices"] == list(range(155 + shift, 164 + shift))
    assert transition["extension_pairs"][0]["pair_kind"] == FAILED_BREAKOUT_RETURN_PAIR
    assert first["direction"] == ("down" if mirrored else "up")
    assert audit_final_same_level_walks(entry["payload"])["fail_count"] == 0


def test_a50_real_source_splits_on_failed_breakout_member_continuity() -> None:
    rows = _case("a50")
    original = deepcopy(rows)
    _assert_a50(_entry(rows))
    public = production_api.build_authoritative_sidepath_outcome(
        rows, symbol="GENERIC_V65_PUBLIC", base_level="L1", force_full=True,
    )
    assert any(
        (unit.get("completion_confirmation_witness") or {}).get("confirmation_channel")
        == CHANNEL
        for unit in public["report"]["levels"][0]["payload"]["final_units"]
    )
    assert validate_l0_to_l4_sidepath_bundle(public["bundle"])["passed"]
    assert rows == original


def test_rule_is_not_bound_to_symbol_indices_or_price_orientation() -> None:
    rows = _case("a50")
    shift = 4000
    for row in rows:
        row["idx"] += shift
        lo, hi = float(row["low"]), float(row["high"])
        row["p1"] = 50000.0 - float(row["p1"])
        row["p2"] = 50000.0 - float(row["p2"])
        row["low"], row["high"] = 50000.0 - hi, 50000.0 - lo
        row["direction"] = "up" if row["p2"] > row["p1"] else "down"
        row["dir"] = row["direction"].upper()
    _assert_a50(_entry(rows, symbol="UNRELATED_MIRRORED_MARKET"), shift=shift, mirrored=True)


def test_hsi_v64_boundary_is_unchanged() -> None:
    entry = _entry(_case("hsi"), symbol="GENERIC_HSI")
    unit, = [
        row for row in entry["payload"]["final_units"]
        if row["segment_indices"] == list(range(591, 600))
    ]
    witness = unit["completion_confirmation_witness"]
    assert witness["confirmation_channel"] == "formal_center_opposite_core_crossing_completion"
    assert unit["completion_confirming_seg_idx"] == 604
    assert audit_final_same_level_walks(entry["payload"])["fail_count"] == 0


def test_bridge_also_handles_a_return_that_crosses_the_fixed_core() -> None:
    # Synthetic connected variant of the saved A50 geometry.  The old V64
    # channel still cannot count row160 because it misses the fixed core; V65
    # must not reject the bridge merely because row161 returns beyond ZD.
    rows = _case("a50")
    rows[9]["p2"] = 13740.0
    rows[9]["low"] = 13740.0
    rows[10]["p1"] = 13740.0
    rows[10]["low"] = min(13740.0, float(rows[10]["p2"]))
    entry = _entry(rows, symbol="SYNTHETIC_CROSSING_BRIDGE")
    complete = next(unit for unit in entry["payload"]["final_units"] if unit["end_seg_idx"] == 160)
    witness = complete["completion_confirmation_witness"]
    assert witness["confirmation_channel"] == CHANNEL
    assert witness["formal_center_member_overlap_bridge"]["strict_whole_core_crossing"] is True
    assert audit_final_same_level_walks(entry["payload"])["fail_count"] == 0


def test_bridge_requires_confirmed_pair_and_frozen_pre_pair_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _case("a50")
    facts = fixed_core_pair_facts(
        rows[8], rows[9], zd=13750.0, zg=13798.0,
        member_dd=13665.0, member_gg=13894.0,
        walk_direction="up", allow_failed_breakout_return=True,
    )
    assert facts["pair_kind"] == FAILED_BREAKOUT_RETURN_PAIR
    assert fixed_core_pair_facts(
        rows[8], rows[9], zd=13750.0, zg=13798.0,
        member_dd=13665.0, member_gg=13802.0,
        walk_direction="up", allow_failed_breakout_return=True,
    )["accepted"] is False
    unconfirmed = deepcopy(rows)
    unconfirmed[8]["is_sure"] = False
    assert fixed_core_pair_facts(
        unconfirmed[8], unconfirmed[9], zd=13750.0, zg=13798.0,
        member_dd=13665.0, member_gg=13894.0,
        walk_direction="up", allow_failed_breakout_return=True,
    )["accepted"] is False
    true_third_buy = deepcopy(rows[9])
    true_third_buy["p2"] = 13803.0
    true_third_buy["low"] = 13803.0
    assert fixed_core_pair_facts(
        rows[8], true_third_buy, zd=13750.0, zg=13798.0,
        member_dd=13665.0, member_gg=13894.0,
        walk_direction="up", allow_failed_breakout_return=True,
    )["accepted"] is False
    compatibility_filled = deepcopy(rows[8])
    compatibility_filled["_v60_observation_explicit_source_fields"] = [
        key for key in compatibility_filled if key != "low"
    ]
    assert fixed_core_pair_facts(
        compatibility_filled, rows[9], zd=13750.0, zg=13798.0,
        member_dd=13665.0, member_gg=13894.0,
        walk_direction="up", allow_failed_breakout_return=True,
    )["accepted"] is False
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "strict")
    strict = _entry(rows, symbol="STRICT_ISOLATION")
    assert all(
        (unit.get("completion_confirmation_witness") or {}).get("confirmation_channel") != CHANNEL
        for unit in strict["payload"]["final_units"]
    )
    missing_full_range = _case("a50")
    del missing_full_range[8]["low"]
    direct = classify_l0_whole_priority(
        missing_full_range,
        symbol="DIRECT_MISSING_FULL_RANGE",
        base_level="L1",
        endpoint_policy="legacy_compatible",
    )
    assert all(
        (unit.get("completion_confirmation_witness") or {}).get("confirmation_channel")
        != CHANNEL
        for unit in direct["final_units"]
    )


def test_bridge_certificate_is_rebuilt_from_source() -> None:
    payload = deepcopy(_entry(_case("a50"))["payload"])
    complete = next(unit for unit in payload["final_units"] if unit["end_seg_idx"] == 160)
    complete["completion_confirmation_witness"]["formal_center_member_overlap_bridge"][
        "first_pair_pre_member_gg"
    ] += 1.0
    assert audit_final_same_level_walks(payload)["fail_count"] > 0
