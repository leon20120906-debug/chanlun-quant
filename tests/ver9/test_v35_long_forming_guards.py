from chan_recursive_engine.pipeline.l0_third_bsp import (
    L0ThirdBspContext,
    THIRD_BSP_BOUNDARY_OVERRUN,
    THIRD_BSP_RETURN_TO_CENTER,
)
from chan_recursive_engine.pipeline.l0_whole_priority import (
    _forming_tail_third_bsp_facts,
    _v26_structural_completion_path,
    classify_l0_whole_priority,
    normalize_source,
)
import chan_recursive_engine.pipeline.l0_whole_priority as whole_priority


def atoms(points):
    return normalize_source([
        {
            "idx": position + 1,
            "p1": start,
            "p2": end,
            "low": min(start, end),
            "high": max(start, end),
            "direction": "up" if end > start else "down",
            "is_sure": True,
        }
        for position, (start, end) in enumerate(zip(points, points[1:]))
    ])


def candidate(start, end, direction):
    return {
        "start_offset": start,
        "end_offset": end,
        "segment_count": end - start + 1,
        "direction": direction,
        "strict_endpoint_extreme_score": 2,
    }


def solve(*, prefer):
    domain = atoms([10, 0, 8, 1, 7, 2, 6, 3, 5, 4, 4.5])
    return _v26_structural_completion_path(
        len(domain),
        {
            0: [candidate(0, 2, "down")],
            3: [candidate(3, 5, "up")],
        },
        structure_candidates={},
        domain=domain,
        window_start=0,
        prior_direction="",
        formed_live_allowed=lambda _start, _candidate: False,
        raw_pending_allowed=lambda _start: True,
        candidates_already_endpoint_qualified=True,
        prefer_long_forming_tail=prefer,
    )[0]


def test_v35_long_raw_tail_beats_internal_short_completion_chain_only_when_enabled():
    assert solve(prefer=False).edges == (
        (0, 3, True),
        (3, 6, True),
        (6, 10, False),
    )
    assert solve(prefer=True).edges == ((0, 10, False),)


def test_even_forming_tail_rechecks_odd_frontier_third_bsp_return():
    rows = atoms([0, 5, -1, 10, 1, 2, 0, 11, 7, 13, 2])
    facts = _forming_tail_third_bsp_facts(
        rows,
        third_bsp_context=L0ThirdBspContext(rows),
        preserve_non_extreme_front_members=True,
    )
    assert facts["passed"] is False
    assert THIRD_BSP_RETURN_TO_CENTER in facts["violations"]


def test_later_joint_role_can_replace_earlier_bsp_blocked_prefix():
    rows = atoms([0, 10, 4, 12, 3, 9, 1, 3.5, 0, 14])
    facts = _forming_tail_third_bsp_facts(
        rows,
        third_bsp_context=L0ThirdBspContext(rows),
        preserve_non_extreme_front_members=True,
    )
    assert facts["passed"] is True
    assert facts["checked_frontier_ranges"] == [[1, 9]]


def test_forming_tail_rechecks_reverse_third_bsp_boundary():
    rows = atoms([-2, 10, 4, 9, 4, 12, 1, 3, 0])
    facts = _forming_tail_third_bsp_facts(
        rows,
        third_bsp_context=L0ThirdBspContext(rows),
        preserve_non_extreme_front_members=True,
    )
    assert facts["passed"] is False
    assert THIRD_BSP_BOUNDARY_OVERRUN in facts["violations"]


def test_v35_prefers_earlier_forming_start_before_equal_unit_tie_breaks():
    domain = atoms([10, 0, 8, 1, 7, 2, 6, 3])

    def select(prefer):
        return _v26_structural_completion_path(
            len(domain),
            {
                0: [
                    candidate(0, 2, "down"),
                    candidate(0, 4, "down"),
                ]
            },
            structure_candidates={},
            domain=domain,
            window_start=0,
            prior_direction="",
            formed_live_allowed=lambda _start, _candidate: False,
            raw_pending_allowed=lambda start: start in {3, 5},
            candidates_already_endpoint_qualified=True,
            prefer_long_forming_tail=prefer,
        )[0]

    assert select(False).edges == ((0, 5, True), (5, 7, False))
    assert select(True).edges == ((0, 3, True), (3, 7, False))


def test_long_forming_priority_does_not_bypass_ddgg_hard_gate():
    rows = atoms([80, 108, 98, 106, 100, 126, 110, 120, 107, 138])
    payload = classify_l0_whole_priority(
        rows,
        endpoint_policy="legacy_compatible",
    )
    assert not any(
        unit["unit_type"] == "boundary_pending"
        and unit["start_seg_idx"] == 1
        and unit["end_seg_idx"] == len(rows)
        for unit in payload["final_units"]
    )


def test_strict_path_does_not_enter_v35_forming_tail_gate(monkeypatch):
    def unexpected(*_args, **_kwargs):
        raise AssertionError("V35 forming-tail gate entered strict path")

    monkeypatch.setattr(
        whole_priority,
        "_forming_tail_third_bsp_facts",
        unexpected,
    )
    whole_priority.classify_l0_whole_priority(
        atoms([0, 10, 4, 8, 5, 12, 9, 14, 10, 15]),
        endpoint_policy="strict",
    )
