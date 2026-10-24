"""V33: confirmed non-extreme connector tails remain center members."""
from __future__ import annotations

from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline import l0_movement_classifier as classifier
from chan_recursive_engine.pipeline import l0_whole_priority as whole_priority
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    NON_EXTREME_FRONT_MEMBERS_OMITTED,
    _detect_complete_walk_internal_centers_v2,
    _v33_non_extreme_front_pair_facts,
)
from chan_recursive_engine.pipeline.l0_role_prefix import V9OpenRolePrefixIndex
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_whole_priority import (
    build_candidates,
    normalize_source,
)


EURUSD_690_714 = [
    1.16485, 1.16194, 1.16404, 1.15894, 1.16067, 1.15223,
    1.15511, 1.15311, 1.15560, 1.14547, 1.14972, 1.14542,
    1.14951, 1.14288, 1.14486, 1.13608, 1.13909, 1.13678,
    1.14098, 1.13727, 1.13901, 1.13317, 1.13455, 1.13283,
    1.13642, 1.12144,
]
P258 = [
    2765.98, 2757.22, 2763.93, 2751.99, 2760.93,
    2748.21, 2755.96, 2748.21, 2754.19, 2744.57,
]


def _rows(prices: list[float], *, start: int = 1) -> list[dict]:
    return normalize_source(
        [
            {
                "idx": start + offset,
                "p1": first,
                "p2": second,
                "is_sure": True,
            }
            for offset, (first, second) in enumerate(zip(prices, prices[1:]))
        ]
    )


def _core_indices(payload: dict, rows: list[dict]) -> list[list[int]]:
    return [
        [int(rows[offset]["idx"]) for offset in center["core_relative_offsets"]]
        for center in payload["centers"]
    ]


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_saved_eurusd_case_keeps_705_706_and_exposes_ddgg_overlap(sign: float) -> None:
    rows = _rows([sign * value for value in EURUSD_690_714], start=690)
    old = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    assert _core_indices(old, rows) == [
        [695, 696, 697], [699, 700, 701], [707, 708, 709], [711, 712, 713]
    ]
    assert old["protected_structure_violations"] == []

    revised = _detect_complete_walk_internal_centers_v2(
        rows,
        policy="ver9",
        preserve_non_extreme_front_members=True,
    )
    assert _core_indices(revised, rows) == [
        [695, 696, 697], [699, 700, 701], [705, 706, 707], [711, 712, 713]
    ]
    assert [
        int(rows[offset]["idx"])
        for offset in revised["centers"][2]["member_relative_offsets"]
    ] == [705, 706, 707, 708, 709]
    assert revised["protected_structure_violations"] == ["center_dd_gg_overlap"]
    assert revised["candidate_selection"]["selected_interpretation_hard_clean"] is False
    witness = revised["rejected_non_extreme_front_member_witnesses"][0]
    assert witness["omitted_front_pair_global_indices"] == [705, 706]
    assert witness["required_earlier_core_global_indices"] == [705, 706, 707]
    assert witness["required_earlier_member_global_indices"] == [705, 706, 707, 708, 709]
    assert witness["front_pair_creates_new_extreme"] is False


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_equal_extreme_is_non_extreme_but_true_new_extreme_is_not(sign: float) -> None:
    equal_prices = list(EURUSD_690_714)
    equal_prices[15] = equal_prices[17]
    equal_rows = _rows([sign * value for value in equal_prices], start=690)
    equal = _v33_non_extreme_front_pair_facts(
        equal_rows,
        walk_direction="down" if sign > 0 else "up",
        connector_start=12,
        selected_core_start=17,
    )
    assert equal is not None
    assert equal["front_pair_terminal_p2"] == equal["previous_directional_p2_extreme"]
    assert equal["requires_front_member_preservation"] is True

    p258_rows = _rows([sign * value for value in P258])
    new_extreme = _v33_non_extreme_front_pair_facts(
        p258_rows,
        walk_direction="down" if sign > 0 else "up",
        connector_start=0,
        selected_core_start=3,
    )
    assert new_extreme is not None
    assert new_extreme["front_pair_creates_new_extreme"] is True
    assert new_extreme["requires_front_member_preservation"] is False
    parsed = _detect_complete_walk_internal_centers_v2(
        p258_rows,
        policy="ver9",
        preserve_non_extreme_front_members=True,
    )
    assert NON_EXTREME_FRONT_MEMBERS_OMITTED not in parsed["protected_structure_violations"]
    assert parsed["candidate_selection"]["selected_interpretation_hard_clean"] is True


def test_unconfirmed_pair_or_current_core_stays_open() -> None:
    for unconfirmed_idx in (706, 707, 709):
        rows = _rows(EURUSD_690_714, start=690)
        next(row for row in rows if int(row["idx"]) == unconfirmed_idx)["is_sure"] = False
        parsed = _detect_complete_walk_internal_centers_v2(
            rows,
            policy="ver9",
            preserve_non_extreme_front_members=True,
        )
        assert parsed["protected_structure_violations"] == []
        assert _core_indices(parsed, rows)[2] == [707, 708, 709]
        assert parsed["rejected_non_extreme_front_member_witnesses"] == []
        assert V9OpenRolePrefixIndex(
            rows,
            preserve_non_extreme_front_members=True,
        ).witness() is None


def test_endpoint_policy_switch_and_explicit_ver8_route_are_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _rows(P258)
    calls: list[bool] = []
    original = L0ThirdBspContext.select_role_interpretation

    def record_switch(self, candidate_rows, **kwargs):
        calls.append(bool(kwargs.get("preserve_non_extreme_front_members", False)))
        return original(self, candidate_rows, **kwargs)

    monkeypatch.setattr(L0ThirdBspContext, "select_role_interpretation", record_switch)
    build_candidates(
        rows,
        endpoint_policy="legacy_compatible",
        use_nine_shortcut=False,
        _apply_reverse_origin_gate=False,
    )
    assert calls and True in calls
    calls.clear()
    build_candidates(
        rows,
        endpoint_policy="strict",
        use_nine_shortcut=False,
        _apply_reverse_origin_gate=False,
    )
    assert calls and set(calls) == {False}

    def fail_ver9(*_args, **_kwargs):
        raise AssertionError("explicit ver8 must not enter whole-priority V33")

    monkeypatch.setattr(whole_priority, "classify_l0_whole_priority", fail_ver9)
    monkeypatch.setattr(
        classifier,
        "classify_l0_same_level_walks_v8",
        lambda *_args, **_kwargs: {"route": "ver8", "segments": [], "rules": {}},
    )
    assert classifier.classify_l0_same_level_walks(
        deepcopy(rows), ruleset="ver8"
    )["route"] == "ver8"
