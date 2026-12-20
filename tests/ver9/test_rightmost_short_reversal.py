"""Rightmost short pending can confirm a normal turn without projecting itself."""
from datetime import datetime, timedelta

import pytest

from chan_recursive_engine.pipeline.frozen_pending_incremental import _revalidate_frozen_dependencies
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level


def _source_points(prices, sign):
    start = datetime(2026, 11, 17)
    return [
        {
            "idx": index + 1,
            "p1": sign * first,
            "p2": sign * last,
            "low": min(sign * first, sign * last),
            "high": max(sign * first, sign * last),
            "direction": "up" if sign * last > sign * first else "down",
            "t1": (start + timedelta(minutes=index)).isoformat(timespec="seconds"),
            "t2": (start + timedelta(minutes=index + 1)).isoformat(timespec="seconds"),
            "is_sure": True,
        }
        for index, (first, last) in enumerate(zip(prices, prices[1:]))
    ]


@pytest.mark.parametrize(
    "level, sign, final_price, last_confirmed, tail_count, expect_split",
    [
        ("L1", 1, 12475, True, 1, True),
        ("L2", -1, 12475, True, 2, True),
        ("L1", 1, 12475, True, 3, True),
        ("L1", 1, 12638, True, 1, False),
        ("L1", 1, 12475, False, 1, False),
    ],
)
def test_only_physical_right_tail_can_be_short(
    monkeypatch, level, sign, final_price, last_confirmed, tail_count, expect_split,
):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    prices = [
        12692, 12932, 12805, 13165, 12767, 13078, 12875, 13146,
        12638, 12786, 12685, 12773, final_price,
    ]
    prices.extend([12550, 12490][:tail_count - 1])
    source = _source_points(prices, sign)
    source[-1]["is_sure"] = last_confirmed

    stage = _classify_recursive_level(source, symbol="", level_name=level)
    result = stage["payload"]
    units = result["final_units"]
    assert result["fallback_repair"]["after_audit"]["fail_count"] == 0
    assert [idx for unit in units for idx in unit["segment_indices"]] == list(
        range(1, len(source) + 1)
    )
    assert units[-1]["unit_type"] == "boundary_pending"
    assert units[-1]["completion_state"] == "forming"
    assert len(units) - 1 == stage["output_segment_count"]
    assert all(
        unit["unit_type"] == "walk" and unit["segment_count"] >= 3
        and unit["segment_count"] % 2 == 1
        for unit in units[:-1]
    )

    if expect_split:
        assert [unit["segment_count"] for unit in units] == [3, 5, 3, tail_count]
        assert [unit["end_price"] for unit in units[:-1]] == [
            sign * value for value in (13165, 12638, 12773)
        ]
        first_drop = units[-3]["completion_confirmation_witness"]
        assert first_drop["successor_proof_kind"] == "confirmed_reverse_prefix_turn"
        reversal = units[-2]["completion_confirmation_witness"]
        assert reversal["confirmation_channel"] == "confirmed_reverse_atom_origin_break"
        assert reversal["completed_candidate_terminal_is_directional_extreme"] is False
        assert reversal["confirmation_effective_seg_idx"] == 12
        assert reversal["evidence_confirmation_asof_seg_idx"] == 12
    else:
        assert [unit["segment_count"] for unit in units] == [3, 9]


def test_frozen_reversal_evidence_survives_append(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    prices = [
        12692, 12932, 12805, 13165, 12767, 13078, 12875, 13146,
        12638, 12786, 12685, 12773, 12475, 12550, 12490,
    ]
    source = _source_points(prices, 1)
    baseline = _classify_recursive_level(source[:12], symbol="", level_name="L1")
    old_units = baseline["payload"]["final_units"]
    cold = _classify_recursive_level(source, symbol="", level_name="L1")
    cold_units = cold["payload"]["final_units"]
    for previous, current in zip(old_units[:-1], cold_units[:-1], strict=True):
        assert current["segment_indices"] == previous["segment_indices"]
        assert current["completion_confirmation_witness"] == previous["completion_confirmation_witness"]

    frozen = _revalidate_frozen_dependencies(
        baseline, old_units[:-1], source[:12], source, level_name="L1",
    )
    for unit in old_units[1:-1]:
        proof = frozen[unit["final_unit_id"]]
        assert proof["status"] == "pass"
        assert proof["confirmation_effective_seg_idx"] == 12
        assert proof["dependency_ranges"][-1][-1] == 12

    revised = [dict(row) for row in source]
    revised[11]["low"] -= 1
    with pytest.raises(RuntimeError, match="frozen_dependency_changed:L1"):
        _revalidate_frozen_dependencies(
            baseline, old_units[:-1], source[:12], revised, level_name="L1",
        )
