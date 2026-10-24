from __future__ import annotations

import copy
import json
import random
from pathlib import Path

import pytest

from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION, NineMemberWitnessIndex, build_candidates,
    classify_l0_whole_priority, minimum_cover_path, normalize_source,
)
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    classify_l0_same_level_walks, classify_l0_same_level_walks_v8,
    _apply_visual_endpoint_fields, _candidate_favorable_move,
    _legal_simple_walk_candidate, _terminal_extreme_rebalance_final_units,
    _l0_v2_hard_structure_violations, _walk_structure_violations,
    _detect_complete_walk_internal_centers_v2,
    _v2_later_chain_contains_ddgg_pairs,
    rescan_l0_centers_within_preliminary_trends,
    classify_l0_internal_center_shapes,
)
from chan_recursive_engine.pipeline.final_walk_audit import (
    _v2_complete_walk_centers, audit_final_same_level_walks,
    classify_final_walk_issue_severity,
)
from chan_recursive_engine.pipeline.l0_same_level_partition_solver import (
    PartitionRuleProfile, assess_candidate,
)
from chan_recursive_engine.pipeline.same_level_recursive import (
    _classify_recursive_level, _normalize_boundary_units_after_fallback,
    _refresh_l1_final_unit_views,
)
from chan_recursive_engine.pipeline.l0_third_bsp import (
    L0ThirdBspContext, THIRD_BSP_RETURN_TO_CENTER,
)
from chan_recursive_engine.pipeline.final_walk_repair import (
    _solve_window_decision, repair_final_same_level_walks,
)
from chan_recursive_engine.pipeline.l1_whole_priority import (
    L1_WHOLE_PRIORITY_VERSION,
    build_l1_whole_candidates,
    optimize_l1_whole_priority,
    solve_l1_whole_domain,
)
from chan_recursive_engine.pipeline.l1_third_bsp import (
    L1ThirdBspContext,
    L1_THIRD_BSP_REQUIRED_CUT,
    L1_THIRD_BSP_RETURN_TO_CENTER,
)
from chan_recursive_engine.pipeline.l1_role_reinterpretation import (
    select_l1_complete_walk_roles,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "delivery/tests/fixtures/ver9_xauusd_l0.json"


@pytest.fixture(scope="module")
def source():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["segments"]


def block(start, length, *, direction=None, strict=2):
    return {"start_offset": start, "end_offset": start + length - 1,
            "segment_count": length, "direction": direction or ("up" if start % 2 == 0 else "down"),
            "strict_endpoint_extreme_score": strict, "pivot_window_count": 100000,
            "favorable_move": 100000.0}


def atoms(points):
    return [{"idx": i + 1, "p1": a, "p2": b, "low": min(a,b), "high": max(a,b),
             "is_sure": True, "direction": "up" if b > a else "down"}
            for i,(a,b) in enumerate(zip(points,points[1:]))]


def ranges(payload):
    return [(r["start_seg_idx"], r["end_seg_idx"], r["unit_type"]) for r in payload["final_units"]]


def entry_then_first_core(entry_segment_count):
    """Build an odd entry prefix with no core before the requested offset."""
    points = [0.0]
    for offset in range(entry_segment_count):
        points.append(
            points[-1] + 10.0 if offset % 2 == 0 else points[-1] - 4.0
        )
    high = points[-1]
    points.extend([high - 3.0, high - 1.0, high - 2.0, high + 2.0])
    return normalize_source(atoms(points))


def test_whole_wins_over_three_high_scoring_children():
    cs = {0:[block(0,9,strict=0),block(0,3)],3:[block(3,3)],6:[block(6,3)]}
    result = minimum_cover_path(9,cs)
    assert result.edges == ((0,9,True),)
    assert result.walk_count == 1


def test_global_minimum_not_greedy_longest():
    cs={0:[block(0,15),block(0,11)],15:[block(15,3)],18:[block(18,3)],21:[block(21,3)],11:[block(11,13)]}
    result=minimum_cover_path(24,cs)
    assert result.edges == ((0,11,True),(11,24,True))
    assert result.unresolved_segment_count == 0


def test_do_not_hide_atoms_to_reduce_count():
    cs={0:[block(0,7),block(0,3)],3:[block(3,3)],6:[block(6,3)]}
    result=minimum_cover_path(9,cs)
    assert result.walk_count == 3
    assert result.unresolved_segment_count == 0


def test_unresolved_is_explicit_when_no_legal_cover():
    result=minimum_cover_path(7,{0:[block(0,3)]})
    assert result.edges == ((0,3,True),(3,7,False))
    assert result.unresolved_segment_count == 4
    assert minimum_cover_path(7,{0:[block(0,3)]},allow_unresolved=False) is None


def test_fixed_tie_break_and_direction_guard():
    result=minimum_cover_path(12,{0:[block(0,5),block(0,7)],5:[block(5,7)],7:[block(7,5)]})
    assert result.edges == ((0,7,True),(7,12,True))
    bad=minimum_cover_path(6,{0:[block(0,3,direction='up')],3:[block(3,3,direction='up')]},allow_unresolved=False)
    assert bad is None


def test_required_cut_deadline_expires_once_and_later_walks_continue():
    candidates = {
        0: [block(0, 3, direction="up")],
        3: [block(3, 3, direction="down")],
        6: [block(6, 3, direction="up")],
    }
    result = minimum_cover_path(
        9,
        candidates,
        allow_unresolved=False,
        required_cut_groups=[{"allowed_end_offsets": [3]}],
    )
    assert result is not None
    assert result.edges == ((0, 3, True), (3, 6, True), (6, 9, True))


def test_one_segment_third_sell_resets_failed_upper_leave_and_touch_returns():
    rows = normalize_source(atoms([-2, 10, 4, 9, 4, 12, 1, 3, 0]))
    roles = {
        "valid": True,
        "walk_direction": "up",
        "centers": [{
            "center_id": 0,
            "core_relative_offsets": [2, 3, 4],
            "member_relative_offsets": [2, 3, 4],
            "zd": 4.0,
            "zg": 9.0,
        }],
    }
    events = L0ThirdBspContext(rows).events_for_role_payload(
        candidate_rows=rows[:6],
        role_payload=roles,
    )
    assert [(event["event_type"], event["leave_global_idx"], event["confirm_global_idx"])
            for event in events] == [("third_sell", 6, 7)]

    touching = normalize_source(atoms([-2, 10, 4, 9, 4, 12, 9]))
    assert L0ThirdBspContext(touching).events_for_role_payload(
        candidate_rows=touching,
        role_payload=roles,
    ) == []


def test_old_center_retires_when_failed_leaves_extend_it_to_nine_members():
    rows = normalize_source(atoms(
        [-2, 10, 4, 9, 5, 12, 6, 13, 7, 14, 1, 3, 0]
    ))
    roles = _detect_complete_walk_internal_centers_v2(rows[:5], policy="ver9")
    assert roles["centers"][0]["core_relative_offsets"] == [1, 2, 3]
    assert roles["centers"][0]["member_relative_offsets"] == [1, 2, 3]
    assert L0ThirdBspContext(rows).events_for_role_payload(
        candidate_rows=rows[:5],
        role_payload=roles,
    ) == []


def test_same_direction_third_buy_keeps_two_centers_in_one_walk():
    rows = normalize_source(atoms(
        [0, 10, 4, 9, 5, 15, 12, 14, 12, 14, 12, 14, 12, 14, 12, 18]
    ))
    payload = classify_l0_whole_priority(rows)
    assert ranges(payload) == [(1, 15, "walk")]
    assert any(
        event["event_type"] == "third_buy"
        and event["relation_to_walk"] == "same_direction"
        and not event["requires_split"]
        for event in payload["final_walks"][0]["third_bsp_events"]
    )
    assert payload["final_walks"][0]["third_bsp_return_events"] == []



@pytest.mark.parametrize("points,whole_is_legal", [
    ([80, 108, 98, 106, 100, 124, 116, 122, 118, 138], True),
    ([80, 108, 98, 106, 100, 126, 110, 120, 107, 138], False),
])
def test_user_tail_center_examples_recognize_successor_before_partition(
    points, whole_is_legal,
):
    """Accepted tail examples: recognize B, then apply existing hard rules."""
    rows = normalize_source(atoms(points))
    roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    assert [c["core_relative_offsets"] for c in roles["centers"]] == [
        [1, 2, 3], [5, 6, 7],
    ]
    assert roles["terminal_leave_relative_offsets"] == [8]
    assert ("center_dd_gg_overlap" in roles["protected_structure_violations"]) is (not whole_is_legal)
    payload = classify_l0_whole_priority(rows)
    if whole_is_legal:
        assert ranges(payload) == [(1, 9, "walk")]
        assert len(payload["final_units"][0]["l0_whole_priority_role_facts"]["centers"]) == 2
    else:
        assert not any(u["unit_type"] == "walk" and u["segment_count"] == 9
                       for u in payload["final_units"])
    assert [idx for u in payload["final_units"] for idx in u["segment_indices"]] == list(range(1, 10))


def _v13_return_case(*, sign=1.0, return_offset=0.0):
    points = [0, 10, 4, 8, 5, 12, 9, 14, 10, 15, 8 + return_offset, 16]
    rows = normalize_source(atoms([sign * value for value in points]))
    if sign > 0:
        zd, zg = 5.0, 8.0
    else:
        zd, zg = -8.0, -5.0
    roles = {
        "valid": True,
        "walk_direction": "up" if sign > 0 else "down",
        "centers": [{
            "center_id": 0,
            "core_relative_offsets": [1, 2, 3],
            "member_relative_offsets": [1, 2, 3],
            "zd": zd,
            "zg": zg,
        }],
    }
    return rows, roles


@pytest.mark.parametrize(
    "sign,event_type,return_direction,boundary",
    [(1.0, "third_buy", "down", "ZG"), (-1.0, "third_sell", "up", "ZD")],
)
def test_v13_fixed_role_return_evidence_is_mirrored_and_candidate_local(
    sign, event_type, return_direction, boundary,
):
    rows, roles = _v13_return_case(sign=sign)
    context = L0ThirdBspContext(rows)
    # The full source already contains the return, but a prefix ending before
    # that row remains legal under the return rule.
    assert context.return_events_for_role_payload(
        candidate_rows=rows[:9], role_payload=roles
    ) == []
    returns = context.return_events_for_role_payload(
        candidate_rows=rows, role_payload=roles
    )
    assert len(returns) == 1
    assert returns[0]["issue_type"] == THIRD_BSP_RETURN_TO_CENTER
    assert (
        returns[0]["event_type"],
        returns[0]["return_global_idx"],
        returns[0]["return_direction"],
        returns[0]["return_boundary"],
    ) == (event_type, 10, return_direction, boundary)

    outside, outside_roles = _v13_return_case(
        sign=sign, return_offset=1e-9,
    )
    assert L0ThirdBspContext(outside).return_events_for_role_payload(
        candidate_rows=outside, role_payload=outside_roles
    ) == []

    unconfirmed = copy.deepcopy(rows)
    unconfirmed[9]["is_sure"] = False
    assert L0ThirdBspContext(unconfirmed).return_events_for_role_payload(
        candidate_rows=unconfirmed, role_payload=roles
    ) == []


def test_v13_return_is_hard_audited_without_stored_proof_and_cover_stays_exact(monkeypatch):
    rows, _roles = _v13_return_case()
    context = L0ThirdBspContext(rows)
    fast, _ = build_candidates(
        rows, use_nine_shortcut=True, third_bsp_context=context,
        apply_third_bsp_gate=True,
    )
    slow, _ = build_candidates(
        rows, use_nine_shortcut=False, third_bsp_context=context,
        apply_third_bsp_gate=True,
    )
    key = lambda values: {
        (start, int(candidate["end_offset"]))
        for start, candidates in values.items()
        for candidate in candidates
    }
    assert key(fast) == key(slow)
    path = minimum_cover_path(len(rows), fast)
    assert path.unresolved_segment_count == 0
    assert path.edges == ((0, 5, True), (5, 8, True), (8, 11, True))

    audit = audit_final_same_level_walks({
        "base_level": "L0",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [{
            "final_unit_id": 0,
            "unit_type": "walk",
            "direction": "up",
            "start_seg_idx": 1,
            "end_seg_idx": 11,
            "segment_indices": list(range(1, 12)),
            "segment_count": 11,
            "source_layer": "ver9_whole_priority",
        }],
    })
    unit_audit = audit["unit_audits"][0]
    assert THIRD_BSP_RETURN_TO_CENTER in unit_audit["issue_types"]
    assert unit_audit["third_bsp_return_events"][0]["return_global_idx"] == 10
    from chan_recursive_engine.pipeline.final_walk_audit import formal_structure_issue_types
    assert THIRD_BSP_RETURN_TO_CENTER in formal_structure_issue_types(unit_audit)
    assert classify_final_walk_issue_severity(
        unit_audit, input_segment_count=len(rows), base_level="L0"
    ) == "severe"

    l1_payload = copy.deepcopy({
        "base_level": "L1",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [{
            "final_unit_id": 0, "unit_type": "walk", "direction": "up",
            "start_seg_idx": 1, "end_seg_idx": 11,
            "segment_indices": list(range(1, 12)), "segment_count": 11,
        }],
    })
    l1_audit = audit_final_same_level_walks(l1_payload)["unit_audits"][0]
    assert THIRD_BSP_RETURN_TO_CENTER not in l1_audit["issue_types"]
    assert L1_THIRD_BSP_RETURN_TO_CENTER in l1_audit["issue_types"]
    assert l1_audit["third_bsp_return_events"][0]["return_global_idx"] == 10

    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    legacy_l1 = audit_final_same_level_walks(l1_payload)["unit_audits"][0]
    assert L1_THIRD_BSP_RETURN_TO_CENTER not in legacy_l1["issue_types"]
    assert legacy_l1["third_bsp_return_events"] == []


def test_default_endpoint_extremes_are_quality_only_while_strict_rejects():
    rows = normalize_source(atoms([0, 10, 5, 15, 8, 12, 9, 11]))
    default_candidates, _ = build_candidates(rows, endpoint_policy="legacy_compatible")
    strict_candidates, _ = build_candidates(rows, endpoint_policy="strict")
    assert any(candidate["end_offset"] == 6 for candidate in default_candidates[0])
    assert not any(candidate["end_offset"] == 6 for candidate in strict_candidates.get(0, []))

    soft_start_rows = normalize_source(atoms([10, 15, 5, 20]))
    default_payload = classify_l0_whole_priority(soft_start_rows)
    assert ranges(default_payload) == [(1, 3, "walk")]
    default_audit = audit_final_same_level_walks(default_payload)
    assert default_audit["fail_count"] == 0
    assert default_audit["unit_audits"][0]["endpoint_audit"]["status"] == (
        "start_extreme_soft_rank_only"
    )

    strict_payload = copy.deepcopy(default_payload)
    strict_payload["rules"]["endpoint_policy"] = "strict"
    strict_audit = audit_final_same_level_walks(strict_payload)
    assert strict_audit["fail_count"] == 1
    assert "endpoint_not_at_required_extremes" in strict_audit["unit_audits"][0]["issue_types"]


def test_real_start_only_candidates_become_legal_without_weakening_strict(source):
    full_rows = normalize_source(source)
    context = L0ThirdBspContext(full_rows)
    for start_idx, end_idx in (
        (1551, 1559),
        (1813, 1821),
        (2419, 2429),
        (2557, 2569),
        (3125, 3135),
        (3284, 3292),
        (3585, 3593),
        (4762, 4770),
    ):
        rows = [row for row in full_rows if start_idx <= int(row["idx"]) <= end_idx]
        default_candidates, _ = build_candidates(
            rows,
            endpoint_policy="legacy_compatible",
            third_bsp_context=context,
        )
        strict_candidates, _ = build_candidates(
            rows,
            endpoint_policy="strict",
            third_bsp_context=context,
        )
        assert any(
            int(candidate["end_offset"]) == len(rows) - 1
            and not bool(candidate["strict_start_endpoint_is_extreme"])
            for candidate in default_candidates.get(0, [])
        )
        assert not any(
            int(candidate["end_offset"]) == len(rows) - 1
            for candidate in strict_candidates.get(0, [])
        )
        assert minimum_cover_path(len(rows), default_candidates).edges == (
            (0, len(rows), True),
        )


def test_soft_start_flows_through_authoritative_delivery_without_rewriting_l1_plus():
    from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome

    rows = normalize_source(atoms([10, 15, 5, 20]))
    outcome = build_authoritative_sidepath_outcome(
        rows,
        symbol="XAUUSD",
        force_full=True,
        builder=lambda *args, **kwargs: {"manifest": {}},
    )
    levels = outcome["report"]["levels"]
    root_payload = levels[0]["payload"]
    assert root_payload["rule_version"] == RULE_VERSION
    assert ranges(root_payload) == [(1, 3, "walk")]
    assert audit_final_same_level_walks(root_payload)["fail_count"] == 0
    assert all(
        level["payload"].get("rule_version") != RULE_VERSION
        for level in levels[1:]
    )


def test_real_reverse_third_sell_selects_a_legal_preleave_cut(source):
    rows = [row for row in source if 5300 <= int(row["idx"]) <= 5350]
    payload = classify_l0_whole_priority(rows)
    target = [
        (row["start_seg_idx"], row["end_seg_idx"], row["direction"])
        for row in payload["final_walks"]
        if 5326 <= int(row["start_seg_idx"]) <= 5340
    ]
    assert target == [
        (5326, 5330, "up"),
        (5331, 5333, "down"),
        (5334, 5340, "up"),
    ]
    reverse = next(
        protection for protection in payload["third_bsp_boundary_protections"]
        if protection["event"]["event_type"] == "third_sell"
        and protection["event"]["confirm_global_idx"] == 5334
    )
    assert reverse["allowed_cut_after_global_indices"] == [5328, 5330, 5332]
    assert reverse["selected_cut_after_global_idx"] == 5330
    audit = audit_final_same_level_walks(payload)
    assert audit["fail_count"] == 0
    protection_audit = audit["third_bsp_protection_audit"]
    assert protection_audit["protection_count"] >= 3
    assert protection_audit["verified_count"] == protection_audit["protection_count"]


def test_selected_role_candidate_gate_does_not_strand_replaced_core_segment(source):
    rows = [row for row in source if 4100 <= int(row["idx"]) <= 4200]
    payload = classify_l0_whole_priority(rows)
    # Soft-start admission can legally extend the preceding down walk from
    # 4139 back to 4131.  The selected-role regression is the three formal
    # walks that cover 4144-4152 and, specifically, do not strand seg4149.
    target = [
        (row["start_seg_idx"], row["end_seg_idx"], row["unit_type"], row["direction"])
        for row in payload["final_units"]
        if int(row["start_seg_idx"]) >= 4144 and int(row["start_seg_idx"]) <= 4152
    ]
    assert target == [
        (4144, 4146, "walk", "up"),
        (4147, 4149, "walk", "down"),
        (4150, 4152, "walk", "up"),
    ]
    assert not any(
        int(row["start_seg_idx"]) <= 4149 <= int(row["end_seg_idx"])
        for row in payload["final_residuals"]
    )
    assert payload["whole_priority_diagnostics"]["third_bsp"][
        "candidate_gate_rejection_count"
    ] > 0
    assert audit_final_same_level_walks(payload)["fail_count"] == 0


def test_audit_rejects_reverse_event_overrun_even_when_proof_is_omitted(source):
    rows = [dict(row) for row in source if 5326 <= int(row["idx"]) <= 5340]
    payload = {
        "base_level": "L0",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [{
            "final_unit_id": 0,
            "unit_type": "walk",
            "start_seg_idx": 5326,
            "end_seg_idx": 5340,
            "segment_indices": list(range(5326, 5341)),
            "segment_count": 15,
            "direction": "up",
            "source_layer": "ver9_whole_priority",
        }],
        "third_bsp_boundary_protections": [],
    }
    audit = audit_final_same_level_walks(payload)
    assert audit["fail_count"] == 1
    assert "third_bsp_required_cut_unsatisfied" in audit["unit_audits"][0]["issue_types"]


def test_strict_endpoint_policy_survives_compact_audit_payload():
    rows = normalize_source(atoms([-2, 10, 4, 9, 4, 12, 1, 3, 0]))
    payload = classify_l0_whole_priority(rows, endpoint_policy="strict")
    compact = {
        "base_level": "L0",
        "rule_version": payload["rule_version"],
        "rules": dict(payload["rules"]),
        "segments": payload["segments"],
        "final_units": payload["final_units"],
        "third_bsp_boundary_protections": payload["third_bsp_boundary_protections"],
    }
    audit = audit_final_same_level_walks(compact)
    assert audit["fail_count"] == 0
    assert audit["third_bsp_protection_audit"]["verified_count"] == len(
        payload["third_bsp_boundary_protections"]
    )


@pytest.mark.parametrize('start,end',[(4448,4460),(5161,5171),(5397,5409),(5503,5515),(5666,5678)])
def test_complete_real_candidates_are_retained(source,start,end):
    rows=[r for r in source if start<=r['idx']<=end]
    payload=classify_l0_whole_priority(rows,endpoint_policy='strict')
    assert ranges(payload)==[(start,end,'walk')]
    assert payload['validation']['all_selected_walks_hard_clean']


def test_v9_reallocates_entry_pair_when_later_core_keeps_center_below_nine():
    rows=normalize_source(atoms([0,10,4,9,4,9,4,9,4,9,4,12]))
    by={r['idx']:r for r in rows}
    failures=_l0_v2_hard_structure_violations(
        {'segment_indices':list(by)},segment_by_idx=by,policy='ver9'
    )
    roles=_detect_complete_walk_internal_centers_v2(rows,policy='ver9')
    assert failures == []
    assert roles['candidate_selection']['role_reallocation_applied']
    assert roles['candidate_selection']['entry_relative_offsets'] == [0,1,2]
    assert roles['centers'][0]['core_relative_offsets'] == [3,4,5]
    assert roles['centers'][0]['member_count'] == 7
    candidates,_=build_candidates(rows)
    assert any(c['end_offset']==len(rows)-1 for c in candidates.get(0,[]))
    result=classify_l0_whole_priority(rows)
    assert ranges(result) == [(1,11,'walk')]


def test_v9_maximizes_real_members_then_reallocates_core_without_splitting(source):
    rows = [row for row in source if 2942 <= row["idx"] <= 2970]
    roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")

    original_core = next(
        candidate
        for candidate in roles["candidate_selection"]["candidates"]
        if candidate["relative_start"] == 1
    )
    assert original_core["extension_end"] == 9
    assert original_core["hard_structure_violations"] == [
        "center_segment_count_gte_9"
    ]
    assert roles["candidate_selection"]["selected_relative_start"] == 3
    assert roles["candidate_selection"]["entry_relative_offsets"] == [0, 1, 2]
    assert roles["candidate_selection"]["role_reallocation_applied"]
    assert roles["centers"][0]["core_relative_offsets"] == [3, 4, 5]
    assert roles["centers"][0]["member_count"] == 7
    assert roles["protected_structure_violations"] == []

    legacy_roles = _detect_complete_walk_internal_centers_v2(rows, policy="legacy")
    legacy_original_core = next(
        candidate
        for candidate in legacy_roles["candidate_selection"]["candidates"]
        if candidate["relative_start"] == 1
    )
    assert legacy_original_core["extension_end"] == 7

    context = L0ThirdBspContext(source)
    fast, _ = build_candidates(
        rows,
        use_nine_shortcut=True,
        third_bsp_context=context,
    )
    slow, _ = build_candidates(
        rows,
        use_nine_shortcut=False,
        third_bsp_context=context,
    )
    candidate_key = lambda candidates: {
        (start, candidate["end_offset"])
        for start, values in candidates.items()
        for candidate in values
    }
    assert candidate_key(fast) == candidate_key(slow)
    whole = [
        candidate
        for candidate in fast.get(0, [])
        if candidate["end_offset"] == len(rows) - 1
    ]
    assert len(whole) == 1
    assert minimum_cover_path(len(rows), fast).edges == ((0, len(rows), True),)


def test_v9_reallocated_roles_are_reused_by_final_audit_and_legacy_default_stays_legacy():
    rows = normalize_source(atoms([0,10,4,9,4,9,4,9,4,9,4,12]))
    payload = classify_l0_whole_priority(rows)
    audit = repair_final_same_level_walks(payload)
    assert audit["after_audit"]["fail_count"] == 0

    unit = payload["final_walks"][0]
    legacy_result = _v2_complete_walk_centers(
        unit,
        indices=list(unit["segment_indices"]),
        rows=rows,
    )
    assert legacy_result is not None
    _, legacy_roles = legacy_result
    assert legacy_roles["rules"]["core_selection"] == "complete_candidate_role_order_score"


def test_v9_entry_cannot_hide_a_contained_nine_member_center():
    rows=normalize_source(atoms([0,10,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,12]))
    by={r['idx']:r for r in rows}
    roles=_detect_complete_walk_internal_centers_v2(rows,policy='ver9')
    assert roles['centers'][0]['member_count'] == 7
    assert roles['non_center_nine_member_witnesses'] == [{
        'span_type':'entry',
        'span_relative_offsets':list(range(11)),
        'member_relative_offsets':list(range(1,10)),
    }]
    assert _l0_v2_hard_structure_violations(
        {'segment_indices':list(by)},segment_by_idx=by,policy='ver9'
    ) == ['entry_contains_complete_center', 'center_segment_count_gte_9']


def test_v10_seventeen_segment_oscillation_cannot_hide_center_in_entry():
    rows=normalize_source(atoms([0,10,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,12]))
    by={r['idx']:r for r in rows}
    roles=_detect_complete_walk_internal_centers_v2(rows,policy='ver9')
    assert roles['candidate_selection']['entry_relative_offsets'] == list(range(9))
    assert roles['centers'][0]['core_relative_offsets'] == [9,10,11]
    assert roles['centers'][0]['member_count'] == 7
    assert roles['non_center_nine_member_witnesses'] == []
    assert _l0_v2_hard_structure_violations(
        {'segment_indices':list(by)},segment_by_idx=by,policy='ver9'
    ) == ['entry_contains_complete_center']

    assert roles['entry_center_witnesses'][0]['core_relative_offsets'] == [1,2,3]
    assert not roles['candidate_selection']['selected_interpretation_hard_clean']


def test_v10_real_five_segment_entry_cannot_hide_a_complete_center(source):
    rows = normalize_source([r for r in source if 2090 <= r["idx"] <= 2104])
    roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    # The original fixed core has eleven members.  Donating four of them to
    # an entry/core/leave prefix cannot turn it into a legal seven-member center.
    original = roles["candidate_selection"]["candidates"][0]
    assert original["relative_start"] == 1
    assert original["extension_end"] == 11
    witness = roles["entry_center_witnesses"][0]
    assert witness["span_relative_offsets"] == [0, 1, 2, 3, 4]
    assert witness["core_relative_offsets"] == [1, 2, 3]
    assert witness["leave_relative_offset"] == 4
    assert "entry_contains_complete_center" in roles["protected_structure_violations"]
    assert not roles["candidate_selection"]["selected_interpretation_hard_clean"]

    context = L0ThirdBspContext(normalize_source(source))
    options = dict(third_bsp_context=context, apply_third_bsp_gate=True)
    fast, _ = build_candidates(rows, use_nine_shortcut=True, **options)
    slow, _ = build_candidates(rows, use_nine_shortcut=False, **options)
    assert fast == slow
    assert not any(c["end_offset"] == len(rows)-1 for c in fast.get(0, []))
    chosen = minimum_cover_path(len(rows), fast)
    assert chosen.unresolved_segment_count == 0
    assert chosen.walk_count > 1

    # An externally supplied old single-walk partition must also fail final
    # audit; rejecting it only in the candidate prefilter is insufficient.
    audit = audit_final_same_level_walks({
        "base_level": "L0", "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"}, "segments": rows,
        "final_units": [{
            "final_unit_id": 0, "unit_type": "walk", "direction": "up",
            "start_seg_idx": 2090, "end_seg_idx": 2104,
            "segment_indices": list(range(2090, 2105)), "segment_count": 15,
            "source_layer": "ver9_whole_priority",
        }],
    })
    assert audit["fail_count"] == 1
    from chan_recursive_engine.pipeline.final_walk_audit import formal_structure_issue_types
    assert "entry_contains_complete_center" in formal_structure_issue_types(audit["unit_audits"][0])


