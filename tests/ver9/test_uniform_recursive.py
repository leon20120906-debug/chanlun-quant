from copy import deepcopy
import pytest
from chan_recursive_engine.pipeline.l0_movement_classifier import classify_l0_same_level_walks
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import (
    _classify_recursive_level, _project_confirmed_walks_to_next_level_with_snapshot,
    classify_same_level_recursive,
)

def atoms(points):
    return [{"idx": i+1, "p1": a, "p2": b, "low": min(a,b), "high": max(a,b),
             "direction": "up" if b>a else "down", "is_sure": True}
            for i,(a,b) in enumerate(zip(points,points[1:]))]

def unit(rows):
    return {"final_unit_id": 0, "unit_type": "walk", "direction": rows[0]["direction"],
            "start_seg_idx": 1, "end_seg_idx": len(rows), "segment_count": len(rows),
            "segment_indices": list(range(1,len(rows)+1))}

@pytest.mark.parametrize("level", ["L0", "L1", "L2", "L3"])
@pytest.mark.parametrize("sign", [1,-1])
def test_v18_uniform_roles_geometry_endpoints_and_projection(level, sign, monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY", "legacy_compatible")
    for points in ([0,10,4,9], [0,10,4,9,4,9,4,9,4,9,4,12],
                   [80,108,98,106,100,124,116,122,118,138]):
        rows=atoms([sign*x for x in points])
        root=classify_l0_same_level_walks(rows,base_level="L0")
        if level!="L0":
            for row in rows: row.update(low=-10000,high=10000)
        before=deepcopy(rows)
        result=_classify_recursive_level(rows,symbol="SYNTHETIC",level_name=level)
        payload=result["payload"]
        assert rows==before
        assert payload["base_level"]==level and payload["rule_version"]==RULE_VERSION
        key=lambda p:[(u["start_seg_idx"],u["end_seg_idx"],u["unit_type"]) for u in p["final_units"]]
        assert key(payload)==key(root)
        assert result["validation"]["confirmed_plus_pending_exactly_covers_input"]
        assert result["validation"]["projected_count_matches_final_walks"]
        assert audit_final_same_level_walks(payload)["fail_count"]==0
        from chan_recursive_engine.pipeline.same_level_delivery import _rescan_centers_within_final_parent_segments
        centers = _rescan_centers_within_final_parent_segments(
            source_level=level, parent_level=result["next_level"], source_segments=rows,
            parent_segments=result["formal_next_segments"], source_level_payload=payload,
        )
        for center in centers:
            assert center["core_start_seg_idx"]==center["core_segment_indices"][0]
            assert center["core_end_seg_idx"]==center["core_segment_indices"][-1]
            assert center["parent_direction"]==payload["final_units"][0]["direction"]
            assert center["leave_seg_idx"]==center["end_seg_idx"]+1
        assert len(result["formal_next_segments"])==1
        assert result["formal_next_segments"][0]["source_level_local_indices"]==list(range(1,len(rows)+1))
        for u in payload["final_units"]:
            if u["unit_type"]=="walk" and u["segment_count"]>=5:
                block=[payload["segments"][i-1] for i in u["segment_indices"]]
                lo=min(r["low"] for r in block); hi=max(r["high"] for r in block)
                assert (block[0]["p1"],block[-1]["p2"])==((lo,hi) if u["direction"]=="up" else (hi,lo))

@pytest.mark.parametrize("level", ["L0", "L1", "L2", "L3"])
@pytest.mark.parametrize("points,issue", [
    ([2,10,0,12,3,9], "endpoint_not_at_required_extremes"),
    ([80,108,98,106,100,126,110,120,107,138], "unresolved_upgrade_b_ggdd_overlap"),
    ([0,10,4,8,5,12,9,14,10,15,8,16], "third_bsp_return_to_center_after_confirmation"),
])
def test_v18_independent_hard_audit_blocks_projection(level,points,issue,monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    rows=atoms(points)
    payload={"base_level":level,"rule_version":RULE_VERSION,"segments":rows,"final_units":[unit(rows)]}
    audit=audit_final_same_level_walks(payload)
    assert issue in audit["unit_audits"][0]["issue_types"]
    projected,snapshot=_project_confirmed_walks_to_next_level_with_snapshot(
        level_payload=payload,input_segments=rows,input_level=level,
        output_level=f"L{int(level[1:])+1}")
    assert projected==[]
    assert snapshot[0]["unit_type"]=="walk" and snapshot[0]["segment_indices"]==list(range(1,len(rows)+1))
    assert snapshot[0]["recursive_projection_blocked"]

def test_v18_recursive_formal_input_and_explicit_ver8(monkeypatch):
    rows=atoms([0,10,4,9,3,8,2,7,1,6,0,12])
    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    report=classify_same_level_recursive(rows)
    for current,nxt in zip(report["levels"],report["levels"][1:]):
        assert nxt["input_segment_count"]==len(current["formal_next_segments"])
        assert all(row.get("is_sure") is not False for row in nxt["payload"]["segments"])
    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    legacy=classify_l0_same_level_walks(atoms([0,10,4,9]),base_level="L2")
    assert legacy.get("rule_version")!=RULE_VERSION


def test_v18_confirmed_bad_direction_is_blocked_not_pending(monkeypatch):
    import chan_recursive_engine.pipeline.same_level_recursive as recursive
    rows=atoms([0,10,4,9])
    invalid=unit(rows);invalid["direction"]="down"
    payload={"base_level":"L2","rule_version":RULE_VERSION,"segments":rows,"final_units":[invalid]}
    monkeypatch.setattr(recursive,"classify_l0_same_level_walks",lambda *args,**kwargs:deepcopy(payload))
    result=recursive._classify_recursive_level(rows,symbol="SYNTHETIC",level_name="L2")
    assert result["payload"]["final_units"][0]["unit_type"]=="walk"
    assert result["payload"]["final_units"][0]["recursive_projection_blocked"]
    assert result["formal_next_segments"]==[]
