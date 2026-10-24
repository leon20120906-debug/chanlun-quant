from copy import deepcopy
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import RULE_VERSION, minimum_completed_prefix_path
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks
from chan_recursive_engine.pipeline.same_level_recursive import (
    _classify_recursive_level,
    _project_confirmed_walks_to_next_level_with_snapshot,
    canonicalize_root_l0_segments,
)

BTC_POINTS = [62769.97,64059.75,63950.0,64999.0,64250.55,65474.46,62535.24,
              78755.0,75545.67,81478.87,76264.0,82300.0,76464.0,79048.44]

def atoms(points):
    return [{"idx":i+1,"p1":a,"p2":b,"low":min(a,b),"high":max(a,b),
             "direction":"up" if b>a else "down","is_sure":True}
            for i,(a,b) in enumerate(zip(points,points[1:]))]

def ranges(result):
    return [(u["start_seg_idx"],u["end_seg_idx"],u["unit_type"]) for u in result["payload"]["final_units"]]

def assert_right_only(result, size):
    units=result["payload"]["final_units"]
    assert [i for u in units for i in u["segment_indices"]]==list(range(1,size+1))
    pending=[i for i,u in enumerate(units) if u["unit_type"]=="boundary_pending"]
    assert pending in ([],[len(units)-1])
    assert all(u.get("is_sure") is True for u in units if u["unit_type"]=="walk")
    assert not any(u["unit_type"]=="residual" for u in units)
    assert result["validation"]["pending_only_at_physical_right"]
    assert result["validation"]["projected_count_matches_final_walks"]
    assert audit_final_same_level_walks(result["payload"])["fail_count"]==0
    pending_ids=set(units[-1]["segment_indices"]) if pending else set()
    assert all(not pending_ids.intersection(r["source_level_local_indices"]) for r in result["formal_next_segments"])


def test_rust_dir_only_atoms_gain_formal_direction_without_losing_root_identity(monkeypatch):
    rows = [
        {"idx": 3, "p1": 10.0, "p2": 15.0, "low": 10.0, "high": 15.0, "dir": "UP", "is_sure": True,
         "source_root_l0_segment_indices": [3]},
        {"idx": 4, "p1": 15.0, "p2": 8.0, "low": 8.0, "high": 15.0, "dir": "DOWN", "is_sure": True,
         "source_root_l0_segment_indices": [4]},
        {"idx": 5, "p1": 8.0, "p2": 14.0, "low": 8.0, "high": 14.0, "dir": "UP", "is_sure": True,
         "source_root_l0_segment_indices": [5]},
    ]

    monkeypatch.setenv("CHAN_L0_RULESET", "ver9")
    normalized = canonicalize_root_l0_segments(rows)

    assert [row["idx"] for row in normalized] == [1, 2, 3]
    assert [row["direction"] for row in normalized] == ["up", "down", "up"]
    assert [row["source_root_l0_segment_indices"] for row in normalized] == [[3], [4], [5]]
    result = _classify_recursive_level(normalized, symbol="RUST_DIR_ONLY", level_name="L0")
    # 10 -> 15 -> 8 -> 14 has an unanchored physical start. Retain all
    # source/root identities while waiting for an evidenced extreme head.
    assert ranges(result) == [(1, 3, "boundary_pending")]
    assert len(result["formal_next_segments"]) == 0
    assert audit_final_same_level_walks(result["payload"])["fail_count"] == 0

    monkeypatch.setenv("CHAN_L0_RULESET", "ver8")
    assert all("direction" not in row for row in canonicalize_root_l0_segments(rows))