def test_v9_reallocates_pair_inside_inter_center_connector():
    rows=normalize_source(atoms([0,10,4,9,5,15,12,14,12,14,12,14,12,14,12,18]))
    by={r['idx']:r for r in rows}
    roles=_detect_complete_walk_internal_centers_v2(rows,policy='ver9')
    assert [center['core_relative_offsets'] for center in roles['centers']] == [
        [1,2,3],[7,8,9],
    ]
    assert [center['member_count'] for center in roles['centers']] == [3,7]
    assert roles['connector_relative_offsets'] == [0,4,5,6]
    assert _l0_v2_hard_structure_violations(
        {'segment_indices':list(by)},segment_by_idx=by,policy='ver9'
    ) == []


def test_v9_inter_center_connector_cannot_hide_nine_member_center():
    rows=normalize_source(atoms(
        [0,10,4,9,5,15,12,14,12,14,12,14,12,14,12,14,12,14,12,14,12,14,12,18]
    ))
    by={r['idx']:r for r in rows}
    roles=_detect_complete_walk_internal_centers_v2(rows,policy='ver9')
    assert [center['member_count'] for center in roles['centers']] == [3,7]
    assert roles['non_center_nine_member_witnesses'] == [{
        'span_type':'inter_center_connector',
        'span_relative_offsets':list(range(4,15)),
        'member_relative_offsets':list(range(5,14)),
    }]
    assert roles["connector_center_witnesses"][0][
        "core_relative_offsets"
    ] == [5, 6, 7]
    assert _l0_v2_hard_structure_violations(
        {'segment_indices':list(by)},segment_by_idx=by,policy='ver9'
    ) == [
        "inter_center_connector_contains_complete_center",
        "center_segment_count_gte_9",
    ]


