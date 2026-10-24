"""V9 later-center / initial-extreme atom intersection, independent of fullspan."""
from copy import deepcopy
import random
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import (
    normalize_source, build_candidates, classify_l0_whole_priority, RULE_VERSION,
)
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2 as parse,
    _l0_v2_hard_structure_violations as hard,
)
from chan_recursive_engine.pipeline.l0_extreme_seg_guard import (
    initial_extreme_segment_witnesses as witnesses, INITIAL_EXTREME_OVERLAP_FAILURE as FAILURE,
)
from chan_recursive_engine.pipeline.final_walk_audit import (
    audit_final_same_level_walks, formal_structure_issue_types,
    classify_final_walk_issue_severity,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext

P=[3045.75,2956.30,3004.47,2992.89,3015.35,2994.59,3013.85,3002.07,3018.02,
   2974.45,2991.99,2976.40,2990.51,2972.05]


def atoms(points,start=101):
    return normalize_source([dict(idx=start+i,p1=a,p2=b,is_sure=True)
        for i,(a,b) in enumerate(zip(points,points[1:]))])


def edges(graph):
    return {(s,c['end_offset']) for s,cs in graph.items() for c in cs}


def fake(rows,level='L0'):
    ids=[r['idx'] for r in rows]
    return dict(rule_version=RULE_VERSION,base_level=level,rules={'endpoint_policy':'legacy_compatible'},
        segments=rows,final_units=[dict(final_unit_id=0,unit_type='walk',direction=rows[0]['direction'],
        start_seg_idx=ids[0],end_seg_idx=ids[-1],segment_indices=ids,segment_count=len(rows),is_sure=True,
        initial_extreme_segment_audit={'passed':True,'witnesses':[]})])


@pytest.mark.parametrize('level',['L0','L1','L2','L3','L4'])
@pytest.mark.parametrize('sign',[1,-1])
def test_real_13_splits_to_3_5_5_without_fixed_indices(level,sign):
    rows=atoms([sign*p for p in P],1001);saved=deepcopy(rows)
    graph,_=build_candidates(rows)
    assert (0,12) not in edges(graph)
    assert {(0,2),(3,7),(8,12)} <= edges(graph)
    payload=classify_l0_whole_priority(rows,base_level=level)
    assert [u['segment_count'] for u in payload['final_units']]==[3,5,5]
    assert audit_final_same_level_walks(payload)['fail_count']==0
    assert [j for u in payload['final_units'] for j in u['segment_indices']]==[r['idx'] for r in rows]
    assert rows==saved


@pytest.mark.parametrize('sign',[1,-1])
@pytest.mark.parametrize('first_end,relation,admitted',[
    (2956.3,'contained_by_segment',False),
    (2982.0,'partial_overlap',False),
    (2991.99,'touch',False),
    (2992.0,None,True),
])
def test_partial_contact_and_disjoint_real_roles(first_end,relation,admitted,sign):
    p=P.copy();p[1]=first_end;rows=atoms([sign*x for x in p]);roles=parse(rows,policy='ver9')
    assert ((0,12) in edges(build_candidates(rows)[0])) == admitted
    assert (not roles['protected_structure_violations']) == admitted
    if not admitted:
        assert roles['protected_structure_violations']==[FAILURE]
        w=roles['initial_extreme_overlap_witnesses'][0]
        assert w['relation']==relation
        assert w['initial_segment_fullspan']==(first_end==2956.3)
        assert w['center_ordinal']==2
        assert len(w['center_member_indices'])==3
    else:
        assert roles['initial_extreme_overlap_witnesses']==[]


@pytest.mark.parametrize('level',['L0','L1','L2','L3','L4'])
@pytest.mark.parametrize('sign',[1,-1])
def test_audit_rebuilds_and_rejects_false_pass_flag(level,sign):
    rows=atoms([sign*p for p in P]);a=audit_final_same_level_walks(fake(rows,level))
    assert a['fail_count']==1
    assert FAILURE in a['unit_audits'][0]['issue_types']
    assert FAILURE in formal_structure_issue_types(a['unit_audits'][0])
    assert classify_final_walk_issue_severity(a['unit_audits'][0],input_segment_count=len(rows),base_level=level)=='severe'


@pytest.mark.parametrize('sign',[1,-1])
def test_independent_hard_gate_ignores_false_ddgg_and_protection(sign):
    rows=atoms([sign*p for p in P]);role=parse(rows,policy='ver9')
    role=deepcopy(role);role['protected_structure_violations']=[]
    for c in role['centers']:c['dd']=-1000;c['gg']=-999
    assert FAILURE in hard({'segment_indices':[r['idx'] for r in rows]},segment_by_idx={r['idx']:r for r in rows},policy='ver9',role_payload=role)
    assert witnesses(rows,role['centers'])[0]['relation']=='contained_by_segment'


@pytest.mark.parametrize('sign',[1,-1])
def test_three_and_single_center_fullspan_unchanged(sign):
    for p in [P[:4],[100,120,105,115,108,118]]:
        rows=atoms([sign*x for x in p]);r=parse(rows,policy='ver9')
        assert len(r['centers'])<=1 and not r['protected_structure_violations']
        assert (0,len(rows)-1) in edges(build_candidates(rows)[0])
        assert not witnesses(rows,r['centers'])


@pytest.mark.parametrize('sign',[1,-1])
def test_legacy_role_policy_not_given_new_constraint(sign):
    rows=atoms([sign*x for x in P]);r=parse(rows,policy='legacy')
    assert FAILURE not in r.get('protected_structure_violations',[])
    assert 'initial_extreme_overlap_witnesses' not in r


@pytest.mark.parametrize('first_end,admitted',[(2982,False),(2992.0,True)])
def test_partial_overlap_is_not_limited_to_endpoint_exception_profile(first_end,admitted):
    p=P.copy();p[1]=first_end;rows=atoms(p)
    # Both endpoints are directional extremes; strict is not an escape hatch
    # from a V9 structural rule. Its endpoint definition itself stays unchanged.
    assert ((0,12) in edges(build_candidates(rows,endpoint_policy='strict')[0]))==admitted


def test_only_candidate_first_origin_extreme_not_arbitrary_interior_atom():
    rows=atoms(P)
    role=parse(rows,policy='ver9');centers=role['centers']
    q=deepcopy(rows);q[0]['p1']=3020;q[2]['p2']=3046
    assert witnesses(q,centers)==[]  # origin no longer the directional maximum
    # Negative control: overlap of the first center is allowed by itself.
    assert witnesses(rows,centers[:1])==[]


@pytest.mark.parametrize('bad_offsets',[[],[9,9,11],[-1,9,10],[9,10,100]])
def test_invalid_member_sources_do_not_become_clean(bad_offsets):
    rows=atoms(P);cs=deepcopy(parse(rows,policy='ver9')['centers']);cs[1]['member_relative_offsets']=bad_offsets
    with pytest.raises(ValueError):witnesses(rows,cs)


def test_comparison_uses_p1p2_and_not_lower_layer_envelopes():
    p=P.copy();p[1]=2992.0;rows=atoms(p);roles=parse(rows,policy='ver9');assert not witnesses(rows,roles['centers'])
    for r in rows:r['low']=-99999;r['high']=99999
    assert not witnesses(rows,roles['centers'])


@pytest.mark.parametrize('seed',[924,936])
def test_random_fast_slow_sparse_same_rule_and_known_completions(seed):
    from chan_recursive_engine.pipeline.l0_role_prefix import V9OpenRolePrefixIndex
    rng=random.Random(seed)
    for _ in range(100):
        p=[100.]
        for i in range(rng.randrange(9,25)):p.append(p[-1]+(1 if i%2==0 else -1)*rng.randrange(1,21))
        rows=atoms(p);ctx=L0ThirdBspContext(rows)
        fast,_=build_candidates(rows,third_bsp_context=ctx)
        slow,_=build_candidates(rows,third_bsp_context=ctx,use_nine_shortcut=False)
        assert edges(fast)==edges(slow)
        starts=[0,2,4]
        sparse,_=build_candidates(rows,third_bsp_context=ctx,_start_offsets=starts)
        assert edges(sparse)=={(s,e)for s,e in edges(fast) if s in starts}
        index=V9OpenRolePrefixIndex(rows)
        for s,e in edges(fast):
            rr=rows[s:e+1];r=ctx.select_role_interpretation(rr)
            assert not r['protected_structure_violations']
            assert witnesses(rr,r['centers'])==[]
            # Original centers never absorb the extreme atom into their members.
            assert all(0 not in c['member_relative_offsets'] for c in r['centers'])
            for last in range(s+4,e+1):assert index.witness(s,last) is None


def test_rejected_chain_cannot_veto_a_clean_alternative():
    # Search one deterministic bounded set of raw sequences for actual alternate
    # clean chains; the independent old-rule oracle enumerates all role starts.
    from test_role_alternatives import brute_role_chains
    rng=random.Random(721024);saw_alternative=False
    for _ in range(300):
        p=[100.]
        for i in range(rng.choice([11,13,15,17,19])):p.append(p[-1]+(1 if i%2==0 else -1)*rng.randrange(1,24))
        rows=atoms(p);old=brute_role_chains(rows)
        expected=[]
        for starts in old:
            # Rebuild each old-oracle chain with its deterministic maximal
            # center members using the raw prices, independent of this guard.
            r=parse(rows,policy='ver9',interpretation_validator=lambda cs,ss=starts: [] if tuple(c['core_relative_offsets'][0]for c in cs)==ss else ['other_role_chain'])
            if not r['protected_structure_violations']:expected.append(starts)
        actual=parse(rows,policy='ver9')
        assert (not actual['protected_structure_violations'])==bool(expected)
        if expected:
            assert tuple(c['core_relative_offsets'][0]for c in actual['centers'])==min(expected)
            if min(old)!=min(expected):saw_alternative=True
    # Existence parity, including rejection cases, is the invariant. Not every
    # random sample is required to contain a replacement first-core pattern.


def independent_raw_role_chains(rows):
    """Small independent raw-price oracle; never uses production core search."""
    n=len(rows);reverse='down' if rows[0]['direction']=='up' else 'up'
    def core(k):
        rr=rows[k:k+3];lo=max(r['low'] for r in rr);hi=min(r['high'] for r in rr)
        return (lo,hi) if len(rr)==3 and lo<=hi else None
    def hidden(s,e,nine=False):
        if e-s+1<(11 if nine else 5):return False
        rev='down' if rows[s]['direction']=='up' else 'up'
        for k in range(s+1,e-(8 if nine else 2)):
            z=core(k)
            if rows[k]['direction']!=rev or z is None:continue
            if not nine:return True
            if all(r['low']<=z[1] and r['high']>=z[0] for r in rows[k+3:k+9]):return True
        return False
    cs=[]
    for k in range(1,n-3):
        z=core(k)
        if rows[k]['direction']==reverse and z is not None:cs.append(dict(s=k,z=z))
    for c in cs:
        k=c['s'];zd,zg=c['z'];limit=n-2
        for d in cs:
            q=d['s']
            if q>k+2 and (rows[q]['low']>zg or rows[q]['high']<zd):limit=q-1;break
        end=k+2;j=k+3
        while j+1<=limit and all(rows[t]['low']<=zg and rows[t]['high']>=zd for t in [j,j+1]):end=j+1;j+=2
        c.update(e=end,dd=min(r['low'] for r in rows[k:end+1]),gg=max(r['high'] for r in rows[k:end+1]))
    if not cs:return [()] if not hidden(0,n-1,True) else []
    result=[]
    def initial_overlap(chain):
        if len(chain)<2:return False
        # Raw source arithmetic, independent of production helper or witness.
        points=[float(r['p1'])for r in rows]+[float(r['p2'])for r in rows]
        origin=rows[0]['p1'];up=rows[0]['p2']>origin
        extreme=min(points) if up else max(points)
        if abs(origin-extreme)>1e-10:return False
        lo=min(rows[0]['p1'],rows[0]['p2']);hi=max(rows[0]['p1'],rows[0]['p2'])
        return any(max(lo,c['dd'])<=min(hi,c['gg']) for c in chain[1:])
    def dfs(chain):
        last=chain[-1]
        opts=[c for c in cs if c['s']>last['e'] and (c['z'][1]<last['z'][0] or c['z'][0]>last['z'][1])]
        if not opts:
            if not hidden(last['e']+1,n-1,True) and not initial_overlap(chain):result.append(tuple(c['s'] for c in chain))
            return
        for c in opts:
            if c['e']-c['s']+1>=9 or hidden(last['e']+1,c['s']-1) or hidden(last['e']+1,c['s']-1,True):continue
            if any(max(c['dd'],d['dd'])<=min(c['gg'],d['gg']) for d in chain):continue
            dfs(chain+[c])
    for c in cs:
        if c['e']-c['s']+1<9 and not hidden(0,c['s']-1) and not hidden(0,c['s']-1,True):dfs([c])
    return result

@pytest.mark.parametrize('seed',[420924,420936])
def test_role_search_matches_independent_raw_price_oracle(seed):
    from test_role_alternatives import brute_role_chains
    rng=random.Random(seed)
    for _ in range(200):
        points=[100.]
        for i in range(rng.choice([3,5,7,9,11,13,15,17,19,21,23,25])):
            points.append(points[-1]+(1 if i%2==0 else -1)*rng.randrange(1,26))
        rr=atoms(points);expected=independent_raw_role_chains(rr)
        result=parse(rr,policy='ver9')
        assert bool(expected)==(not result['protected_structure_violations'])
        if expected:
            assert tuple(c['core_relative_offsets'][0]for c in result['centers'])==min(expected)


def test_overlap_touch_comparison_has_no_added_tolerance():
    p=P.copy();p[1]=2991.99+5e-11;rr=atoms(p)
    centers=[{'member_relative_offsets':list(range(3,8))},{'member_relative_offsets':[9,10,11]}]
    assert witnesses(rr,centers)==[]
