from __future__ import annotations

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share_scanner import fractal_bsp, internal_trend_proof


def _stamp(index: int) -> str:
    start = datetime(2026, 10, 20, 9, 35)
    return (start + timedelta(minutes=5 * index)).strftime("%Y-%m-%d %H:%M:%S")


def _internal(direction: str, root: int, native_idx: int, endpoint: dict) -> dict:
    proof = {
        "schema_version": internal_trend_proof.FRONT_PROOF_SCHEMA,
        "rule": internal_trend_proof.FRONT_PROOF_RULE,
        "verified": True,
        "qualified": True,
        "direction": direction,
        "comparison_mode": "single_center_consolidation",
        "root_l0_segment_index": root,
        "native_parent_segment_idx": native_idx,
        "native_origin": {"begin_bar_idx": 4, "t1": _stamp(4), "p1": 12.0,
                          "direction": direction},
        "native_constituent_stroke_indices": [21, 22, 23],
        "local_native_stroke_positions": [1, 2, 3],
        "centers": [{"core_segment_indices": [21, 22, 23],
                     "segment_indices": [21, 22, 23], "zd": 9.0, "zg": 10.0,
                     "dd": 8.0, "gg": 11.0}],
        "complete_A": {"direction": direction, "t1": _stamp(4), "t2": _stamp(5),
                       "p1": 12.0, "p2": 9.0, "low": 9.0, "high": 12.0,
                       "source_atomic_segment_indices": [21]},
        "complete_C": {"direction": direction, "t1": _stamp(6), "t2": endpoint["time"],
                       "p1": 11.0, "p2": endpoint["price"], "low": endpoint["price"],
                       "high": 11.0, "source_atomic_segment_indices": [23]},
        "complete_A_local_positions": [1], "complete_C_local_positions": [3],
        "complete_A_C_macd": {"available": True, "strict_macd_divergence": True},
        "macd_revision": "macd-v1", "macd_method": "strict_segment_macd_divergence",
        "role_evidence": {"valid": True, "walk_direction": direction,
                          "segment_count": 3, "protected_structure_violations": [],
                          "hard_structure_violations": [],
                          "candidate_selection": {"selected_interpretation_hard_clean": True}},
        "full_front_candidate": {"direction": direction, "segment_indices": [21, 22, 23],
                                 "hard_structure_violations": [],
                                 "protected_structure_violations": []},
        "endpoint": endpoint,
        "endpoint_fractal": {"type": "bottom" if direction == "down" else "top",
                             "confirmed": True, "fractal_idx": 99,
                             "middle_raw_end_bar_idx": 6,
                             "formed_at_bar_idx": 7, "right_raw_end_bar_idx": 7,
                             "formed_at_time": _stamp(7), "evidence_time": _stamp(7)},
    }
    proof["proof_revision"] = internal_trend_proof.internal_front_proof_revision(proof)
    return proof


def _fixture() -> tuple[dict, dict, list[dict]]:
    rows = [{"time": _stamp(i), "closed_at": _stamp(i), "open": 10.0,
             "high": 12.0, "low": 8.0, "close": 10.0, "volume": 100}
            for i in range(8)]
    atoms = [
        {"idx": 1, "direction": "down", "t1": _stamp(0), "t2": _stamp(1),
         "p1": 12.0, "p2": 8.0, "low": 8.0, "high": 12.0, "is_sure": True,
         "source_root_l0_segment_indices": [1]},
        {"idx": 2, "direction": "up", "t1": _stamp(1), "t2": _stamp(4),
         "p1": 8.0, "p2": 12.0, "low": 8.0, "high": 12.0, "is_sure": True,
         "source_root_l0_segment_indices": [2]},
        {"idx": 3, "direction": "down", "t1": _stamp(4), "t2": _stamp(6),
         "p1": 12.0, "p2": 9.0, "low": 9.0, "high": 12.0, "is_sure": False,
         "source_root_l0_segment_indices": [3]},
    ]
    unit = {"final_unit_id": 1, "completion_state": "forming",
            "unit_type": "boundary_pending", "is_sure": False,
            "boundary_pending_side": "suffix", "forming_kind": "raw_pending",
            "unresolved_reason": "rightmost_walk_still_forming", "direction": "down",
            "segment_indices": [1, 2, 3],
            "l0_whole_priority_role_facts": {
                "valid": True, "walk_direction": "down", "segment_count": 3,
                "relative_offsets": [0, 1, 2], "centers": [],
                "hard_structure_violations": [], "protected_structure_violations": [],
                "candidate_selection": {"selected_interpretation_hard_clean": True},
            }}
    bundle = {"analysis_report": {"levels": [{"level": "L0", "payload": {
        "rule_version": fractal_bsp.RULE_VERSION, "segments": atoms, "final_units": [unit]}}]}}
    raw = [{**row, "idx": pos - 1, "begin_idx": pos * 2, "end_idx": pos * 2 + 1}
           for pos, row in enumerate(atoms, 1)]
    native = [{**row, "idx": 10 + pos, "begin_bar_idx": pos * 2,
               "end_bar_idx": pos * 2 + 1,
               "constituent_stroke_indices": [20 + pos * 3 + i for i in range(3)]}
              for pos, row in enumerate(atoms, 1)]
    rust = {"segments": raw, "terminal_source": {"as_of_bar_time": rows[-1]["time"],
             "segments": native, "strokes": [], "fractals": []}}
    return bundle, rust, rows


