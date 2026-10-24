"""Head-only initialization across L0..L4, not relaxed segmentation or suffix rescue."""
from copy import deepcopy
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION, LEFT_BOUNDARY_POLICY, build_candidates, classify_l0_whole_priority,
    _select_left_extreme_anchor,
)
from chan_recursive_engine.pipeline.final_walk_audit import (
    audit_final_same_level_walks, classify_final_walk_issue_severity,
)
from chan_recursive_engine.pipeline.same_level_recursive import project_confirmed_walks_to_next_level


def atoms(points):
    return [dict(idx=i+1,p1=a,p2=b,low=min(a,b),high=max(a,b),
                 direction='up' if b>a else 'down',is_sure=True,
                 t1=f'2025.01.01 {i:02d}:00:00', t2=f'2025.01.01 {i+1:02d}:00:00')
            for i,(a,b) in enumerate(zip(points,points[1:]))]

LEVELS=['L0','L1','L2','L3','L4']

@pytest.mark.parametrize('level',LEVELS)
@pytest.mark.parametrize('sign',[1,-1])
def test_left_clipped_two_atoms_are_retained_not_forced_into_three(level,sign):
    rows=atoms([sign*x for x in [100,108,95,120,110,135,125,145]])
    original=deepcopy(rows)
    p=classify_l0_whole_priority(rows,base_level=level)
    units=p['final_units']; first=next(u for u in units if u['unit_type']=='walk')
    assert units[0]['unit_type']=='historical_prefix_residual'
    assert units[0]['segment_indices']==[1,2]
    assert first['start_seg_idx']==3
    assert p['whole_priority_diagnostics']['left_boundary_anchor']['anchor_price']==sign*95
    assert [i for u in units for i in u['segment_indices']]==list(range(1,len(rows)+1))
    assert audit_final_same_level_walks(p)['fail_count']==0
    assert rows==original

@pytest.mark.parametrize('level',LEVELS)
@pytest.mark.parametrize('sign',[1,-1])
def test_sound_physical_head_is_not_moved_to_global_future_extreme(level,sign):
    rows=atoms([sign*x for x in [100,110,105,120,95,112,85]])
    graph,_=build_candidates(rows)
    offset,heads,diagnostic=_select_left_extreme_anchor(rows,graph)
    assert offset==0 and heads
    assert diagnostic['anchor_price']==sign*100
    p=classify_l0_whole_priority(rows,base_level=level)
    assert not any(u['unit_type']=='historical_prefix_residual' for u in p['final_units'])
    assert p['whole_priority_diagnostics']['left_boundary_anchor']['anchor_start_seg_idx']==1

@pytest.mark.parametrize('level',LEVELS)
@pytest.mark.parametrize('sign',[1,-1])
def test_three_atoms_with_sound_head_still_complete_without_extra_wait(level,sign):
    p=classify_l0_whole_priority(atoms([sign*x for x in [100,110,105,120]]),base_level=level)
    assert p['final_units'][0]['unit_type']=='walk'
    assert p['final_units'][0]['completion_state']=='complete'
    assert p['final_units'][0]['is_sure'] is True

@pytest.mark.parametrize('sign',[1,-1])
def test_initial_edge_filtered_but_fullspan_candidate_itself_not_deleted(sign):
    rows=atoms([sign*x for x in [100,110,105,120,95,150]])
    graph,_=build_candidates(rows); snapshot=deepcopy(graph)
    assert any(c['end_offset']==4 for c in graph[0])  # Still legal away from the head.
    start,heads,diag=_select_left_extreme_anchor(rows,graph)
    assert start==0 and any(c['end_offset']==2 for c in heads)
    assert not any(c['end_offset']==4 for c in heads)
    assert graph==snapshot
    assert diag['non_extreme_first_candidates_removed']>=1

@pytest.mark.parametrize('sign',[1,-1])
def test_no_evidenced_anchor_does_not_discard_all_input(sign):
    rows=atoms([sign*x for x in [105,115,100,110]])
    graph,_=build_candidates(rows)
    assert any(c['end_offset']==2 for c in graph[0]) # Generic three-atom rule unchanged.
    p=classify_l0_whole_priority(rows)
    assert p['final_units'][0]['unit_type']=='boundary_pending'
    assert p['final_units'][0]['segment_indices']==[1,2,3]
    assert not p['final_walks']
    assert p['whole_priority_diagnostics']['left_boundary_anchor']['anchor_start_seg_idx'] is None