def test_v11_real_connector_center_rejects_old_whole_and_final_audit(source):
    full_source = normalize_source(source)
    rows = [
        row for row in full_source
        if 356 <= int(row["idx"]) <= 372
    ]
    roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    witness = roles["connector_center_witnesses"][0]
    assert roles["connector_relative_offsets"] == [0, 4, 5, 6, 7, 8]
    assert witness["span_relative_offsets"] == [4, 5, 6, 7, 8]
    assert witness["core_relative_offsets"] == [5, 6, 7]
    assert witness["member_relative_offsets"] == [5, 6, 7]
    assert witness["leave_relative_offset"] == 8
    assert roles["protected_structure_violations"] == [
        "inter_center_connector_contains_complete_center"
    ]

    context = L0ThirdBspContext(full_source)
    options = dict(
        third_bsp_context=context,
        apply_third_bsp_gate=True,
    )
    fast, _ = build_candidates(rows, use_nine_shortcut=True, **options)
    slow, _ = build_candidates(rows, use_nine_shortcut=False, **options)
    key = lambda candidates: {
        (start, int(candidate["end_offset"]))
        for start, values in candidates.items()
        for candidate in values
    }
    assert key(fast) == key(slow)
    assert not any(
        candidate["end_offset"] == len(rows) - 1
        for candidate in fast.get(0, [])
    )
    chosen = minimum_cover_path(len(rows), fast)
    assert chosen.unresolved_segment_count == 0
    assert chosen.edges == (
        (0, 7, True),
        (7, 10, True),
        (10, 17, True),
    )

    old_whole = {
        "base_level": "L0",
        "rule_version": RULE_VERSION,
        "rules": {"endpoint_policy": "legacy_compatible"},
        "segments": rows,
        "final_units": [{
            "final_unit_id": 0,
            "unit_type": "walk",
            "direction": "up",
            "start_seg_idx": 356,
            "end_seg_idx": 372,
            "segment_indices": list(range(356, 373)),
            "segment_count": 17,
            "source_layer": "ver9_whole_priority",
        }],
    }
    audit = audit_final_same_level_walks(old_whole)
    assert audit["fail_count"] == 1
    from chan_recursive_engine.pipeline.final_walk_audit import (
        formal_structure_issue_types,
    )
    assert formal_structure_issue_types(audit["unit_audits"][0]) == [
        "inter_center_connector_contains_complete_center"
    ]

    legacy = _detect_complete_walk_internal_centers_v2(
        rows,
        policy="legacy",
    )
    assert (
        "inter_center_connector_contains_complete_center"
        not in legacy["protected_structure_violations"]
    )