@pytest.mark.parametrize("level",["L0","L1","L2","L3"])
@pytest.mark.parametrize("sign",[1,-1])
def test_btc_complete_prefix_and_one_forming_tail(level,sign,monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET","ver9")
    monkeypatch.setenv("CHAN_L0_ENDPOINT_POLICY","legacy_compatible")
    rows=atoms([sign*p for p in BTC_POINTS]);before=deepcopy(rows)
    result=_classify_recursive_level(rows,symbol="BTCUSDT",level_name=level)
    assert rows==before
    assert ranges(result)==[(1,3,"walk"),(4,6,"walk"),(7,11,"walk"),(12,13,"boundary_pending")]
    assert len(result["formal_next_segments"])==3
    assert result["formal_next_segments"][-1]["source_level_local_indices"]==list(range(7,12))
    assert_right_only(result,13)
    # A third atom at the physical tail can still be unconfirmed: do not
    # promote its parent simply because the parent now has three children.
    growing=atoms([sign*p for p in BTC_POINTS+[75000.0]])
    growing[-1]["is_sure"]=False
    live=_classify_recursive_level(growing,symbol="BTCUSDT",level_name=level)
    assert ranges(live)[-1]==(12,14,"boundary_pending")
    assert_right_only(live,14)
    growing[-1]["is_sure"]=True
    finished=_classify_recursive_level(growing,symbol="BTCUSDT",level_name=level)
    assert_right_only(finished,14)
    assert ranges(finished)[-1]==(12,14,"walk")
    assert len(finished["formal_next_segments"])==4


def test_solver_cannot_skip_interior_atom_or_hide_a_complete_prefix():
    def edge(start,end,direction):
        return {"start_offset":start,"end_offset":end-1,"direction":direction,
                "strict_endpoint_extreme_score":2}
    graph={0:[edge(0,3,"up")],4:[edge(4,7,"down")]}
    path=minimum_completed_prefix_path(7,graph)
    assert path.edges==((0,3,True),(3,7,False))
    assert path.walk_count==1
    graph[3]=[edge(3,6,"down")]
    path=minimum_completed_prefix_path(7,graph)
    assert path.edges==((0,3,True),(3,6,True),(6,7,False))


def test_false_successor_keeps_one_tail_not_an_unconfirmed_left_walk(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET","ver9")
    rows=atoms([0,10,4,9,3,8,2,7])
    for row in rows[3:]:row["is_sure"]=False
    result=_classify_recursive_level(rows,symbol="SYNTHETIC",level_name="L2")
    assert ranges(result)==[(1,7,"boundary_pending")]
    assert_right_only(result,7)
    rows[3]["is_sure"]=True
    result=_classify_recursive_level(rows,symbol="SYNTHETIC",level_name="L2")
    assert ranges(result)==[(1,3,"walk"),(4,7,"boundary_pending")]
    assert_right_only(result,7)


@pytest.mark.parametrize("pending_range,walk_range",[((1,1),(2,4)),((4,4),(1,3))])
def test_left_or_internal_pending_is_rejected(pending_range,walk_range):
    rows=atoms([0,10,4,9,3,8,2,7])
    def unit(start,end,kind,uid):
        return {"final_unit_id":uid,"unit_type":kind,"start_seg_idx":start,"end_seg_idx":end,
                "segment_indices":list(range(start,end+1)),"segment_count":end-start+1,
                "direction":rows[start-1]["direction"],"is_sure":kind=="walk"}
    units=[unit(*walk_range,"walk",0),unit(*pending_range,"boundary_pending",1),unit(5,7,"walk",2)]
    payload={"base_level":"L2","rule_version":RULE_VERSION,"segments":rows,"final_units":units}
    audit=audit_final_same_level_walks(payload)
    assert any("unfinished_unit_outside_physical_right" in r["issue_types"] for r in audit["unit_audits"])
    projected,_=_project_confirmed_walks_to_next_level_with_snapshot(level_payload=payload,input_segments=rows,input_level="L2",output_level="L3")
    assert projected==[]


def test_interior_unconfirmed_source_cannot_be_disguised_as_forming(monkeypatch):
    monkeypatch.setenv("CHAN_L0_RULESET","ver9")
    rows=atoms(BTC_POINTS);rows[7]["is_sure"]=False
    result=_classify_recursive_level(rows,symbol="BTCUSDT",level_name="L2")
    assert result["payload"]["final_units"][-1]["unit_type"]=="residual"
    assert not any(u["unit_type"]=="boundary_pending" for u in result["payload"]["final_units"])
    assert audit_final_same_level_walks(result["payload"])["fail_count"]>0