@pytest.mark.parametrize('count',[0,1,2])
def test_too_few_atoms_are_not_invented_as_historical_complete(count):
    rows=atoms([100,110,105][:count+1]) if count else []
    p=classify_l0_whole_priority(rows)
    assert not p['final_walks']
    assert [i for u in p['final_units'] for i in u['segment_indices']]==list(range(1,count+1))
    assert all(u['unit_type']=='boundary_pending' for u in p['final_units'])

@pytest.mark.parametrize('sign',[1,-1])
def test_equal_extreme_keeps_earliest_start(sign):
    rows=atoms([sign*x for x in [100,110,100,120,105,130]])
    graph,_=build_candidates(rows)
    assert _select_left_extreme_anchor(rows,graph)[0]==0

@pytest.mark.parametrize('sign',[1,-1])
def test_inherited_envelope_not_used_for_head_extreme(sign):
    rows=atoms([sign*x for x in [100,108,95,120,110,135]])
    graph,_=build_candidates(rows)
    for r in rows:r.update(high=10000,low=-10000)
    s,_,diag=_select_left_extreme_anchor(rows,graph)
    assert s==2 and diag['anchor_price']==sign*95


def test_never_cross_unconfirmed_interior_to_find_later_anchor():
    rows=atoms([100,108,95,120,110,135,125,145])
    graph,_=build_candidates(rows); rows[1]['is_sure']=False
    s,heads,d=_select_left_extreme_anchor(rows,graph)
    assert s==0 and heads==[]
    assert d['scan_stopped_before_unconfirmed_idx']==2


def test_anchor_choice_does_not_consult_suffix_solvability():
    rows=atoms([100,110,105,120,95,112,85,125,100,140])
    # Pure selector unit test: graph 0->3 dead-ends; later 4->9 could cover its suffix.
    g={0:[dict(start_offset=0,end_offset=2,direction='up')],
       4:[dict(start_offset=4,end_offset=8,direction='up')]}
    s,_,d=_select_left_extreme_anchor(rows,g)
    assert s==0 and d['retry_later_anchor_on_partition_failure'] is False
    assert d['selection_uses_suffix_solvability'] is False

@pytest.mark.parametrize('level',LEVELS)
@pytest.mark.parametrize('sign',[1,-1])
def test_independent_head_audit_rejects_forged_extreme_flag(level,sign):
    rows=atoms([sign*x for x in [105,115,100,110]])
    p=dict(base_level=level,rule_version=RULE_VERSION,
           rules={'endpoint_policy':'legacy_compatible','left_boundary_policy':LEFT_BOUNDARY_POLICY},
           segments=rows,final_units=[dict(final_unit_id=0,unit_type='walk',direction=rows[0]['direction'],
             start_seg_idx=1,end_seg_idx=3,segment_count=3,segment_indices=[1,2,3],is_sure=True,
             strict_start_endpoint_is_extreme=True)])
    a=audit_final_same_level_walks(p)['unit_audits'][0]
    assert 'left_boundary_start_not_directional_extreme' in a['issue_types']
    assert classify_final_walk_issue_severity(a,input_segment_count=3,base_level=level)=='severe'

@pytest.mark.parametrize('level',['L0','L1','L2','L3'])
def test_historical_prefix_never_becomes_a_formal_next_level_atom(level):
    rows=atoms([100,108,95,120,110,135,125,145])
    p=classify_l0_whole_priority(rows,base_level=level)
    out=project_confirmed_walks_to_next_level(level_payload=p,input_segments=rows,
        input_level=level,output_level='L'+str(int(level[1:])+1))
    formal=[r for r in out if r.get('is_sure') is True]
    assert formal
    assert min(i for r in formal for i in r['source_level_local_indices'])==3

@pytest.mark.parametrize('level',LEVELS)
def test_strict_endpoint_mode_does_not_gain_a_new_exception(level):
    rows=atoms([105,115,108,118,100,120])
    g,_=build_candidates(rows,endpoint_policy='strict')
    assert not any(c['end_offset']==4 for c in g.get(0,[]))
    p=classify_l0_whole_priority(rows,base_level=level,endpoint_policy='strict')
    assert p['rules']['endpoint_policy']=='strict'
    assert audit_final_same_level_walks(p)['fail_count']==0