@pytest.mark.parametrize("connector_length", [5, 7, 11, 21, 41])
def test_v11_connector_length_is_unbounded_without_complete_center(
    connector_length,
):
    points = [0.0, 10.0, 2.0, 8.0, 3.0]
    for offset in range(connector_length):
        points.append(
            20.0 + offset if offset % 2 == 0 else 18.0 + offset
        )
    top = points[-1]
    points.extend([top - 0.5, top - 0.1, top - 0.4, top + 5.0])

    for prices in (points, [-value for value in points]):
        rows = normalize_source(atoms(prices))
        roles = _detect_complete_walk_internal_centers_v2(
            rows,
            policy="ver9",
        )
        assert roles["protected_structure_violations"] == []
        assert roles["connector_center_witnesses"] == []
        assert len(roles["centers"]) == 2
        connector_start = (
            roles["centers"][0]["member_relative_offsets"][-1] + 1
        )
        connector_end = roles["centers"][1]["core_relative_offsets"][0] - 1
        assert connector_end - connector_start + 1 == connector_length



def _v12_price_rows(specs):
    return [
        {
            "idx": pos,
            "p1": float(p1),
            "p2": float(p2),
            "low": float(low),
            "high": float(high),
            "is_sure": True,
        }
        for pos, (p1, p2, low, high) in enumerate(specs, 1)
    ]


def _v12_visual_candidate(specs):
    rows = _v12_price_rows(specs)
    by_idx = {int(row["idx"]): row for row in rows}
    candidate = _legal_simple_walk_candidate(
        {"center_id": -1, "parent_trend_id": -1},
        list(by_idx),
        by_idx,
        0,
        len(rows),
    )
    assert candidate is not None
    _apply_visual_endpoint_fields(candidate, by_idx)
    candidate["favorable_move"] = _candidate_favorable_move(candidate, by_idx)
    return candidate


def _v12_mirror_specs(specs):
    return [(-p1, -p2, -high, -low) for p1, p2, low, high in specs]


def test_v12_l1_endpoint_rule_table_mirror_and_level_isolation():
    last_full = [
        (2762.02, 2749.38, 2749.38, 2762.02),
        (2749.38, 2758.75, 2735.66, 2758.75),
        (2758.75, 2751.12, 2751.12, 2758.75),
        (2751.12, 2785.75, 2751.12, 2785.75),
        (2785.75, 2730.22, 2730.22, 2785.75),
    ]
    first_full = [
        (4351.16, 4057.31, 4023.37, 4351.16),
        (4057.31, 4215.06, 4057.31, 4245.88),
        (4215.06, 4176.90, 4176.90, 4215.06),
        (4176.90, 4335.11, 4176.90, 4335.11),
        (4335.11, 4300.58, 4300.58, 4335.11),
    ]
    invalid = [
        (2891.71, 2939.37, 2891.71, 2939.37),
        (2939.37, 2926.33, 2923.93, 2939.37),
        (2926.33, 2946.79, 2926.33, 2946.79),
        (2946.79, 2918.28, 2918.28, 2946.79),
        (2918.28, 2954.56, 2918.28, 2954.56),
        (2954.56, 2916.52, 2916.52, 2954.56),
        (2916.52, 2944.70, 2916.52, 2944.70),
    ]
    l1_profile = PartitionRuleProfile(
        name="v12_l1_endpoint_guard",
        require_strict_long_endpoints=True,
        allow_first_segment_full_range_terminal_exception=True,
        allow_last_segment_full_range_initial_exception=True,
    )
    old_higher_profile = PartitionRuleProfile(
        name="unchanged_l2_endpoint_rule",
        require_strict_long_endpoints=True,
        allow_first_segment_full_range_terminal_exception=True,
    )
    for specs, expected in (
        (last_full, "last_segment_spans_full_range_initial_exception"),
        (first_full, "first_segment_spans_full_range_terminal_exception"),
    ):
        for source_specs in (specs, _v12_mirror_specs(specs)):
            candidate = _v12_visual_candidate(source_specs)
            assessed = assess_candidate(candidate, profile=l1_profile)
            assert assessed.valid
            assert assessed.endpoint_status == expected
    for source_specs in (invalid, _v12_mirror_specs(invalid)):
        assessed = assess_candidate(
            _v12_visual_candidate(source_specs),
            profile=l1_profile,
        )
        assert not assessed.valid
        assert assessed.reasons == ("long_walk_non_strict_endpoints",)

    first_candidate = _v12_visual_candidate(first_full)
    last_candidate = _v12_visual_candidate(last_full)
    assert assess_candidate(first_candidate, profile=old_higher_profile).valid
    assert not assess_candidate(last_candidate, profile=old_higher_profile).valid

    weak_three = {
        "segment_count": 3,
        "direction": "up",
        "favorable_move": 1.0,
        "strict_endpoint_extreme_score": 0,
    }
    strict_three = {**weak_three, "strict_endpoint_extreme_score": 2}
    weak_assessment = assess_candidate(weak_three, profile=l1_profile)
    strict_assessment = assess_candidate(strict_three, profile=l1_profile)
    assert weak_assessment.valid and strict_assessment.valid
    assert strict_assessment.score > weak_assessment.score

    endpoint_failure = {
        "status": "fail",
        "issue_types": ["endpoint_not_at_required_extremes"],
        "start_seg_idx": 4,
        "end_seg_idx": 10,
        "segment_count": 7,
        "endpoint_audit": {
            "start_is_strict_extreme": True,
            "end_is_strict_extreme": False,
            "end_shift_segments": 1,
        },
    }
    assert classify_final_walk_issue_severity(
        endpoint_failure, input_segment_count=20, base_level="L1"
    ) == "severe"
    for level in ("L0", "L2"):
        assert classify_final_walk_issue_severity(
            endpoint_failure, input_segment_count=20, base_level=level
        ) == "minor_endpoint_deviation"

    l2_rows = atoms([10, 2, 8, 4, 7, 3])
    l2_rows[1]["high"] = 11.0
    l2_by_idx = {int(row["idx"]): row for row in l2_rows}
    l2_decision = _solve_window_decision(
        list(l2_by_idx),
        segment_by_idx=l2_by_idx,
        strict_long_endpoints=True,
        use_visual_endpoints=True,
    )
    assert l2_decision is None
    l1_decision = _solve_window_decision(
        list(l2_by_idx),
        segment_by_idx=l2_by_idx,
        strict_long_endpoints=True,
        use_visual_endpoints=True,
        allow_l1_endpoint_exceptions=True,
    )
    assert l1_decision is not None
    assert l1_decision.block_endpoint_statuses == (
        "first_segment_spans_full_range_terminal_exception",
    )


def test_v12_real_l1_endpoint_failures_are_recut_with_exact_coverage(monkeypatch):
    specs = [
        (2939.82, 2878.19, 2878.19, 2939.82),
        (2878.19, 2906.11, 2878.19, 2906.11),
        (2906.11, 2891.71, 2891.71, 2906.11),
        (2891.71, 2939.37, 2891.71, 2939.37),
        (2939.37, 2926.33, 2923.93, 2939.37),
        (2926.33, 2946.79, 2926.33, 2946.79),
        (2946.79, 2918.28, 2918.28, 2946.79),
        (2918.28, 2954.56, 2918.28, 2954.56),
        (2954.56, 2916.52, 2916.52, 2954.56),
        (2916.52, 2944.70, 2916.52, 2944.70),
        (2944.70, 2930.54, 2930.54, 2956.02),
        (2930.54, 2953.14, 2930.54, 2953.14),
        (2953.14, 2888.18, 2888.18, 2953.14),
        (2888.18, 2916.64, 2888.18, 2929.83),
        (2916.64, 2876.84, 2876.84, 2918.52),
        (2876.84, 2892.10, 2876.84, 2894.73),
        (2892.10, 2832.40, 2832.40, 2892.10),
        (2832.40, 2882.74, 2832.40, 2882.74),
        (2882.74, 2881.66, 2873.56, 2895.07),
        (2881.66, 2914.31, 2881.66, 2927.61),
        (2914.31, 2894.13, 2894.13, 2922.33),
        (2894.13, 2926.41, 2894.13, 2926.41),
        (2926.41, 2891.09, 2891.09, 2926.41),
        (2891.09, 2917.45, 2891.09, 2922.56),
        (2917.45, 2907.56, 2901.04, 2917.45),
        (2907.56, 2930.13, 2904.05, 2930.13),
    ]
    rows = _v12_price_rows(specs)
    unit_ranges = [(1, 3, "down"), (4, 10, "up"), (11, 17, "down"), (18, 26, "up")]
    units = [
        {
            "final_unit_id": pos,
            "label": f"L1.{pos}",
            "source_layer": "stage1_original",
            "unit_type": "walk",
            "start_seg_idx": start,
            "end_seg_idx": end,
            "segment_indices": list(range(start, end + 1)),
            "segment_count": end - start + 1,
            "direction": direction,
        }
        for pos, (start, end, direction) in enumerate(unit_ranges)
    ]
    payload = {"base_level": "L1", "segments": rows, "final_units": units}
    before = audit_final_same_level_walks(payload)
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in before["failed_units"]] == [
        (4, 10), (11, 17)
    ]

    # This test owns the V12 endpoint repair result itself.  Keep the staged
    # ver8 comparison lane so V14's later whole-priority pass is covered only
    # by the dedicated V14 tests below.
    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    repaired = repair_final_same_level_walks(payload)
    assert repaired["audit"]["fail_count"] == 0
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in repaired["final_units"]] == [
        (1, 3), (4, 8), (9, 13), (14, 16), (17, 19), (20, 26)
    ]
    assert [
        index
        for row in repaired["final_units"]
        for index in row["segment_indices"]
    ] == list(range(1, 27))
    assert not any(row["unit_type"] == "boundary_pending" for row in repaired["final_units"])


def test_v12_l1_confirmed_weak_tail_is_not_converted_to_pending():
    rows = atoms([0, 3, 1, 5, 2, 4, 1, 3])
    by_idx = {int(row["idx"]): row for row in rows}
    source_unit = {
        "final_unit_id": 0,
        "source_layer": "stage1_original",
        "unit_type": "walk",
        "start_seg_idx": 1,
        "end_seg_idx": 7,
        "segment_indices": list(range(1, 8)),
        "segment_count": 7,
        "direction": "up",
    }
    units, repairs = _terminal_extreme_rebalance_final_units(
        [source_unit],
        segment_by_idx=by_idx,
        allow_l1_endpoint_exceptions=True,
    )
    assert [(row["start_seg_idx"], row["end_seg_idx"], row["unit_type"]) for row in units] == [
        (1, 7, "walk")
    ]
    assert not any(
        row.get("repair_type") == "terminal_real_extreme_boundary_pending"
        for row in repairs
    )


