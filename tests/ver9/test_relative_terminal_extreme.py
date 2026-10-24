"""Post-first directional terminal extrema, not a fixed lookback or future pivot."""
from copy import deepcopy
from math import isclose
import random
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import (
    build_candidates, classify_l0_whole_priority, normalize_source, RULE_VERSION,
)
from chan_recursive_engine.pipeline.final_walk_audit import (
    audit_final_same_level_walks, _endpoint_audit,
)


def atoms(points, start=1):
    return normalize_source([dict(idx=start+i, p1=a,p2=b,low=min(a,b),high=max(a,b),
        direction='up' if b>a else 'down',is_sure=True)
        for i,(a,b) in enumerate(zip(points,points[1:]))])


def payload(rows, level='L0', policy='legacy_compatible'):
    ids=[r['idx'] for r in rows]
    return dict(base_level=level,rule_version=RULE_VERSION,rules={'endpoint_policy':policy},
        segments=rows,final_units=[dict(final_unit_id=0,unit_type='walk',
        direction=rows[0]['direction'],start_seg_idx=ids[0],end_seg_idx=ids[-1],
        segment_count=len(rows),segment_indices=ids,is_sure=True)])


P405=[2890.60,2908.46,2899.35,2907.00,2893.85,2900.48]
P410=[2900.48,2883.46,2897.51,2886.62,2890.18,2883.49,2894.33,2886.40,
      2895.58,2887.79,2893.10,2886.13]
P604=[2927.61,2899.93,2916.25,2908.11,2920.35,2913.12,2917.77,2903.29,
      2914.31,2909.63,2921.47,2912.91]


@pytest.mark.parametrize('level',['L0','L1','L2','L3','L4'])
@pytest.mark.parametrize('sign',[1,-1])
@pytest.mark.parametrize('points,extreme_seg',[(P405,3),(P410,5),(P604,7)])
def test_user_marked_weaker_terminal_is_rejected(level,sign,points,extreme_seg):
    rows=atoms([sign*p for p in points]);saved=deepcopy(rows)
    graph,diag=build_candidates(rows)
    assert not any(c['end_offset']==len(rows)-1 for c in graph.get(0,[]))
    assert diag['candidate_rejection_counts']['long_walk_relative_terminal_extreme_violation']>=1
    audit=audit_final_same_level_walks(payload(rows,level))
    endpoint=audit['unit_audits'][0]['endpoint_audit']
    assert endpoint['first_segment_spans_full_range']
    assert endpoint['relative_terminal_audit']['extreme_seg_indices']==[extreme_seg]
    assert endpoint['status']=='relative_terminal_extreme_violation'
    assert 'endpoint_not_at_relative_terminal_extreme' in audit['unit_audits'][0]['issue_types']
    assert rows==saved


@pytest.mark.parametrize('sign',[1,-1])
@pytest.mark.parametrize('points,stop',[(P405,3),(P410,5),(P604,7)])
def test_arrow_endpoint_is_candidate_not_a_forced_partition(sign,points,stop):
    rows=atoms([sign*p for p in points[:stop+1]])
    graph,_=build_candidates(rows)
    assert any(c['end_offset']==stop-1 for c in graph.get(0,[]))
    assert audit_final_same_level_walks(payload(rows))['fail_count']==0


@pytest.mark.parametrize('sign',[1,-1])
@pytest.mark.parametrize('points',[
    [100,120,105,115,108,118], # first spans, new higher relative high
    [100,120,105,118,108,118], # equal relative highs remain allowed
    [100,120,105,118,108,120], # returns to the first absolute extreme
    [105,115,108,118,100,120], # last spans, end is already a global extreme
    [100,108,104,111,107,115], # ordinary strict endpoints
])
def test_fullspan_and_double_extreme_still_work(sign,points):
    rows=atoms([sign*p for p in points]);g,_=build_candidates(rows)
    assert any(c['end_offset']==4 for c in g.get(0,[]))
    assert audit_final_same_level_walks(payload(rows))['fail_count']==0


def test_shared_first_extreme_does_not_leak_through_second_seg_p1():
    rows=atoms([100,120,105,115,108,118])
    e=_endpoint_audit(payload(rows)['final_units'][0],rows,
        use_visual_segment_endpoints=True,require_relative_terminal_extreme=True)
    r=e['relative_terminal_audit']
    assert r['comparison_seg_indices']==[3,5]
    assert r['comparison_prices']==[115,118] and r['directional_extreme_price']==118
    assert e['status']=='allowed_first_segment_full_range_exception'


