"""V23: source confirmation is not parent completion at snapshot exhaustion."""
from copy import deepcopy

import pytest

from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.l0_whole_priority import classify_l0_whole_priority
from chan_recursive_engine.pipeline.same_level_recursive import _classify_recursive_level


def atoms(points):
    return [{"idx": i + 1, "p1": a, "p2": b, "high": max(a, b),
             "low": min(a, b), "direction": "up" if b > a else "down", "is_sure": True}
            for i, (a, b) in enumerate(zip(points, points[1:]))]


def spans(result):
    return [(u["start_seg_idx"], u["end_seg_idx"], u["unit_type"])
            for u in result["payload"]["final_units"]]


@pytest.mark.parametrize("level", ["L0", "L1", "L2", "L3"])
@pytest.mark.parametrize("sign", [1, -1])
def test_completed_prefix_and_live_tail_progression(level, sign, monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    points = [sign * p for p in [0, 10, 4, 12, 8, 11, 6, 9]]
    for count, expected in [
        (3, [(1, 3, "boundary_pending")]),
        (4, [(1, 3, "walk"), (4, 4, "boundary_pending")]),
        (6, [(1, 3, "walk"), (4, 6, "boundary_pending")]),
        (7, [(1, 3, "walk"), (4, 6, "walk"), (7, 7, "boundary_pending")]),
    ]:
        rows = atoms(points[:count + 1])
        original = deepcopy(rows)
        result = _classify_recursive_level(rows, symbol="V23", level_name=level)
        assert rows == original
        assert spans(result) == expected
        units = result["payload"]["final_units"]
        assert [i for u in units for i in u["segment_indices"]] == list(range(1, count + 1))
        assert audit_final_same_level_walks(result["payload"])["fail_count"] == 0
        live = set(units[-1]["segment_indices"])
        assert all(not live.intersection(row["source_level_local_indices"])
                   for row in result["formal_next_segments"])
        assert all(u["completion_evidence"] == "confirmed_reverse_successor"
                   for u in units if u["unit_type"] == "walk")
    # An unconfirmed source successor cannot close the complete-looking prefix.
    rows = atoms(points[:5])
    rows[-1]["is_sure"] = False
    result = _classify_recursive_level(rows, symbol="V23", level_name=level)
    assert spans(result) == [(1, 4, "boundary_pending")]


def test_audit_rejects_forged_snapshot_completion_and_projection(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    rows = atoms([0, 10, 4, 12, 8])
    payload = classify_l0_whole_priority(rows)
    forged = deepcopy(payload)
    forged["segments"] = forged["segments"][:3]
    forged["final_units"] = forged["final_units"][:1]
    forged["final_units"][0]["completion_evidence"] = "confirmed_reverse_successor"
    audit = audit_final_same_level_walks(forged)
    assert any("completed_walk_without_confirmed_reverse_successor" in row["issue_types"]
               for row in audit["unit_audits"])
    from chan_recursive_engine.pipeline.same_level_recursive import _project_confirmed_walks_to_next_level_with_snapshot
    projected, _ = _project_confirmed_walks_to_next_level_with_snapshot(
        level_payload=forged, input_segments=rows[:3], input_level="L0", output_level="L1")
    assert projected == []


def test_explicit_strict_snapshot_behavior_is_preserved():
    result = classify_l0_whole_priority(atoms([0, 10, 4, 12]), endpoint_policy="strict")
    assert [u["unit_type"] for u in result["final_units"]] == ["walk"]
    assert audit_final_same_level_walks(result)["fail_count"] == 0