def test_v12_l1_failed_long_prefix_stays_visible_but_projection_blocked():
    rows = atoms([0, 10, 2, 8, 3, 7, 4, 6])
    unit = {
        "final_unit_id": 0,
        "source_layer": "split_walk_missing_directional_extrema",
        "unit_type": "walk",
        "start_seg_idx": 1,
        "end_seg_idx": 7,
        "segment_indices": list(range(1, 8)),
        "segment_count": 7,
        "direction": "up",
    }
    audit = {
        "unit_audits": [{
            "final_unit_id": 0,
            "status": "fail",
            "start_seg_idx": 1,
            "end_seg_idx": 7,
            "segment_count": 7,
            "issue_types": ["endpoint_not_at_required_extremes"],
            "endpoint_audit": {
                "start_is_strict_extreme": True,
                "end_is_strict_extreme": False,
                "end_shift_segments": 1,
            },
        }]
    }
    l1 = _normalize_boundary_units_after_fallback(
        [unit], audit=audit, input_segments=rows, input_level="L1"
    )
    assert l1[0]["unit_type"] == "walk"
    assert l1[0]["recursive_projection_blocked"] is True
    assert not any(row["unit_type"] == "boundary_pending" for row in l1)

    l2 = _normalize_boundary_units_after_fallback(
        [unit], audit=audit, input_segments=rows, input_level="L2"
    )
    assert l2[0].get("recursive_projection_blocked") is not True


def _v14_walk_unit(start, end, direction, *, unit_id=0):
    return {
        "final_unit_id": unit_id,
        "label": f"L1.{start}-{end}",
        "source_layer": "stage1_original",
        "unit_type": "walk",
        "start_seg_idx": start,
        "end_seg_idx": end,
        "segment_indices": list(range(start, end + 1)),
        "segment_count": end - start + 1,
        "direction": direction,
    }


def test_v14_l1_whole_priority_merges_legal_three_walks_and_real_113_121():
    artificial = atoms([0, 10, 4, 9, 3, 12, 6, 11, 5, 14])
    old_units = [
        _v14_walk_unit(1, 3, "up", unit_id=0),
        _v14_walk_unit(4, 6, "down", unit_id=1),
        _v14_walk_unit(7, 9, "up", unit_id=2),
    ]
    repaired = repair_final_same_level_walks(
        {"base_level": "L1", "segments": artificial, "final_units": old_units}
    )
    assert repaired["audit"]["fail_count"] == 0
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in repaired["final_units"]] == [(1, 9)]
    assert repaired["repairs"][-1]["repair_type"] == "l1_whole_priority_exact_cover"
    assert repaired["repairs"][-1]["rule_version"] == L1_WHOLE_PRIORITY_VERSION

    real_specs = [
        (2972.05, 3089.49, 2972.05, 3099.29),
        (3089.49, 3078.11, 3078.11, 3100.95),
        (3078.11, 3245.14, 3078.11, 3245.14),
        (3245.14, 3206.13, 3206.13, 3245.37),
        (3206.13, 3232.45, 3193.36, 3232.45),
        (3232.45, 3211.34, 3211.34, 3232.45),
        (3211.34, 3357.61, 3211.34, 3357.61),
        (3357.61, 3283.65, 3283.65, 3357.61),
        (3283.65, 3494.60, 3283.65, 3494.60),
    ]
    real_rows = _v12_price_rows(real_specs)
    for offset, row in enumerate(real_rows, start=113):
        row["idx"] = offset
    real_units = [
        _v14_walk_unit(113, 115, "up", unit_id=0),
        _v14_walk_unit(116, 118, "down", unit_id=1),
        _v14_walk_unit(119, 121, "up", unit_id=2),
    ]
    real = repair_final_same_level_walks(
        {"base_level": "L1", "segments": real_rows, "final_units": real_units}
    )
    assert real["audit"]["fail_count"] == 0
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in real["final_units"]] == [(113, 121)]


def test_v14_incremental_center_gate_matches_existing_l1_audit_examples():
    legal = atoms([0, 10, 4, 9, 3, 12, 6, 11, 5, 14])
    nine_member = atoms([0, 10, 4, 9, 4, 9, 4, 9, 4, 9, 4, 12])
    ddgg = atoms([80, 108, 98, 106, 100, 126, 110, 120, 107, 138])
    for rows, expected_issue in (
        (legal, None),
        (nine_member, "unresolved_upgrade_a_center_gte_9"),
        (ddgg, "unresolved_upgrade_b_ggdd_overlap"),
    ):
        candidates = build_l1_whole_candidates(rows)
        has_whole = any(
            candidate.end_offset == len(rows) - 1
            for candidate in candidates.get(0, [])
        )
        direction = "up" if rows[-1]["p2"] >= rows[0]["p1"] else "down"
        unit = _v14_walk_unit(1, len(rows), direction)
        audit = audit_final_same_level_walks(
            {"base_level": "L1", "segments": rows, "final_units": [unit]}
        )
        assert has_whole is (expected_issue is None)
        if expected_issue is None:
            assert audit["fail_count"] == 0
        else:
            assert expected_issue in audit["unit_audits"][0]["issue_types"]


def test_v14_exact_dp_ignores_old_cuts_and_preserves_level_confirmation_boundaries(monkeypatch):
    rows = atoms([0, 10, 4, 9, 3, 12, 6, 11, 5, 14])
    selected = solve_l1_whole_domain(rows)
    assert [(row.start_offset, row.end_offset) for row in selected or []] == [(0, 8)]

    old_units = [
        _v14_walk_unit(1, 3, "up", unit_id=0),
        _v14_walk_unit(4, 6, "down", unit_id=1),
        _v14_walk_unit(7, 9, "up", unit_id=2),
    ]
    unconfirmed = copy.deepcopy(rows)
    unconfirmed[4]["is_sure"] = False
    kept = repair_final_same_level_walks(
        {"base_level": "L1", "segments": unconfirmed, "final_units": old_units}
    )
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in kept["final_units"]] == [
        (1, 3), (4, 6), (7, 9)
    ]

    l2 = optimize_l1_whole_priority(
        {"base_level": "L2", "segments": rows},
        old_units,
    )
    assert [(row["start_seg_idx"], row["end_seg_idx"]) for row in l2["final_units"]] == [
        (1, 3), (4, 6), (7, 9)
    ]
    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    ver8 = repair_final_same_level_walks(
        {"base_level": "L1", "segments": rows, "final_units": old_units}
    )
    assert not any(
        row.get("repair_type") == "l1_whole_priority_exact_cover"
        for row in ver8["repairs"]
    )

    snapshot = {
        "final_units": [old_units[0]],
        "final_walks": [old_units[1]],
        "final_residuals": [old_units[2]],
        "fallback_repair": {
            "rules": {"l1_whole_priority": {"enabled": True}}
        },
    }
    _refresh_l1_final_unit_views(snapshot, input_level="L1")
    assert snapshot["final_walks"] == [old_units[0]]
    assert snapshot["final_residuals"] == []
    assert snapshot["final_boundary_pending_units"] == []


def _v15_center_shapes(rows, *, paired):
    first_direction = "up" if rows[0]["p2"] >= rows[0]["p1"] else "down"
    payload = rescan_l0_centers_within_preliminary_trends(
        rows,
        [{
            "normalized_trend_id": 0,
            "direction": first_direction,
            "start_seg_idx": rows[0]["idx"],
            "end_seg_idx": rows[-1]["idx"],
        }],
        paired_extension_members=paired,
    )
    return classify_l0_internal_center_shapes(payload)


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_v15_real_113_121_excludes_failed_pair_and_moves_leave(sign):
    specs = [
        (2972.05, 3089.49, 2972.05, 3099.29),
        (3089.49, 3078.11, 3078.11, 3100.95),
        (3078.11, 3245.14, 3078.11, 3245.14),
        (3245.14, 3206.13, 3206.13, 3245.37),
        (3206.13, 3232.45, 3193.36, 3232.45),
        (3232.45, 3211.34, 3211.34, 3232.45),
        (3211.34, 3357.61, 3211.34, 3357.61),
        (3357.61, 3283.65, 3283.65, 3357.61),
        (3283.65, 3494.60, 3283.65, 3494.60),
    ]
    if sign < 0:
        specs = _v12_mirror_specs(specs)
    rows = _v12_price_rows(specs)
    for idx, row in enumerate(rows, start=113):
        row["idx"] = idx

    legacy = _v15_center_shapes(rows, paired=False)["centers"][0]
    paired = _v15_center_shapes(rows, paired=True)["centers"][0]
    assert legacy["segment_indices"] == [116, 117, 118, 119]
    assert legacy["leave_seg_idx"] == 120
    assert paired["segment_indices"] == [116, 117, 118]
    assert paired["leave_seg_idx"] == 119
    if sign > 0:
        assert paired["zg"] == pytest.approx(3232.45)
        assert paired["gg"] == pytest.approx(3245.37)

    direction = "up" if sign > 0 else "down"
    audit = audit_final_same_level_walks(
        {
            "base_level": "L1",
            "segments": rows,
            "final_units": [_v14_walk_unit(113, 121, direction)],
        }
    )
    assert audit["fail_count"] == 0
    assert audit["unit_audits"][0]["centers"][0]["segment_indices"] == [116, 117, 118]


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_v15_pairs_commit_together_tail_stays_leave_and_nine_is_hard(sign):
    def signed(points):
        return [sign * value for value in points]

    pair_rows = atoms(signed([0, 10, 4, 9, 5, 12, 9, 15]))
    pair_center = _v15_center_shapes(pair_rows, paired=True)["centers"][0]
    assert pair_center["segment_indices"] == [2, 3, 4, 5, 6]
    assert pair_center["leave_seg_idx"] == 7

    single_tail_rows = atoms(signed([0, 10, 4, 9, 5, 12]))
    single_tail = _v15_center_shapes(single_tail_rows, paired=True)["centers"][0]
    assert single_tail["segment_indices"] == [2, 3, 4]
    assert single_tail["leave_seg_idx"] == 5

    nine_rows = atoms(signed([0, 10, 4, 9, 5, 12, 9, 13, 5, 14, 9, 15]))
    nine_center = _v15_center_shapes(nine_rows, paired=True)["centers"][0]
    assert nine_center["segment_indices"] == list(range(2, 11))
    assert nine_center["segment_count"] == 9
    assert nine_center["leave_seg_idx"] == 11
    fast = build_l1_whole_candidates(nine_rows)
    assert not any(
        candidate.end_offset == len(nine_rows) - 1
        for candidate in fast.get(0, [])
    )
    direction = "up" if sign > 0 else "down"
    audit = audit_final_same_level_walks(
        {
            "base_level": "L1",
            "segments": nine_rows,
            "final_units": [_v14_walk_unit(1, len(nine_rows), direction)],
        }
    )
    assert "unresolved_upgrade_a_center_gte_9" in audit["unit_audits"][0]["issue_types"]


