"""Confirmed full-span endpoint rule; synthetic prices unless labelled fixture."""
from copy import deepcopy
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import (
    RULE_VERSION, build_candidates, classify_l0_whole_priority, normalize_source,
)
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks


def atoms(points):
    return [dict(idx=i+1,p1=a,p2=b,low=min(a,b),high=max(a,b),
                 direction='up' if b>a else 'down',is_sure=True)
            for i,(a,b) in enumerate(zip(points,points[1:]))]


def payload(rows, level='L0', policy='legacy_compatible'):
    return dict(base_level=level, rule_version=RULE_VERSION,
                rules={'endpoint_policy':policy}, segments=rows, final_units=[dict(
                    final_unit_id=0,unit_type='walk',direction=rows[0]['direction'],
                    start_seg_idx=1,end_seg_idx=len(rows),segment_count=len(rows),
                    segment_indices=list(range(1,len(rows)+1)),is_sure=True)])


CASES = [
    ([100,108,104,111,107,115], 'strict_both_endpoints'),
    ([100,120,105,115,108,118], 'allowed_first_segment_full_range_exception'),
    ([105,115,108,118,100,120], 'allowed_last_segment_full_range_exception'),
    ([100,112,105,120,110,118], 'endpoint_extreme_violation'),
    ([105,112,100,115,108,120], 'endpoint_extreme_violation'),
    ([105,110,100,120,108,115], 'endpoint_extreme_violation'),
]

@pytest.mark.parametrize('points,status', CASES)
@pytest.mark.parametrize('sign', [1,-1])
@pytest.mark.parametrize('level', ['L0','L1','L2','L3'])
def test_candidate_and_independent_audit_agree(points,status,sign,level):
    rows=atoms([sign*p for p in points]); before=deepcopy(rows)
    graph,_=build_candidates(rows)
    selected=[c for c in graph.get(0,[]) if c['end_offset']==4]
    assert bool(selected)==(status!='endpoint_extreme_violation')
    if selected: assert selected[0]['partition_endpoint_status']==status
    a=audit_final_same_level_walks(payload(rows,level))['unit_audits'][0]
    assert a['endpoint_audit']['status']==status
    assert ('endpoint_not_at_required_extremes' in a['issue_types'])==(status=='endpoint_extreme_violation')
    assert rows==before

@pytest.mark.parametrize('sign',[1,-1])
@pytest.mark.parametrize('points',[CASES[1][0],CASES[2][0]])
def test_strict_does_not_gain_fullspan_exceptions(points,sign):
    rows=atoms([sign*p for p in points]);g,_=build_candidates(rows,endpoint_policy='strict')
    assert not any(c['end_offset']==4 for c in g.get(0,[]))
    a=audit_final_same_level_walks(payload(rows,policy='strict'))['unit_audits'][0]
    assert 'endpoint_not_at_required_extremes' in a['issue_types']

@pytest.mark.parametrize('sign',[1,-1])
def test_repeated_extremes_not_required_to_be_unique(sign):
    rows=atoms([sign*p for p in [100,120,100,115,108,118]])
    g,_=build_candidates(rows)
    assert any(c['end_offset']==4 and c['partition_endpoint_status']=='allowed_first_segment_full_range_exception' for c in g.get(0,[]))

@pytest.mark.parametrize('sign',[1,-1])
def test_three_segment_admission_unchanged_but_unanchored_head_is_not_complete(sign):
    rows=atoms([sign*p for p in [105,115,100,110]])
    g,_=build_candidates(rows)
    assert any(c['end_offset']==2 for c in g.get(0,[]))
    a=audit_final_same_level_walks(payload(rows))['unit_audits'][0]
    assert 'endpoint_not_at_required_extremes' not in a['issue_types']
    result=classify_l0_whole_priority(rows)
    # Head-only V20 left-anchor rule: this start (105) is above the internal
    # low (100). Generic three-atom candidate admission above stays unchanged.
    assert result['final_units'][0]['unit_type']=='boundary_pending'
    assert result['final_units'][0]['segment_indices']==[1,2,3]
    assert not result['final_walks']

@pytest.mark.parametrize('level',['L0','L1','L2','L3'])
def test_long_endpoint_audit_uses_p1_p2_not_inherited_envelope(level):
    rows=atoms(CASES[1][0])
    for row in rows: row.update(low=-10000,high=10000)
    before=deepcopy(rows)
    a=audit_final_same_level_walks(payload(rows,level))['unit_audits'][0]['endpoint_audit']
    assert a['status']=='allowed_first_segment_full_range_exception'
    assert (a['block_low'],a['block_high'])==(100,120)
    assert rows==before

@pytest.mark.parametrize('sign',[1,-1])
def test_endpoint_pass_is_not_structural_pass(sign):
    rows=atoms([sign*p for p in [80,108,98,106,100,126,110,120,107,138]])
    g,_=build_candidates(rows)
    assert not any(c['end_offset']==8 for c in g.get(0,[]))
    a=audit_final_same_level_walks(payload(rows))['unit_audits'][0]
    assert a['endpoint_audit']['status']=='strict_both_endpoints'
    assert 'unresolved_upgrade_b_ggdd_overlap' in a['issue_types']

@pytest.mark.parametrize('level',['L0','L1','L2','L3'])
def test_independent_audit_does_not_trust_forged_pass_metadata(level):
    p=payload(atoms(CASES[3][0]),level)
    p['final_units'][0]['partition_endpoint_status']='strict_both_endpoints'
    a=audit_final_same_level_walks(p)['unit_audits'][0]
    assert 'endpoint_not_at_required_extremes' in a['issue_types']
