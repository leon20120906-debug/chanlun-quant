"""A confirmed two-source reversal can wait at a frozen frontier only."""
from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")


def pair():
    # Saved copper 737–738. The low is distinct from the segment endpoint.
    return [
        dict(idx=1, direction="up", t1="2026-12-11 05:14:00", t2="2026-12-11 13:57:00",
             p1=545.15, p2=556.3, low=545.15, high=556.3, is_sure=True,
             source_level_local_indices=[5063, 5064, 5065, 5066, 5067],
             source_root_l0_segment_indices=[5063, 5064, 5065, 5066, 5067]),
        dict(idx=2, direction="down", t1="2026-12-11 13:57:00", t2="2026-12-11 18:06:00",
             p1=556.3, p2=543.15, low=542.1, high=556.3, is_sure=True,
             source_level_local_indices=[5068, 5069, 5070],
             source_root_l0_segment_indices=[5068, 5069, 5070]),
    ]


def classify(rows, *, fixed=True, level="L1"):
    return _classify_recursive_level(rows, symbol="SAVED", level_name=level,
                                     fixed_classification_head=fixed)


@pytest.mark.parametrize("level,mirror", [("L1", False), ("L2", True), ("L0", True), ("L3", False)])
def test_break_only_keeps_the_raw_pair(level, mirror):
    rows = pair()
    if mirror:
        for row in rows:
            row["p1"], row["p2"] = 1100 - row["p1"], 1100 - row["p2"]
            row["low"], row["high"] = 1100 - row["high"], 1100 - row["low"]
            row["direction"] = "down" if row["direction"] == "up" else "up"
    original = deepcopy(rows)
    result = classify(rows, level=level)
    assert result["validation"]["no_internal_residual"]
    assert result["validation"]["confirmed_plus_pending_exactly_covers_input"]
    assert result["formal_next_segments"] == []
    unit, = result["payload"]["final_units"]
    assert unit["segment_indices"] == [1, 2] and unit["unit_type"] == "boundary_pending"
    assert unit["forming_kind"] == "raw_pending" and unit["completion_state"] == "forming"
    assert unit["is_sure"] is unit["frozen"] is False
    assert unit["recursive_projection_blocked"] is True
    assert not unit.get("completion_confirmation_witness")
    assert unit["direction"] == rows[0]["direction"]
    assert unit["end_price"] == rows[1]["p2"]
    assert unit["fixed_origin_break_wait"]["reverse_terminal_price"] == rows[1]["p2"]
    audit = audit_final_same_level_walks(result["payload"])
    assert audit["fail_count"] == audit["pass_count"] == 0
    assert audit["pending_count"] == 1 and rows == original


@pytest.mark.parametrize("case", ["touch", "low_only", "unconfirmed", "historical", "strict", "ver8",
                                   "missing_low", "missing_confirmation", "disconnected"])
def test_other_tails_do_not_claim_the_exception(case, monkeypatch):
    rows = pair()
    if case == "strict":
        monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "strict")
    elif case == "ver8":
        monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    elif case in {"touch", "low_only"}:
        rows[1]["p2"] = 545.15 if case == "touch" else 546.0
    elif case == "unconfirmed":
        rows[1]["is_sure"] = False
    elif case == "disconnected":
        rows[1]["t1"] = "2026-12-11 14:00:00"
    elif case.startswith("missing_"):
        rows[1].pop("is_sure" if case == "missing_confirmation" else "low")
    result = classify(rows, fixed=case != "historical")
    assert all("fixed_origin_break_wait" not in unit for unit in result["payload"]["final_units"])
    if case in {"missing_low", "missing_confirmation", "unconfirmed", "disconnected"}:
        assert not result["validation"]["no_internal_residual"]


@pytest.mark.parametrize("tamper", ["drop", "price", "time", "source", "freeze", "confirm",
                                    "project", "qualified_by_strict_successor", "natural_q0"])