def test_v15_fast_slow_candidate_agree_and_legacy_levels_stay_unpaired(monkeypatch):
    cases = [
        atoms([0, 10, 4, 9, 5, 12, 9, 15]),
        atoms([0, 10, 4, 9, 5, 12]),
        atoms([0, 10, 4, 9, 5, 12, 9, 13, 5, 14, 9, 15]),
    ]
    for rows in cases:
        direction = "up"
        fast_has_whole = any(
            candidate.end_offset == len(rows) - 1
            for candidate in build_l1_whole_candidates(rows).get(0, [])
        )
        audit = audit_final_same_level_walks(
            {
                "base_level": "L1",
                "segments": rows,
                "final_units": [_v14_walk_unit(1, len(rows), direction)],
            }
        )
        assert fast_has_whole is (audit["fail_count"] == 0)

    real_rows = _v12_price_rows([
        (2972.05, 3089.49, 2972.05, 3099.29),
        (3089.49, 3078.11, 3078.11, 3100.95),
        (3078.11, 3245.14, 3078.11, 3245.14),
        (3245.14, 3206.13, 3206.13, 3245.37),
        (3206.13, 3232.45, 3193.36, 3232.45),
        (3232.45, 3211.34, 3211.34, 3232.45),
        (3211.34, 3357.61, 3211.34, 3357.61),
        (3357.61, 3283.65, 3283.65, 3357.61),
        (3283.65, 3494.60, 3283.65, 3494.60),
    ])
    assert _v15_center_shapes(real_rows, paired=False)["centers"][0]["segment_count"] == 4
    l2 = audit_final_same_level_walks(
        {
            "base_level": "L2",
            "segments": real_rows,
            "final_units": [_v14_walk_unit(1, 9, "up")],
        }
    )
    assert l2["unit_audits"][0]["centers"][0]["segment_count"] == 4

    producer = classify_l0_same_level_walks(real_rows, base_level="L1")
    assert producer["rules"]["paired_extension_members"] is True
    assert producer["parent_internal"]["rules"]["extension_membership"].startswith("complete_consecutive")
    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    legacy = classify_l0_same_level_walks(real_rows, base_level="L1")
    assert legacy["rules"]["paired_extension_members"] is False
    assert legacy["parent_internal"]["rules"]["extension_membership"] == "each_next_segment_individually_overlaps_fixed_zd_zg"


@pytest.mark.parametrize("points", [
    [0,10,4,9,4,9,4,9,4,9,4,12],
    [0,10,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,12],
    [0,10,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,12],
    [0,10,4,9,5,15,12,14,12,14,12,14,12,14,12,18],
    [0,10,4,9,5,15,12,14,12,14,12,14,12,14,12,14,12,14,12,14,12,14,12,18],
])
def test_v9_role_aware_nine_prefilter_matches_complete_v2(points):
    rows = normalize_source(atoms(points))
    fast, fast_diagnostics = build_candidates(rows, use_nine_shortcut=True)
    slow, slow_diagnostics = build_candidates(rows, use_nine_shortcut=False)
    key = lambda candidates: {
        (start, int(candidate["end_offset"]))
        for start, values in candidates.items()
        for candidate in values
    }
    assert key(fast) == key(slow)
    assert fast_diagnostics["nine_shortcut_enabled"]
    assert not slow_diagnostics["nine_shortcut_enabled"]


def test_true_ggdd_overlap_not_forgiven(source):
    rows=[r for r in source if 4739<=r['idx']<=4751]
    by={r['idx']:r for r in rows}
    assert 'center_dd_gg_overlap' in _l0_v2_hard_structure_violations({'segment_indices':list(by)},segment_by_idx=by)
    candidates,_=build_candidates(rows)
    assert not any(c['end_offset']==12 for c in candidates.get(0,[]))


def test_v9_ddgg_policy_keeps_both_overlap_members_and_legacy_absorption():
    source = json.loads(FIXTURE.read_text(encoding="utf-8"))["segments"]
    rows = normalize_source([r for r in source if 5307 <= r["idx"] <= 5325])
    by = {r["idx"]: r for r in rows}
    candidate = {"segment_indices": list(by)}

    legacy_roles = _detect_complete_walk_internal_centers_v2(rows, policy="legacy")
    assert legacy_roles["candidate_selection"]["selected_relative_start"] == 5
    assert _l0_v2_hard_structure_violations(
        candidate,
        segment_by_idx=by,
        policy="legacy",
    ) == []

    ver9_roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    assert "center_dd_gg_overlap" in ver9_roles["protected_structure_violations"]
    assert "center_dd_gg_overlap" in _l0_v2_hard_structure_violations(
        candidate,
        segment_by_idx=by,
        policy="ver9",
    )

    candidates, diagnostics = build_candidates(rows)
    assert not any(
        int(candidate["start_offset"]) == 0
        and int(candidate["end_offset"]) == len(rows) - 1
        for values in candidates.values()
        for candidate in values
    )
    assert diagnostics["candidate_rejection_counts"]["center_dd_gg_overlap"] > 0


@pytest.mark.parametrize("entry_segment_count", [1, 3, 5, 7, 11])
def test_v9_initial_center_accepts_unbounded_odd_entry_prefix(entry_segment_count):
    roles = _detect_complete_walk_internal_centers_v2(
        entry_then_first_core(entry_segment_count),
        policy="ver9",
    )
    selection = roles["candidate_selection"]
    assert selection["strategy"] == "earliest_hard_clean_role_interpretation_v4"
    assert selection["selected_relative_start"] == entry_segment_count
    assert selection["entry_relative_offsets"] == list(range(entry_segment_count))
    assert selection["selected_core_relative_offsets"] == list(
        range(entry_segment_count, entry_segment_count + 3)
    )


def test_v9_cross_boundary_core_cannot_be_skipped_for_later_score(source):
    rows = [r for r in source if 5307 <= r["idx"] <= 5315]
    roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    selection = roles["candidate_selection"]
    candidate_starts = [
        int(candidate["relative_start"])
        for candidate in selection["candidates"]
    ]
    assert candidate_starts[:2] == [1, 3]
    assert selection["candidates"][1]["role_order_score"] > selection["candidates"][0]["role_order_score"]
    assert selection["selected_relative_start"] == 1
    assert selection["selected_core_relative_offsets"] == [1, 2, 3]
    assert selection["selected_core_fixed_bounds"] == {
        "zd": pytest.approx(4092.68),
        "zg": pytest.approx(4107.39),
    }


@pytest.mark.parametrize("end", [5340, 5342])
def test_v9_real_first_center_stays_fixed_when_later_candidates_are_appended(source, end):
    rows = [r for r in source if 5326 <= r["idx"] <= end]
    roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    selection = roles["candidate_selection"]
    assert selection["selected_relative_start"] == 1
    assert [rows[offset]["idx"] for offset in selection["selected_core_relative_offsets"]] == [
        5327,
        5328,
        5329,
    ]
    assert selection["selected_core_fixed_bounds"] == {
        "zd": pytest.approx(4071.46),
        "zg": pytest.approx(4079.52),
    }


def test_v9_hard_protection_does_not_rewrite_first_core_identity(source):
    rows = [r for r in source if 5307 <= r["idx"] <= 5325]
    roles = _detect_complete_walk_internal_centers_v2(rows, policy="ver9")
    selection = roles["candidate_selection"]
    assert "center_dd_gg_overlap" in roles["protected_structure_violations"]
    assert selection["selected_relative_start"] == 1
    assert roles["centers"][0]["core_relative_offsets"] == [1, 2, 3]
    assert [rows[offset]["idx"] for offset in roles["centers"][0]["core_relative_offsets"]] == [
        5308,
        5309,
        5310,
    ]


def test_v9_absorption_accepts_one_later_set_covering_both_pair_sides():
    conflict_pair = (
        {"member_relative_offsets": [1, 2, 3]},
        {"member_relative_offsets": [7, 8, 9]},
    )
    later_chain = [
        {
            "member_relative_offsets": [1, 2, 3, 7, 8, 9, 10],
            "extension_relative_offsets": [9, 10],
        }
    ]
    assert _v2_later_chain_contains_ddgg_pairs([conflict_pair], later_chain)
    assert not _v2_later_chain_contains_ddgg_pairs(
        [conflict_pair],
        [{"member_relative_offsets": [1, 2, 3, 7, 8]}],
    )


@pytest.mark.parametrize("start,end", [(5307, 5325), (5326, 5340)])
def test_fast_and_slow_candidate_sets_equal_on_center_fix_windows(source, start, end):
    rows = [r for r in source if start <= r["idx"] <= end]
    fast, _ = build_candidates(rows, use_nine_shortcut=True)
    slow, _ = build_candidates(rows, use_nine_shortcut=False)
    key = lambda cs: {
        (i, c["end_offset"])
        for i, values in cs.items()
        for c in values
    }
    assert key(fast) == key(slow)


def test_ggdd_touch_and_tiny_overlap_are_hard():
    rows=atoms([0,2,1,3,2,4])
    by={r['idx']:r for r in rows}
    centers=[{'member_global_indices':[1,2,3]}, {'member_global_indices':[4,5]}]
    assert 'center_dd_gg_overlap' in _walk_structure_violations(list(by),by,source_centers=centers)
    # Exact touching and a very small overlap are both forbidden; no epsilon.
    by[4]['low']=3.0;by[5]['low']=3.0
    assert 'center_dd_gg_overlap' in _walk_structure_violations(list(by),by,source_centers=centers)
    by[4]['low']=3.0+1e-9;by[5]['low']=3.0+1e-9
    assert 'center_dd_gg_overlap' not in _walk_structure_violations(list(by),by,source_centers=centers)


def test_shortcut_never_removes_parser_legal_windows():
    rng=random.Random(9031)
    for trial in range(30):
        points=[100.0]
        for i in range(24):
            points.append(points[-1]+(1 if i%2==0 else -1)*rng.randint(1,15))
        rows=normalize_source(atoms(points)); index=NineMemberWitnessIndex(rows)
        for start in range(len(rows)):
            for end in range(start+10,min(start+23,len(rows)),2):
                witness=index.witness(start,end)
                if witness:
                    parsed=_detect_complete_walk_internal_centers_v2(rows[start:end+1])
                    assert 'center_segment_count_gte_9' in parsed['protected_structure_violations'],(trial,start,end,witness)


def test_fast_and_slow_candidate_sets_equal_on_real_window(source):
    rows=[r for r in source if 4300<=r['idx']<=4420]
    fast,_=build_candidates(rows,use_nine_shortcut=True)
    slow,_=build_candidates(rows,use_nine_shortcut=False)
    key=lambda cs:{(i,c['end_offset']) for i,vs in cs.items() for c in vs}
    assert key(fast)==key(slow)