def test_second_class_uses_prior_formal_first_anchor_and_active_return_fractal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, rust, rows = _fixture()
    anchor = {
        "event_id": "first-anchor", "event_revision": "first-rev", "bsp_code": "1B",
        "bsp_family": "first", "side": "buy", "formal_bsp": True,
        "symbol": "300001.SZ", "base_level": "5M",
        "event_time": _stamp(1), "event_price": 8.0,
        "first_signal_time": _stamp(2), "first_signal_prefix_rows": 3,
        "anchor_source_prefix_verified": True,
        "critical_leg": {"segment_idx": 1, "root_l0_segment_indices": [1]},
        "signal_evidence": {"internal": {"native_origin": {
            "t1": _stamp(0), "p1": 12.0}}},
    }
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: event is anchor)
    monkeypatch.setattr(
        fractal_bsp, "_v40_current_structure_proof",
        lambda **_kwargs: {"verified": True, "proof_revision": "structure", "family": "second",
                           "direction": "down", "side": "buy", "critical_atom_idx": 3,
                           "critical_root_l0_segment_index": 3, "first_anchor_event": anchor,
                           "structure": {"first_extreme": 8.0},
                           "endpoint": {"time": _stamp(6), "price": 9.0}},
    )
    internal = _internal("down", 3, 13, {"time": _stamp(6), "price": 9.0})
    monkeypatch.setattr(fractal_bsp, "verify_parent_bound_internal_front",
                        lambda **kwargs: internal if kwargs.get("allow_single_center") else {})

    payload = fractal_bsp.derive_fractal_bsp_events(
        bundle=bundle, rust_payload=rust, klines=rows, symbol="300001.SZ",
        base_level="5M", first_class_anchors=[anchor])

    assert [event["bsp_code"] for event in payload["events"]] == ["2B"]
    assert payload["events"][0]["formal_completion"] is False
    assert payload["events"][0]["event_time"] == _stamp(6)
    assert payload["events"][0]["fractal_confirmation_time"] == _stamp(7)


def test_second_structure_proof_keeps_active_return_and_rejects_late_anchor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle, _rust, rows = _fixture()
    report = bundle["analysis_report"]["levels"][0]["payload"]
    anchor = {
        "event_id": "first-anchor", "event_revision": "first-rev", "bsp_code": "1B",
        "bsp_family": "first", "side": "buy", "formal_bsp": True,
        "symbol": "300001.SZ", "base_level": "5M",
        "event_time": _stamp(1), "event_price": 8.0,
        "first_signal_time": _stamp(2), "first_signal_prefix_rows": 3,
        "anchor_source_prefix_verified": True,
        "critical_leg": {"segment_idx": 1, "root_l0_segment_indices": [1]},
        "signal_evidence": {"internal": {"native_origin": {
            "t1": _stamp(0), "p1": 12.0}}},
    }
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: event is anchor)

    proof = fractal_bsp._v40_current_structure_proof(
        family="second", report=report, symbol="300001.SZ", base_level="5M",
        first_class_anchors=[anchor], cutoff=rows[-1]["closed_at"])

    assert proof["verified"] is True
    assert proof["critical_return_is_sure"] is False
    assert proof["structure"]["return_extreme"] == 9.0
    assert proof["source_is_sure_rewritten"] is False

    late = {**anchor, "first_signal_time": _stamp(5)}
    monkeypatch.setattr(fractal_bsp, "fractal_signal_verified", lambda event: event is late)
    rejected = fractal_bsp._v40_current_structure_proof(
        family="second", report=report, symbol="300001.SZ", base_level="5M",
        first_class_anchors=[late], cutoff=rows[-1]["closed_at"])
    assert rejected["verified"] is False
    assert rejected["reasons"] == [
        "second_current_first_return_not_unique_or_extreme_broken"]