@pytest.mark.parametrize('sign',[1,-1])
def test_three_seg_endpoints_remain_soft(sign):
    rows=atoms([sign*p for p in [100,120,105,110]])
    g,_=build_candidates(rows)
    assert any(c['end_offset']==2 for c in g.get(0,[]))
    a=audit_final_same_level_walks(payload(rows))['unit_audits'][0]
    assert 'endpoint_not_at_relative_terminal_extreme' not in a['issue_types']
    assert a['endpoint_audit']['relative_terminal_audit']['required'] is False


@pytest.mark.parametrize('sign',[1,-1])
def test_strict_does_not_gain_exceptions_or_new_soft_logic(sign):
    rows=atoms([sign*p for p in [100,120,105,115,108,118]])
    g,_=build_candidates(rows,endpoint_policy='strict')
    assert not any(c['end_offset']==4 for c in g.get(0,[]))
    a=audit_final_same_level_walks(payload(rows,policy='strict'))['unit_audits'][0]
    assert a['endpoint_audit']['status']=='endpoint_extreme_violation'
    assert a['endpoint_audit']['relative_terminal_audit']['required'] is False


def test_audit_uses_current_layer_p2_not_inherited_price_envelope():
    rows=atoms(P410)
    for r in rows:r.update(high=99999,low=-99999)
    a=audit_final_same_level_walks(payload(rows,'L3'))['unit_audits'][0]['endpoint_audit']
    assert a['relative_terminal_audit']['directional_extreme_price']==2883.49
    assert a['relative_terminal_audit']['extreme_seg_indices']==[5]


def test_audit_recomputes_instead_of_believing_passed_metadata():
    rows=atoms(P405);q=payload(rows)
    q['final_units'][0]['relative_terminal_witness']={'end_is_relative_extreme':True}
    a=audit_final_same_level_walks(q)
    assert 'endpoint_not_at_relative_terminal_extreme' in a['unit_audits'][0]['issue_types']


def test_old_invalid_end_does_not_prevent_later_real_extension():
    # Stop at 5 is weaker (115<118); stop at 7 makes a new relative high.
    rows=atoms([100,120,105,118,108,115,110,119])
    g,_=build_candidates(rows)
    assert not any(c['end_offset']==4 for c in g.get(0,[]))
    assert any(c['end_offset']==6 for c in g.get(0,[]))


def test_random_bruteforce_endpoint_contract_and_shortcut_consistency():
    rng=random.Random(8037)
    for _ in range(120):
        n=rng.choice([5,7,9,11,13]);ps=[100.0,140.0]
        for i in range(2,n+1):ps.append(float(rng.randint(105,116) if i%2==0 else rng.randint(120,137)))
        if rng.random()<.5:ps=[-p for p in ps]
        rows=atoms(ps)
        fast,_=build_candidates(rows);slow,_=build_candidates(rows,use_nine_shortcut=False)
        keys=lambda g:{(s,c['end_offset']) for s,cs in g.items() for c in cs}
        assert keys(fast)==keys(slow)
        for s,cs in fast.items():
            for c in cs:
                e=c['end_offset']
                if e-s+1<5:continue
                prices=[rows[k]['p2'] for k in range(s+2,e+1,2)]
                extreme=max(prices) if rows[s]['direction']=='up' else min(prices)
                assert isclose(rows[e]['p2'],extreme,rel_tol=0,abs_tol=1e-10)
        a=_endpoint_audit(payload(rows)['final_units'][0],rows,
            use_visual_segment_endpoints=True,require_relative_terminal_extreme=True)
        prices=ps[3::2]
        extreme=max(prices) if ps[1]>ps[0] else min(prices)
        assert a['relative_terminal_audit']['end_is_relative_extreme']==(ps[-1]==extreme)


@pytest.mark.parametrize('sign',[1,-1])
@pytest.mark.parametrize('points',[[100,112,105,120,110,118],[105,110,100,120,108,115]])
def test_existing_endpoint_failure_keeps_its_original_diagnostic(sign,points):
    rows=atoms([sign*p for p in points])
    a=audit_final_same_level_walks(payload(rows))['unit_audits'][0]
    assert a['endpoint_audit']['status']=='endpoint_extreme_violation'
    assert 'endpoint_not_at_required_extremes' in a['issue_types']