def test_unabsorbable_ddgg_prefilter_preserves_complete_real_candidates(source):
    rows = normalize_source([row for row in source if 5300 <= row["idx"] <= 5399])
    context = L0ThirdBspContext(normalize_source(source))
    options = dict(third_bsp_context=context, apply_third_bsp_gate=True)
    fast, diagnostics = build_candidates(rows, use_nine_shortcut=True, **options)
    slow, slow_diagnostics = build_candidates(rows, use_nine_shortcut=False, **options)
    assert fast == slow
    witnesses = diagnostics["sample_unabsorbable_ddgg_witnesses"]
    assert witnesses
    assert diagnostics["unabsorbable_ddgg_shortcut_enabled"]
    assert not slow_diagnostics["unabsorbable_ddgg_shortcut_enabled"]
    for witness in witnesses:
        left = witness["left_member_offsets"]
        assert left[1] - left[0] + 1 >= 9


def test_source_immutable_and_edges_explicit(source):
    rows=copy.deepcopy(source[:60]);rows[-1]['is_sure']=False
    original=copy.deepcopy(rows)
    result=classify_l0_whole_priority(rows)
    assert rows==original
    assert result['final_units'][0]['unit_type']=='historical_prefix_residual'
    assert result['final_units'][-1]['unit_type']=='boundary_pending'
    flat=[idx for u in result['final_units'] for idx in u['segment_indices']]
    assert flat==[r['idx'] for r in rows]


def test_all_unconfirmed_and_empty():
    rows=atoms([0,3,1,4])
    for r in rows:r['is_sure']=False
    assert ranges(classify_l0_whole_priority(rows))==[(1,3,'boundary_pending')]
    assert classify_l0_whole_priority([])['final_units']==[]


@pytest.mark.parametrize('mutation',[
    lambda r:r[1].update(idx=r[0]['idx']),
    lambda r:r[0].update(p1=float('nan')),
    lambda r:r[0].update(direction='down'),
    lambda r:r[0].update(is_sure='false'),
])
def test_bad_input_fails_closed(mutation):
    rows=atoms([0,3,1,4]);mutation(rows)
    with pytest.raises(ValueError):normalize_source(rows)


def test_default_dispatch_and_v8_escape_hatch(source,monkeypatch):
    rows=source[:36]
    monkeypatch.setenv('CHAN_L0_RULESET','ver9')
    assert classify_l0_same_level_walks(rows)['rule_version']==RULE_VERSION
    monkeypatch.setenv('CHAN_L0_RULESET','ver8')
    got=classify_l0_same_level_walks(rows)
    expected=classify_l0_same_level_walks_v8(rows)
    assert ranges(got)==ranges(expected)
    assert 'rule_version' not in got


def test_v9_legacy_repair_cannot_recut(source):
    from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks
    payload=classify_l0_whole_priority(source[5396:5409])
    fixed=repair_final_same_level_walks(payload)
    assert ranges(fixed)==ranges(payload)
    assert fixed['repairs']==[]
    assert fixed['after_audit']['fail_count']==0


def test_config_in_revision(monkeypatch):
    from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
    monkeypatch.setenv('CHAN_L0_RULESET','ver9');monkeypatch.setenv('CHAN_L0_ENDPOINT_POLICY','legacy_compatible')
    first=sidepath_algorithm_revision()
    monkeypatch.setenv('CHAN_L0_ENDPOINT_POLICY','strict')
    assert sidepath_algorithm_revision()!=first
    monkeypatch.setenv('CHAN_L0_ENDPOINT_POLICY','legacy_compatible');monkeypatch.setenv('CHAN_L0_RULESET','ver8')
    assert sidepath_algorithm_revision()!=first


def test_full_fixture_no_gap_and_all_walks_pass(source):
    from chan_recursive_engine.pipeline.final_walk_repair import repair_final_same_level_walks
    payload=classify_l0_whole_priority(source)
    assert payload['whole_priority_diagnostics']['objective']['unresolved_segments']==0
    assert payload['whole_priority_diagnostics']['manual_labels_used'] is False
    assert len(payload['final_walks'])<1063  # diagnostic regression, not a human-target count
    audit=repair_final_same_level_walks(payload)
    assert audit['after_audit']['fail_count']==0
    flat=[idx for r in payload['final_units'] for idx in r['segment_indices']]
    assert flat==list(range(1,5728))
    assert sum(r['segment_count'] for r in payload['final_units'] if r['unit_type']=='boundary_pending')==2


def test_higher_level_suffix_singleton_is_quarantined_not_published():
    from chan_recursive_engine.pipeline.same_level_recursive import _quarantine_v9_exposed_suffix_singleton
    rows=atoms([0,10,2,11,3,12,4,13,5])
    rows[-1]['is_sure']=False
    def unit(a,b,kind='walk',**extra):
        return {'final_unit_id':a,'label':str(a),'unit_type':kind,'start_seg_idx':a,'end_seg_idx':b,
                'segment_indices':list(range(a,b+1)),'segment_count':b-a+1,
                'direction':'up' if rows[b-1]['p2']>rows[a-1]['p1'] else 'down',**extra}
    units=[unit(1,3),unit(4,4,ggdd_single_segment_turn=True),unit(5,7),unit(8,8,'boundary_pending')]
    before=copy.deepcopy(units)
    result=_quarantine_v9_exposed_suffix_singleton(units,rows)
    assert units==before
    assert [(r['start_seg_idx'],r['end_seg_idx'],r['unit_type']) for r in result]==[(1,3,'walk'),(4,8,'boundary_pending')]
    assert len(result[-1]['boundary_pending_original_units'])==3
    assert [i for u in result for i in u['segment_indices']]==list(range(1,9))


def test_v9_append_recomputes_and_matches_cold_prefix(source,monkeypatch):
    from chan_recursive_engine.production_api import build_authoritative_sidepath_outcome
    monkeypatch.setenv('CHAN_L0_RULESET','ver9')
    monkeypatch.setenv('CHAN_L0_ENDPOINT_POLICY','legacy_compatible')
    builder=lambda *args,**kwargs:{'manifest':{}}
    first=build_authoritative_sidepath_outcome(source[:90],symbol='XAUUSD',builder=builder)
    append=build_authoritative_sidepath_outcome(source[:120],symbol='XAUUSD',previous_state=first['next_state'],builder=builder)
    cold=build_authoritative_sidepath_outcome(source[:120],symbol='XAUUSD',force_full=True,builder=builder)
    assert append['update_mode']=='forced_full_recompute'
    assert append['diagnostics']['reason']=='ver9_global_whole_priority_full_snapshot'
    for left,right in zip(append['report']['levels'],cold['report']['levels']):
        assert ranges(left['payload'])==ranges(right['payload'])


def test_bad_rule_configuration_rejected(monkeypatch):
    from chan_recursive_engine.pipeline.l0_whole_priority import selected_l0_ruleset,selected_endpoint_policy
    monkeypatch.setenv('CHAN_L0_RULESET','typo')
    with pytest.raises(ValueError):selected_l0_ruleset()
    monkeypatch.setenv('CHAN_L0_ENDPOINT_POLICY','lenient')
    with pytest.raises(ValueError):selected_endpoint_policy()


def _v16_real_bsp_rows():
    rows = _v12_price_rows([
        (2928.98, 2883.46, 2881.50, 2928.98),
        (2883.46, 2893.10, 2883.46, 2897.51),
        (2893.10, 2878.66, 2878.66, 2893.10),
        (2878.66, 2922.54, 2878.66, 2922.54),
        (2922.54, 2905.79, 2905.79, 2922.54),
        (2905.79, 2939.82, 2905.79, 2939.82),
        (2939.82, 2878.19, 2878.19, 2939.82),
    ])
    return rows


def test_v16_real_reverse_third_buy_recuts_two_walks_and_one_unfinished_tail():
    rows = _v16_real_bsp_rows()
    old = _v14_walk_unit(1, 7, "down")
    audit = audit_final_same_level_walks(
        {"base_level": "L1", "segments": rows, "final_units": [old]}
    )
    assert audit["unit_audits"][0]["issue_types"] == [
        L1_THIRD_BSP_REQUIRED_CUT
    ]
    event = audit["unit_audits"][0]["third_bsp_events"][0]
    assert (event["leave_global_idx"], event["confirm_global_idx"]) == (4, 5)
    assert event["center_core_global_indices"] == [2, 3, 4]

    pending = {
        **old,
        "unit_type": "boundary_pending",
        "source_layer": "uncovered_edge_or_gap_residual",
        "is_sure": False,
    }
    repaired = repair_final_same_level_walks(
        {"base_level": "L1", "segments": rows, "final_units": [pending]}
    )
    assert ranges(repaired) == [
        (1, 3, "walk"),
        (4, 6, "walk"),
        (7, 7, "boundary_pending"),
    ]
    assert repaired["audit"]["fail_count"] == 0
    assert repaired["audit"]["pending_count"] == 1

    result = _classify_recursive_level(rows, symbol="XAUUSD", level_name="L1")
    assert ranges(result["payload"]) == [
        (1, 3, "walk"),
        (4, 6, "walk"),
        (7, 7, "boundary_pending"),
    ]
    assert len(result["formal_next_segments"]) == 2
    assert result["validation"]["projected_count_matches_final_walks"] is True
    assert result["validation"]["skipped_nonprojectable_walk_count"] == 0


def test_v16_new_source_recomputes_tail_and_reverse_buy_sell_are_mirrored():
    base_specs = [
        (2928.98, 2883.46, 2881.50, 2928.98),
        (2883.46, 2893.10, 2883.46, 2897.51),
        (2893.10, 2878.66, 2878.66, 2893.10),
        (2878.66, 2922.54, 2878.66, 2922.54),
        (2922.54, 2905.79, 2905.79, 2922.54),
        (2905.79, 2939.82, 2905.79, 2939.82),
        (2939.82, 2878.19, 2878.19, 2939.82),
    ]
    for specs, direction in (
        (base_specs, "down"),
        (_v12_mirror_specs(base_specs), "up"),
    ):
        rows = _v12_price_rows(specs)
        whole = _v14_walk_unit(1, 7, direction)
        candidates = build_l1_whole_candidates(rows, confirmation_rows=rows)
        assert not any(row.end_offset == 6 for row in candidates.get(0, []))
        audit = audit_final_same_level_walks(
            {"base_level": "L1", "segments": rows, "final_units": [whole]}
        )
        assert L1_THIRD_BSP_REQUIRED_CUT in audit["unit_audits"][0]["issue_types"]

    five = _v16_real_bsp_rows()[:5]
    five_pending = {
        **_v14_walk_unit(1, 5, "down"),
        "unit_type": "boundary_pending",
        "source_layer": "uncovered_edge_or_gap_residual",
        "is_sure": False,
    }
    five_result = repair_final_same_level_walks(
        {"base_level": "L1", "segments": five, "final_units": [five_pending]}
    )
    assert ranges(five_result) == [
        (1, 3, "walk"),
        (4, 5, "boundary_pending"),
    ]
    extended = _v16_real_bsp_rows()
    for p1, p2 in ((2878.19, 2910.00), (2910.00, 2860.00)):
        extended.append({
            "idx": len(extended) + 1,
            "p1": p1,
            "p2": p2,
            "low": min(p1, p2),
            "high": max(p1, p2),
            "is_sure": True,
            "direction": "up" if p2 > p1 else "down",
        })
    eight_pending = {
        **_v14_walk_unit(1, 8, "down"),
        "unit_type": "boundary_pending",
        "source_layer": "uncovered_edge_or_gap_residual",
        "is_sure": False,
    }
    eight_result = repair_final_same_level_walks(
        {
            "base_level": "L1",
            "segments": extended[:8],
            "final_units": [eight_pending],
        }
    )
    assert ranges(eight_result) == [
        (1, 3, "walk"),
        (4, 6, "walk"),
        (7, 8, "boundary_pending"),
    ]

    pending = {
        **_v14_walk_unit(1, 9, "down"),
        "unit_type": "boundary_pending",
        "source_layer": "uncovered_edge_or_gap_residual",
        "is_sure": False,
    }
    recomputed = repair_final_same_level_walks(
        {"base_level": "L1", "segments": extended, "final_units": [pending]}
    )
    assert ranges(recomputed) == [
        (1, 3, "walk"),
        (4, 6, "walk"),
        (7, 9, "walk"),
    ]


