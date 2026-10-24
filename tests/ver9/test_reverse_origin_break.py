"""A legal reverse walk breaking a legal prefix origin forbids later remerge."""
from copy import deepcopy
from functools import lru_cache
import random
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import (
    build_candidates, normalize_source, classify_l0_whole_priority, RULE_VERSION,
    REVERSE_ORIGIN_FAILURE, _filter_reverse_origin_candidates,
    _reverse_origin_witness_from_graph, recompute_reverse_origin_witness,
)
from chan_recursive_engine.pipeline.final_walk_audit import (
    audit_final_same_level_walks, formal_structure_issue_types,
    classify_final_walk_issue_severity,
)

P=[2903.29,2914.31,2909.63,2921.47,2912.91,2922.33,2908.78,2919.03,2894.13,2923.62]
CONT=[2911.18,2921.27,2916.57,2920.20,2915.77,2926.41]

def atoms(points,start=1):
    return normalize_source([dict(idx=start+i,p1=a,p2=b,is_sure=True)
                             for i,(a,b) in enumerate(zip(points,points[1:]))])

def fake(rows,level='L0',unit_type='walk',policy='legacy_compatible'):
    ids=[r['idx'] for r in rows]
    return dict(rule_version=RULE_VERSION,base_level=level,rules={'endpoint_policy':policy},
                segments=rows,final_units=[dict(final_unit_id=0,unit_type=unit_type,
                direction=rows[0]['direction'],start_seg_idx=ids[0],end_seg_idx=ids[-1],
                segment_indices=ids,segment_count=len(ids),is_sure=True,
                reverse_origin_audit={'passed':True,'witness':None})])

def edges(graph):
    return {(int(c['start_offset']),int(c['end_offset'])) for v in graph.values() for c in v}

@pytest.mark.parametrize('level',['L0','L1','L2','L3','L4'])
@pytest.mark.parametrize('sign',[1,-1])
def test_real_break_at_all_levels_and_mirror(level,sign):
    rows=atoms([sign*p for p in P],611);saved=deepcopy(rows)
    raw,_=build_candidates(rows,_apply_reverse_origin_gate=False)
    graph,diag=build_candidates(rows)
    assert (0,8) in edges(raw) and (0,8) not in edges(graph)
    assert {(0,4),(5,7)} <= edges(graph)
    proof=next(p for p in diag['sample_reverse_origin_witnesses'] if p['range']==[611,619])
    assert proof['prefix_range']==[611,615] and proof['reverse_range']==[616,618]
    assert proof['origin_price']==sign*2903.29 and proof['reverse_end_price']==sign*2894.13
    # A fabricated current-version output is rejected from raw prices, not flags.
    audit=audit_final_same_level_walks(fake(rows,level))
    assert REVERSE_ORIGIN_FAILURE in audit['unit_audits'][0]['issue_types']
    assert REVERSE_ORIGIN_FAILURE in formal_structure_issue_types(audit['unit_audits'][0])
    assert classify_final_walk_issue_severity(audit['unit_audits'][0],input_segment_count=len(rows),base_level=level)=='severe'
    assert rows==saved

@pytest.mark.parametrize('level',['L0','L1','L2','L3','L4'])
@pytest.mark.parametrize('sign',[1,-1])
def test_actual_partition_is_recomputed_not_forced_number(level,sign):
    rows=atoms([sign*p for p in P+CONT],901)
    output=classify_l0_whole_priority(rows,base_level=level)
    assert [(u['start_seg_idx'],u['end_seg_idx']) for u in output['final_units']]==[(901,905),(906,908),(909,915)]
    assert audit_final_same_level_walks(output)['fail_count']==0
    covered=[i for u in output['final_units'] for i in u['segment_indices']]
    assert covered==[r['idx'] for r in rows]

@pytest.mark.parametrize('sign',[1,-1])
@pytest.mark.parametrize('points',[
    [105,115,108,118,100,120],              # only one reverse atom
    [100,112,105,118,109,120,108,115,101,125], # swing low lower, origin intact
    [100,112,105,118,109,120,108,115,100,125], # equal origin
    [100,112,105,118,109,120,108,115,100-5e-11,125], # existing EPSILON
])
def test_existing_exceptions_and_nonbreaks_remain(sign,points):
    rows=atoms([sign*p for p in points]);raw,_=build_candidates(rows,_apply_reverse_origin_gate=False)
    new,_=build_candidates(rows)
    assert (0,len(rows)-1) in edges(raw)
    assert (0,len(rows)-1) in edges(new)
    assert recompute_reverse_origin_witness(rows) is None
    assert audit_final_same_level_walks(fake(rows))['fail_count']==0

