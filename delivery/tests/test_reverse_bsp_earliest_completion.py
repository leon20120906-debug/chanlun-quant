"""Confirmed reverse BSPs finish the preceding legal walk at their first proof."""
from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.frozen_pending_incremental import _shift_local_coordinates
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level
from chan_recursive_engine.pipeline.l0_whole_priority import _v27_completed_candidate_graph


def nasdaq_current_rows(mirror=False):
    # Actual V42 publication, L2 79--91. Envelopes remain distinct from p1/p2.
    prices = [23829.6, 25627.4, 25496.0, 25836.9, 24809.4, 25256.6,
              24951.5, 25704.5, 25079.6, 25814.6, 25420.6, 25876.2,
              24954.2, 26218.3]
    rows = []
    for offset, (p1, p2) in enumerate(zip(prices, prices[1:])):
        low = {1: 25372.0, 5: 24652.2, 9: 25396.6,
               11: 24944.1, 12: 24883.8}.get(offset, min(p1, p2))
        high = {1: 25646.2}.get(offset, max(p1, p2))
        if mirror:
            p1, p2, low, high = 60000 - p1, 60000 - p2, 60000 - high, 60000 - low
        rows.append(dict(idx=79 + offset, name=f"seg{79 + offset}", p1=p1, p2=p2,
                         low=low, high=high, direction="up" if p2 > p1 else "down",
                         is_sure=True))
    return rows


def classify(monkeypatch, rows):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    monkeypatch.setenv("CHAN_INCREMENTAL_SCOPE", "off")
    return _classify_recursive_level(
        rows, symbol="NASDAQ", level_name="L2", fixed_classification_head=True,
    )


@pytest.mark.parametrize("mirror", [False, True])
def test_real_reverse_bsp_finishes_at_fifth_segment_without_waiting_for_chain(monkeypatch, mirror):
    rows = nasdaq_current_rows(mirror)
    original = deepcopy(rows)
    for size in (13, 5, 9):
        entry = classify(monkeypatch, rows[:size])
        payload = entry["payload"]
        unit = next(u for u in payload["final_units"] if u["start_seg_idx"] == 79)
        assert (unit["end_seg_idx"], unit["unit_type"]) == (81, "walk")
        assert unit["completion_confirming_seg_idx"] == 83
        witness = unit["completion_confirmation_witness"]
        assert witness["confirmation_channel"] in (
            {"reverse_third_bsp_completion", "terminal_reverse_third_bsp_pending"}
            if size == 5 else {"reverse_third_bsp_completion"}
        )
        assert witness["third_bsp_event"]["event_type"] == ("third_buy" if mirror else "third_sell")
        assert witness["third_bsp_event"]["cut_extreme_global_idx"] == 81
        assert witness["eligible_for_rooted_completion"] is False
        assert entry["validation"]["confirmed_plus_pending_exactly_covers_input"]
        assert audit_final_same_level_walks(payload)["fail_count"] == 0
        for selected in payload["final_units"]:
            if selected.get("qualified_by_strict_successor"):
                assert selected["three_seg_strict_successor_qualification_witness"] == selected["completion_confirmation_witness"]
        assert entry["formal_next_segments"][0]["source_level_local_indices"] == [79, 80, 81]
        assert all(u.get("recursive_projection_blocked") is True
                   for u in payload["final_units"] if u["unit_type"] == "boundary_pending")
    assert rows == original


@pytest.mark.parametrize("change", ["touch", "unconfirmed"])
def test_touch_or_unconfirmed_source_cannot_claim_direct_bsp_completion(monkeypatch, change):
    rows = nasdaq_current_rows()[:5]
    if change == "touch":
        rows[4]["high"] = 25496.0
    else:
        rows[4]["is_sure"] = False
    entry = classify(monkeypatch, rows)
    assert not any(u.get("completion_confirming_seg_idx") == 83
                   and (u.get("completion_confirmation_witness") or {}).get("confirmation_channel")
                   == "reverse_third_bsp_completion"
                   for u in entry["payload"]["final_units"])


def test_an_earlier_strict_reverse_proof_beats_a_later_third_sell(monkeypatch):
    rows = nasdaq_current_rows()[:3]
    prices = [25836.9, 24809.4, 25700.0, 24500.0, 25200.0]
    for idx, (p1, p2) in enumerate(zip(prices, prices[1:]), start=82):
        rows.append(dict(idx=idx, name=f"seg{idx}", p1=p1, p2=p2,
                         low=min(p1, p2), high=max(p1, p2),
                         direction="up" if p2 > p1 else "down", is_sure=True))
    payload = classify(monkeypatch, rows)["payload"]
    unit = next(u for u in payload["final_units"] if u["start_seg_idx"] == 79)
    assert (unit["end_seg_idx"], unit["completion_confirming_seg_idx"]) == (81, 84)
    assert unit["third_bsp_events"][0]["confirm_global_idx"] == 85
    assert unit["completion_confirmation_witness"]["confirmation_channel"] == "immediate_strict_reverse"
    assert audit_final_same_level_walks(payload)["fail_count"] == 0