def test_v16_same_direction_return_touch_and_confirmation_state_are_hard_facts():
    rows = atoms([0, 10, 4, 9, 5, 12, 10, 14, 9, 15])
    center = {
        "core_segment_indices": [2, 3, 4],
        "segment_indices": [2, 3, 4],
        "zd": 5.0,
        "zg": 9.0,
    }
    context = L1ThirdBspContext(rows)
    before_return = context.evaluate(
        candidate_rows=rows[:7], centers=[center], walk_direction="up"
    )
    assert before_return["violations"] == []
    returned = context.evaluate(
        candidate_rows=rows, centers=[center], walk_direction="up"
    )
    assert returned["violations"] == [L1_THIRD_BSP_RETURN_TO_CENTER]
    assert returned["return_events"][0]["return_global_idx"] == 8
    assert returned["return_events"][0]["return_price"] == pytest.approx(9.0)

    boundary_confirmation = copy.deepcopy(rows)
    boundary_confirmation[5]["low"] = 9.0
    boundary_confirmation[5]["p2"] = 9.0
    assert L1ThirdBspContext(boundary_confirmation).evaluate(
        candidate_rows=boundary_confirmation,
        centers=[center],
        walk_direction="up",
    )["events"] == []

    unconfirmed = copy.deepcopy(rows)
    unconfirmed[5]["is_sure"] = False
    assert L1ThirdBspContext(unconfirmed).evaluate(
        candidate_rows=unconfirmed,
        centers=[center],
        walk_direction="up",
    )["events"] == []


def test_v16_l1_bsp_isolated_from_l0_l2_and_ver8_and_keeps_false_lifecycle(
    monkeypatch,
):
    rows = _v16_real_bsp_rows()
    whole = _v14_walk_unit(1, 7, "down")
    l2 = audit_final_same_level_walks(
        {"base_level": "L2", "segments": rows, "final_units": [whole]}
    )
    assert L1_THIRD_BSP_REQUIRED_CUT not in l2["unit_audits"][0]["issue_types"]

    unconfirmed = copy.deepcopy(rows)
    unconfirmed[4]["is_sure"] = False
    producer = classify_l0_same_level_walks(unconfirmed, base_level="L1")
    assert next(row for row in producer["segments"] if row["idx"] == 5)["is_sure"] is False

    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    legacy = audit_final_same_level_walks(
        {"base_level": "L1", "segments": rows, "final_units": [whole]}
    )
    assert L1_THIRD_BSP_REQUIRED_CUT not in legacy["unit_audits"][0]["issue_types"]
    root = audit_final_same_level_walks(
        {"base_level": "L0", "segments": rows, "final_units": [whole]}
    )
    assert L1_THIRD_BSP_REQUIRED_CUT not in root["unit_audits"][0]["issue_types"]

def test_v16_bsp_mixed_endpoint_and_net_direction_failure_is_repartitioned():
    # Actual full-run 629-643: the middle 632-636 walk has all three issues.
    rows = _v12_price_rows([
        (4029.08, 4119.06, 4029.08, 4119.06),
        (4119.06, 4020.92, 4020.92, 4119.06),
        (4020.92, 4078.7, 4020.92, 4078.7),
        (4078.7, 4018.72, 4018.72, 4078.7),
        (4018.72, 4106.19, 4018.72, 4106.19),
        (4106.19, 4065.32, 4065.32, 4106.19),
        (4065.32, 4303.86, 4065.32, 4303.86),
        (4303.86, 4223.0, 4223.0, 4303.86),
        (4223.0, 4358.19, 4223.0, 4358.19),
        (4358.19, 4313.07, 4313.07, 4358.19),
        (4313.07, 4395.06, 4313.07, 4395.06),
        (4395.06, 4356.46, 4356.46, 4434.9),
        (4356.46, 4400.61, 4356.46, 4400.61),
        (4400.61, 4359.99, 4359.99, 4400.61),
        (4359.99, 4423.92, 4359.99, 4423.92),
    ])
    units = [_v14_walk_unit(1, 3, "up"), _v14_walk_unit(4, 8, "down"),
             _v14_walk_unit(9, 15, "up")]
    payload = {"base_level": "L1", "segments": rows, "final_units": units}
    before = audit_final_same_level_walks(payload)
    assert set(before["failed_units"][0]["issue_types"]) == {
        L1_THIRD_BSP_REQUIRED_CUT, "endpoint_not_at_required_extremes",
        "net_direction_mismatch",
    }
    repaired = optimize_l1_whole_priority(payload, units, baseline_audit=before)
    assert repaired["audit"]["fail_count"] == 0
    assert all(u["unit_type"] == "walk" for u in repaired["final_units"])
    assert [i for u in repaired["final_units"] for i in u["segment_indices"]] == list(range(1, 16))
    assert repaired["diagnostics"]["rejected_domain_count"] == 0
    # Real source uncertainty and an explicit projection block stay boundaries.
    for blocked in (False, True):
        guarded = copy.deepcopy(payload)
        if blocked:
            guarded["final_units"][1]["recursive_projection_blocked"] = True
        else:
            guarded["segments"][4]["is_sure"] = False
        result = optimize_l1_whole_priority(guarded, guarded["final_units"])
        assert any(u["start_seg_idx"] == 4 and u["end_seg_idx"] == 8
                   for u in result["final_units"])


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_v17_l1_same_cluster_role_b_is_formal_and_mirrored(sign):
    points = [sign * value for value in [0, 10, 4, 9, 4, 9, 4, 9, 4, 9, 4, 12]]
    rows = atoms(points)
    selected = solve_l1_whole_domain(rows, confirmation_rows=rows)
    assert selected is not None and [(row.start_offset, row.end_offset) for row in selected] == [(0, 10)]
    roles = selected[0].role_facts
    assert roles["strategy"] == "same_cluster_v2_role_reinterpretation"
    assert roles["role_reallocation_applied"] is True
    assert roles["preferred_structure_violations"] == ["center_segment_count_gte_9"]
    assert roles["protected_structure_violations"] == []
    assert roles["centers"][0]["core_segment_indices"] == [4, 5, 6]
    assert roles["centers"][0]["segment_indices"] == list(range(4, 11))

    unit = _v14_walk_unit(1, 11, "up" if sign > 0 else "down")
    audit = audit_final_same_level_walks(
        {"base_level": "L1", "segments": rows, "final_units": [unit]}
    )
    assert audit["fail_count"] == 0
    assert audit["unit_audits"][0]["center_source"] == (
        "same_cluster_v2_role_reinterpretation"
    )
    assert audit["unit_audits"][0]["centers"][0]["core_segment_indices"] == [4, 5, 6]
    assert audit["unit_audits"][0]["upgrade_b_group_ids"] == []

    forced_bad_baseline = {
        "fail_count": 1,
        "unit_audits": [{
            "start_seg_idx": 1,
            "end_seg_idx": 11,
            "status": "fail",
            "issue_types": ["entry_contains_complete_center"],
        }],
    }
    replaced = optimize_l1_whole_priority(
        {"base_level": "L1", "segments": rows, "final_units": [unit]},
        [unit],
        baseline_audit=forced_bad_baseline,
    )
    assert replaced["repairs"]
    assert replaced["final_units"][0]["source_layer"] == "l1_whole_priority_v17"
    assert replaced["audit"]["fail_count"] == 0

    recursive = _classify_recursive_level(rows, symbol="XAUUSD", level_name="L1")
    assert ranges(recursive["payload"]) == [(1, 11, "walk")]
    assert len(recursive["formal_next_segments"]) == 1
    assert recursive["validation"]["projected_count_matches_final_walks"] is True


def test_v17_l1_role_c_cannot_hide_complete_center_and_legacy_is_isolated(monkeypatch):
    rows = atoms([0, 10, 4, 9, 4, 9, 4, 9, 4, 9, 4, 12])

    def allow_only_c(centers):
        first_core = (centers[0].get("core_relative_offsets") or [-1])[0]
        return [] if int(first_core) == 5 else ["test_reject_non_c_interpretation"]

    c_roles = _detect_complete_walk_internal_centers_v2(
        rows,
        policy="ver9",
        protect_terminal_complete_center=True,
        interpretation_validator=allow_only_c,
    )
    assert c_roles["candidate_selection"]["selected_relative_start"] == 5
    assert c_roles["candidate_selection"]["selected_interpretation_hard_clean"] is False
    assert "entry_contains_complete_center" in c_roles["protected_structure_violations"]
    assert c_roles["entry_center_witnesses"][0]["core_relative_offsets"] == [1, 2, 3]

    tail_rows = atoms([0, 7, 2, 5, -5, -1, -4, 11, 0, 8, -2, 9])
    tail_parent = [{
        "normalized_trend_id": 0,
        "trend_id": 0,
        "direction": "up",
        "start_seg_idx": 1,
        "end_seg_idx": 11,
    }]
    tail_preferred = classify_l0_internal_center_shapes(
        rescan_l0_centers_within_preliminary_trends(
            tail_rows,
            tail_parent,
            paired_extension_members=True,
        )
    )["centers"]
    tail_roles = select_l1_complete_walk_roles(
        tail_rows,
        preferred_centers=tail_preferred,
        confirmation_rows=tail_rows,
    )
    assert tail_roles["valid"] is False
    assert "terminal_leave_contains_complete_center" in tail_roles[
        "protected_structure_violations"
    ]

    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    legacy = audit_final_same_level_walks(
        {"base_level": "L1", "segments": rows, "final_units": [_v14_walk_unit(1, 11, "up")]}
    )
    assert legacy["unit_audits"][0]["l1_complete_walk_role_facts"] is None
    assert legacy["unit_audits"][0]["centers"][0]["core_segment_indices"] == [2, 3, 4]

    l2 = audit_final_same_level_walks(
        {"base_level": "L2", "segments": rows, "final_units": [_v14_walk_unit(1, 11, "up")]}
    )
    assert l2["unit_audits"][0]["l1_complete_walk_role_facts"] is None