@pytest.mark.parametrize('offset',[0,2,4,5,6,7])
def test_unconfirmed_witness_atom_does_not_assert_break(offset):
    rows=atoms(P);rows[offset]['is_sure']=False
    g,_=build_candidates(rows)
    assert (0,8) in edges(g)
    assert recompute_reverse_origin_witness(rows) is None


def test_unconfirmed_later_rebound_does_not_erase_known_break():
    rows=atoms(P);rows[-1]['is_sure']=False
    assert recompute_reverse_origin_witness(rows) is not None

@pytest.mark.parametrize('sign',[1,-1])
def test_pending_cannot_hide_completed_break(sign):
    rows=atoms([sign*p for p in P[:9]]) # ends exactly at B's completion, even 8 atoms
    a=audit_final_same_level_walks(fake(rows,unit_type='boundary_pending'))
    assert REVERSE_ORIGIN_FAILURE in a['unit_audits'][0]['issue_types']

@pytest.mark.parametrize('sign',[1,-1])
def test_strict_unchanged_and_short_candidates_unchanged(sign):
    rows=atoms([sign*p for p in P+CONT])
    for policy in ['legacy_compatible','strict']:
        raw,_=build_candidates(rows,endpoint_policy=policy,_apply_reverse_origin_gate=False)
        g,_=build_candidates(rows,endpoint_policy=policy)
        assert {(s,e) for s,e in edges(raw) if e-s<6}=={(s,e) for s,e in edges(g) if e-s<6}
        if policy=='strict': assert edges(raw)==edges(g)

@pytest.mark.parametrize('starts',[[0],[0,5],[1,4,8],[5],[8]])
def test_partial_start_scope_has_complete_shorter_dependencies(starts):
    rows=atoms(P+CONT)
    all_g,_=build_candidates(rows)
    part,_=build_candidates(rows,_start_offsets=starts)
    assert edges(part)=={(s,e) for s,e in edges(all_g) if s in starts}


def test_absent_legal_reverse_is_not_invented_from_alternating_prices():
    rows=atoms(P);raw,_=build_candidates(rows,_apply_reverse_origin_gate=False)
    # Graph-level negative control: legal B is absent, despite matching prices.
    del raw[5]
    g,rejected=_filter_reverse_origin_candidates(rows,raw)
    assert (0,8) in edges(g)
    assert not any(p['range']==[1,9] for p in rejected)


def test_confirmed_candidate_evidence_does_not_depend_on_DP_choice():
    rows=atoms(P)
    raw,_=build_candidates(rows,_apply_reverse_origin_gate=False)
    # No classification call or selected path exists here.
    legal,rejected=_filter_reverse_origin_candidates(rows,raw)
    assert (0,8) not in edges(legal) and rejected


def test_random_filter_matches_independent_recursive_definition():
    rng=random.Random(87121)
    total=0
    for _ in range(140):
        pts=[100.0]
        for i in range(rng.randrange(7,20)):
            pts.append(pts[-1]+(1 if i%2==0 else -1)*rng.randrange(1,22))
        rows=atoms(pts)
        for row in rows:
            if rng.random()<.04:row['is_sure']=False
        raw,_=build_candidates(rows,_apply_reverse_origin_gate=False)
        raw_edges=edges(raw)
        @lru_cache(None)
        def valid(s,e):
            if (s,e) not in raw_edges:return False
            for a in range(s+2,e-3,2):
                for b in range(a+3,e,2):
                    if not all(r.get('is_sure') is not False for r in rows[s:b+1]):continue
                    p=rows[b]['p2'];origin=rows[s]['p1']
                    breaks=p<origin-1e-10 if rows[s]['direction']=='up' else p>origin+1e-10
                    if breaks and valid(s,a) and valid(a+1,b):return False
            return True
        expected={e for e in raw_edges if valid(*e)}
        graph,_=build_candidates(rows)
        slow,_=build_candidates(rows,use_nine_shortcut=False)
        assert edges(graph)==expected==edges(slow)
        starts=sorted(set(rng.randrange(len(rows)) for _ in range(3)))
        part,_=build_candidates(rows,_start_offsets=starts)
        assert edges(part)=={(s,e) for s,e in expected if s in starts}
        total+=len(raw_edges)
    assert total>500