def test_audit_rebuilds_the_wait_from_sources(tamper):
    payload = deepcopy(classify(pair())["payload"])
    tail, = payload["final_units"]
    if tamper == "drop":
        tail.pop("fixed_origin_break_wait")
    elif tamper == "price":
        tail["fixed_origin_break_wait"]["reverse_terminal_price"] = 542.1
    elif tamper == "time":
        payload["segments"][1]["t2"] = "2026-12-11 18:07:00"
    elif tamper == "source":
        payload["segments"][1]["low"] = 541.0
    elif tamper == "freeze":
        tail["frozen"] = True
    elif tamper == "confirm":
        tail["completion_confirming_seg_idx"] = 2
    elif tamper == "project":
        tail["recursive_projection_blocked"] = False
    else:
        tail[tamper] = True
    assert audit_final_same_level_walks(payload)["fail_count"] > 0


def append_leg(rows, price, confirmed=True):
    from datetime import datetime, timedelta

    previous = rows[-1]
    start = previous["p2"]
    time = datetime.fromisoformat(previous["t2"]) + timedelta(hours=1)
    rows.append(dict(idx=len(rows) + 1, direction="up" if price > start else "down",
                     t1=previous["t2"], t2=str(time), p1=start, p2=price,
                     high=max(start, price), low=min(start, price), is_sure=confirmed,
                     source_root_l0_segment_indices=[5069 + len(rows)],
                     source_level_local_indices=[5069 + len(rows)]))


@pytest.mark.parametrize("bounce,confirmed", [(548.9, False), (548.9, True), (560.0, True)])
def test_following_bounce_stays_observation_until_independent_completion(bounce, confirmed):
    rows = pair()
    append_leg(rows, bounce, confirmed)
    result = classify(rows)
    assert result["validation"]["no_internal_residual"]
    assert result["formal_next_segments"] == []
    tail, = result["payload"]["final_units"]
    assert tail["forming_kind"] == "raw_pending" and tail["segment_indices"] == [1, 2, 3]
    assert tail["fixed_origin_break_wait"]["confirmed_frontier_seg_idx"] == (3 if confirmed else 2)
    assert tail["recursive_projection_blocked"] and not tail["is_sure"] and not tail["frozen"]
    audit = audit_final_same_level_walks(result["payload"])
    assert audit["fail_count"] == 0 and audit["pending_count"] == 1
    tail["completion_confirmation_witness"] = {"forged": True}
    assert audit_final_same_level_walks(result["payload"])["fail_count"] > 0


def test_legal_completion_wins_and_unconfirmed_interior_does_not_wait():
    rows = pair()
    append_leg(rows, 560.0)
    append_leg(rows, 541.0)
    result = classify(rows)
    first, pending = result["payload"]["final_units"]
    assert first["segment_indices"] == [1, 2, 3] and first["completion_state"] == "complete"
    assert pending["segment_indices"] == [4] and len(result["formal_next_segments"]) == 1
    assert all("fixed_origin_break_wait" not in unit for unit in (first, pending))
    rows[2]["is_sure"] = False
    invalid = classify(rows)
    assert all("fixed_origin_break_wait" not in unit for unit in invalid["payload"]["final_units"])


def test_stitch_requires_the_same_independently_checked_wait():
    from chan_recursive_engine.pipeline.frozen_pending_incremental import (
        _require_current_walk_audit_coverage, _shift_local_coordinates,
    )

    rows = pair()
    append_leg(rows, 548.9, False)
    payload = classify(rows)["payload"]
    audit = audit_final_same_level_walks(payload)
    units = _shift_local_coordinates(payload["final_units"], 736)
    shifted = _shift_local_coordinates(audit["unit_audits"], 736)
    wait = units[0]["fixed_origin_break_wait"]
    assert wait["segment_indices"] == [737, 738] and wait["source_range"] == [737, 739]
    assert wait["confirmed_frontier_seg_idx"] == 738 and wait["physical_read_frontier_seg_idx"] == 739
    _require_current_walk_audit_coverage({"unit_audits": shifted}, units, level_name="L1")
    shifted[0]["status"] = "fail"
    with pytest.raises(RuntimeError, match="fixed_origin_break_wait"):
        _require_current_walk_audit_coverage({"unit_audits": shifted}, units, level_name="L1")