def test_earlier_multistep_chain_beats_later_immediate_strict_root():
    # Already-qualified graph: A(up), soft B(down), soft C(up), strict D(down).
    # D ends at12, so C and then B are proven by12; the longer strict B ends14.
    prices = [0, 10, 5, 15, 6, 12, 8, 14, 10, 13, 9, 11, 4, 10, 2]
    rows = [dict(idx=i+1, p1=a, p2=b, direction="up" if b > a else "down", is_sure=True)
            for i, (a, b) in enumerate(zip(prices, prices[1:]))]

    def candidate(start, end, direction, soft=False):
        return dict(start_offset=start, end_offset=end, direction=direction,
                    segment_count=end-start+1, qualified_by_strict_successor=soft)

    a = candidate(0, 2, "up")
    b = candidate(3, 5, "down", True)
    c = candidate(6, 8, "up", True)
    d = candidate(9, 11, "down")
    longer_b = candidate(3, 13, "down")
    _, proofs = _v27_completed_candidate_graph(
        rows, {0:[a], 3:[b,longer_b], 6:[c], 9:[d]},
        strict_confirmation_graph={0:[a], 3:[longer_b], 9:[d]},
        allow_strict_successor_confirmation=True,
        allow_reverse_third_bsp_completion=True,
    )
    assert proofs[(0,3)]["confirmation_effective_seg_idx"] == 12
    assert proofs[(0,3)]["confirmation_channel"] == "completed_successor_chain"


def test_audit_rejects_late_or_forged_confirmation_and_shift_keeps_event_binding(monkeypatch):
    payload = classify(monkeypatch, nasdaq_current_rows())["payload"]
    unit = next(u for u in payload["final_units"] if u["start_seg_idx"] == 79)
    assert unit["completion_confirming_seg_idx"] == 83
    for field, value in [("completion_confirming_seg_idx", 87),
                         ("completion_confirmation_witness", {})]:
        changed = deepcopy(payload)
        target = next(u for u in changed["final_units"] if u["start_seg_idx"] == 79)
        target[field] = value
        assert audit_final_same_level_walks(changed)["fail_count"] > 0
    shifted = _shift_local_coordinates(unit, 100)
    proof = shifted["completion_confirmation_witness"]
    assert shifted["completion_confirming_seg_idx"] == 183
    assert proof["completed_candidate_range"] == [179, 181]
    assert proof["third_bsp_event"]["confirm_global_idx"] == 183
    assert proof["third_bsp_event"]["cut_extreme_global_idx"] == 181
    assert proof["third_bsp_event"]["cut_extreme_price"] == 25836.9


def test_later_terminal_proof_does_not_rebuild_full_tail(monkeypatch):
    from chan_recursive_engine.pipeline import l0_whole_priority as rule
    original = rule._v40_terminal_reverse_third_bsp_confirmation_witness

    def traced(domain, strict_graph, candidate, **kwargs):
        if (domain[int(candidate["start_offset"])]["idx"],
                domain[int(candidate["end_offset"])]["idx"]) == (79, 81):
            def dominated_full_tail(_start):
                raise AssertionError("Full-tail evaluation cannot beat the proven seg83 BSP")
            kwargs["terminal_pending_allowed"] = dominated_full_tail
        return original(domain, strict_graph, candidate, **kwargs)

    monkeypatch.setattr(rule, "_v40_terminal_reverse_third_bsp_confirmation_witness", traced)
    entry = classify(monkeypatch, nasdaq_current_rows())
    unit = next(u for u in entry["payload"]["final_units"] if u["start_seg_idx"] == 79)
    assert (unit["end_seg_idx"], unit["completion_confirming_seg_idx"]) == (81, 83)
    assert audit_final_same_level_walks(entry["payload"])["fail_count"] == 0


@pytest.mark.parametrize("native_context", [True, False])
def test_terminal_bsp_only_checks_possible_native_confirmation_frontier(native_context):
    from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
    from chan_recursive_engine.pipeline.l0_whole_priority import (
        _v40_terminal_reverse_third_bsp_confirmation_witness,
    )

    class SubstituteContext(L0ThirdBspContext):
        pass

    rows = nasdaq_current_rows()
    rows[4]["high"] = 25496.0  # Exact touch rejects the seg82 leave's confirmation.
    for offset, row in enumerate(rows):
        row["idx"] = 179 + offset * 3  # Source positions are distinct from idx values.
    prefix = dict(idx=50, p1=24000.0, p2=23829.6, direction="down", is_sure=True)
    context_class = L0ThirdBspContext if native_context else SubstituteContext
    context = context_class([prefix] + rows, protect_origin_prefix=True)
    original = context.select_role_interpretation
    frontiers = []

    def traced(candidate_rows, **kwargs):
        frontiers.append(len(candidate_rows))
        return original(candidate_rows, **kwargs)

    context.select_role_interpretation = traced
    candidate = dict(start_offset=0, end_offset=2, direction="up", segment_count=3)
    witness = _v40_terminal_reverse_third_bsp_confirmation_witness(
        rows, {0: [candidate]}, candidate,
        physical_end_offset=len(rows) - 1,
        terminal_pending_allowed=lambda _start: True,
        third_bsp_context=context,
    )
    assert witness is None
    assert frontiers == ([5] if native_context else [5, 7, 9, 11, 13])