def test_third_structure_proof_accepts_only_adjacent_cross_owner_active_return() -> None:
    def leg(idx: int, direction: str, p1: float, p2: float, sure: bool = True) -> dict:
        return {
            "idx": idx, "direction": direction, "t1": _stamp(idx - 1),
            "t2": _stamp(idx), "p1": p1, "p2": p2,
            "low": min(p1, p2), "high": max(p1, p2), "is_sure": sure,
            "source_root_l0_segment_indices": [idx],
        }
    atoms = [
        leg(1, "down", 12.0, 9.0), leg(2, "up", 9.0, 11.0),
        leg(3, "down", 11.0, 10.0), leg(4, "up", 10.0, 13.0),
        leg(5, "down", 13.0, 11.5, False),
    ]
    center = {"center_id": "c1", "core_relative_offsets": [0, 1, 2],
              "member_relative_offsets": [0, 1, 2], "zd": 10.0, "zg": 11.0,
              "dd": 9.0, "gg": 12.0}
    role = {"valid": True, "walk_direction": "up", "segment_count": 4,
            "relative_offsets": [0, 1, 2, 3], "centers": [center],
            "segment_roles": [
                {"relative_offset": 0, "role": "center_member", "center_id": "c1"},
                {"relative_offset": 1, "role": "center_member", "center_id": "c1"},
                {"relative_offset": 2, "role": "center_member", "center_id": "c1"},
                {"relative_offset": 3, "role": "leave", "center_id": None},
            ],
            "hard_structure_violations": [], "protected_structure_violations": [],
            "candidate_selection": {"selected_interpretation_hard_clean": True}}
    previous = {"final_unit_id": 1, "completion_state": "complete",
                "unit_type": "completed", "direction": "up",
                "segment_indices": [1, 2, 3, 4],
                "l0_whole_priority_role_facts": role}
    current = {"final_unit_id": 2, "completion_state": "forming",
               "unit_type": "boundary_pending", "is_sure": False,
               "boundary_pending_side": "suffix", "forming_kind": "raw_pending",
               "unresolved_reason": "rightmost_walk_still_forming", "direction": "down",
               "segment_indices": [5],
               "l0_whole_priority_role_facts": {
                   "valid": True, "walk_direction": "down", "centers": [],
                   "hard_structure_violations": [], "protected_structure_violations": [],
                   "candidate_selection": {"selected_interpretation_hard_clean": True},
               }}
    report = {"segments": atoms, "final_units": [previous, current]}

    proof = fractal_bsp._v40_current_structure_proof(
        family="third", report=report, symbol="XAUUSD", base_level="1M",
        first_class_anchors=[], cutoff=_stamp(6))

    assert proof["verified"] is True
    assert proof["side"] == "buy"
    assert proof["critical_return_is_sure"] is False
    assert proof["structure"]["cross_owner_return"] is True
    assert fractal_bsp._structure_proof_verified(
        proof, expected_family="third", expected_direction="down") is True

    forged = deepcopy(proof)
    forged["structure"]["center_zg"] = 12.0
    forged["proof_revision"] = fractal_bsp._structure_proof_revision(forged)
    assert fractal_bsp._structure_proof_verified(
        forged, expected_family="third", expected_direction="down") is False


    # A new adjacent reverse tail must not hide the already fractal-confirmed
    # return immediately to its left. All known physical atoms remain visible.
    atoms.append(leg(6, 'up', 11.5, 12.5, False))
    current['segment_indices'] = [5, 6]
    with_tail = fractal_bsp._v40_current_structure_proof(
        family='third', report=report, symbol='XAUUSD', base_level='1M',
        first_class_anchors=[], cutoff=_stamp(7), terminal_atom_idx=5)
    assert with_tail['verified'] is True
    assert with_tail['critical_atom_idx'] == 5
    assert with_tail['physical_tail_after_return'][0]['segment_idx'] == 6
    assert fractal_bsp._structure_proof_verified(
        with_tail, expected_family='third', expected_direction='down')

@pytest.mark.parametrize('mirror', [False, True])
def test_raw_pending_owner_uses_confirmed_pre_return_v40_roles(mirror):
    prices = [7.0,12.0,9.0,11.0,10.0,13.0,11.5]
    if mirror:
        prices = [20-p for p in prices]
    atoms = []
    for index, (start, end) in enumerate(zip(prices,prices[1:]),1):
        atoms.append({'idx':index,'direction':'up' if end>start else 'down',
                      't1':_stamp(index-1),'t2':_stamp(index),'p1':start,'p2':end,
                      'low':min(start,end),'high':max(start,end),'is_sure':index<6,
                      'source_root_l0_segment_indices':[index]})
    owner = {'final_unit_id':8,'completion_state':'forming','unit_type':'boundary_pending',
             'is_sure':False,'forming_kind':'raw_pending','boundary_pending_side':'suffix',
             'unresolved_reason':'rightmost_walk_still_forming',
             'direction':'down' if mirror else 'up','segment_indices':list(range(1,7))}
    proof=fractal_bsp._v40_current_structure_proof(
        family='third',report={'segments':atoms,'final_units':[owner]},symbol='XAUUSD',
        base_level='1M',first_class_anchors=[],cutoff=_stamp(7))
    assert proof['verified'] is True, proof
    assert proof['side'] == ('sell' if mirror else 'buy')
    assert proof['critical_return_is_sure'] is False
    assert proof['structure']['pre_return_role_frontier']['front_segment_indices'] == [1,2,3,4,5]
    assert fractal_bsp._structure_proof_verified(
        proof,expected_family='third',expected_direction='up' if mirror else 'down')
    assert owner.get('l0_whole_priority_role_facts') is None
    assert atoms[-1]['is_sure'] is False
