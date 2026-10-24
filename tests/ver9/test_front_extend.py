"""Exact global feasibility and minimum count, then earlier legal extension."""
from copy import deepcopy
import random
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import (
    minimum_completed_prefix_path, _furthest_completed_prefix_path,
    classify_l0_whole_priority, build_candidates,
)
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks


def edge(start, length, penalty=0):
    return dict(start_offset=start, end_offset=start+length-1,
                direction='up' if start % 2 == 0 else 'down',
                strict_endpoint_extreme_score=2-penalty)


def lengths(path):
    return tuple(e-s for s,e,w in path.edges if w)


@pytest.mark.parametrize('solver',[minimum_completed_prefix_path,_furthest_completed_prefix_path])
def test_nine_three_three_beats_seven_five_three(solver):
    graph={0:[edge(0,7),edge(0,9)],7:[edge(7,5)],9:[edge(9,3)],12:[edge(12,3)]}
    original=deepcopy(graph)
    assert lengths(solver(15,graph))==(9,3,3)
    assert graph==original


@pytest.mark.parametrize('solver',[minimum_completed_prefix_path,_furthest_completed_prefix_path])
def test_thirteen_three_three_beats_nine_five_five(solver):
    g={0:[edge(0,13),edge(0,9)],13:[edge(13,3)],16:[edge(16,3)],9:[edge(9,5)],14:[edge(14,5)]}
    assert lengths(solver(19,g))==(13,3,3)


@pytest.mark.parametrize('solver',[minimum_completed_prefix_path,_furthest_completed_prefix_path])
def test_compare_later_difference_when_first_lengths_equal(solver):
    g={0:[edge(0,3)],3:[edge(3,7),edge(3,9)],10:[edge(10,5)],12:[edge(12,3)],15:[edge(15,3)]}
    assert lengths(solver(18,g))==(3,9,3,3)


@pytest.mark.parametrize('solver',[minimum_completed_prefix_path,_furthest_completed_prefix_path])
def test_longer_legal_prefix_can_outweigh_endpoint_score(solver):
    g={0:[edge(0,3),edge(0,5,2)],3:[edge(3,7)],5:[edge(5,5,2)]}
    p=solver(10,g)
    assert lengths(p)==(5,5)
    assert p.endpoint_penalty==4


@pytest.mark.parametrize('solver',[minimum_completed_prefix_path,_furthest_completed_prefix_path])
def test_minimum_total_count_is_still_primary(solver):
    # A longer first edge would require five walks; the shorter one requires three.
    g={0:[edge(0,3),edge(0,5)],3:[edge(3,3)],6:[edge(6,19)],
       5:[edge(5,5)],10:[edge(10,5)],15:[edge(15,5)],20:[edge(20,5)]}
    assert lengths(solver(25,g))==(3,3,19)


@pytest.mark.parametrize('solver',[minimum_completed_prefix_path,_furthest_completed_prefix_path])
def test_longer_head_does_not_override_full_cover(solver):
    g={0:[edge(0,3),edge(0,5)],3:[edge(3,3)]}
    assert solver(6,g).edges==((0,3,True),(3,6,True))


def test_no_available_continuation_cannot_be_hidden_in_pending():
    g={0:[edge(0,3)],3:[edge(3,3)]}
    assert minimum_completed_prefix_path(7,g).edges==((0,3,True),(3,6,True),(6,7,False))
    assert minimum_completed_prefix_path(7,{},terminal_allowed=lambda s:False) is None
    assert minimum_completed_prefix_path(7,{},terminal_allowed=lambda s:True).edges==((0,7,False),)


def test_two_forming_paths_use_count_then_earlier_length():
    g={0:[edge(0,3),edge(0,5)],3:[edge(3,7)],5:[edge(5,3)]}
    # Both have two walks plus a genuine terminal; earlier extension is primary.
    assert minimum_completed_prefix_path(12,g).edges==((0,5,True),(5,8,True),(8,12,False))
    # Failure fallback keeps maximal coverage primary, not the above tail ranking.
    assert _furthest_completed_prefix_path(12,g).edges==((0,3,True),(3,10,True),(10,12,False))


def test_fallback_at_same_reached_prefix_uses_earlier_extension():
    g={0:[edge(0,7),edge(0,9)],7:[edge(7,5)],9:[edge(9,3)],12:[edge(12,3)]}
    assert _furthest_completed_prefix_path(18,g).edges==((0,9,True),(9,12,True),(12,15,True),(15,18,False))


@pytest.mark.parametrize('solver',[minimum_completed_prefix_path,_furthest_completed_prefix_path])
def test_no_arbitrary_candidate_length_cap(solver):
    assert lengths(solver(501,{0:[edge(0,501)]}))==(501,)
    assert solver(0,{}).edges==()


def enumerate_paths(n,g,pos=0,prior='',fallback=False,allowed=None):
    if pos==n:
        yield ()
        return
    options=g.get(pos,[])
    if fallback or (not options and (allowed is None or allowed(pos))):
        yield ((pos,n,False),)
    for c in options:
        if c['direction']==prior:continue
        e=c['end_offset']+1
        for t in enumerate_paths(n,g,e,c['direction'],fallback,allowed):
            yield ((pos,e,True),)+t


def cost(es,lookup,fallback=False):
    unresolved=sum(e-s for s,e,w in es if not w)
    ws=[(s,e) for s,e,w in es if w]
    pen=sum(2-lookup[(s,e)]['strict_endpoint_extreme_score'] for s,e in ws)
    common=(len(ws),tuple(s-e for s,e in ws),pen)
    return (unresolved,*common) if fallback else (int(unresolved>0),*common,unresolved)


@pytest.mark.parametrize('fallback',[False,True])
@pytest.mark.parametrize('seed',[10,102,20260917])
def test_matches_exhaustive_oracle(fallback,seed):
    rng=random.Random(seed)
    for _ in range(250):
        n=rng.randint(0,22);g={}
        for s in range(n):
            for k in range(3,n-s+1,2):
                if rng.random()<.38:g.setdefault(s,[]).append(edge(s,k,rng.randrange(3)))
            if s in g:rng.shuffle(g[s])
        lookup={(s,c['end_offset']+1):c for s,cs in g.items() for c in cs}
        # Vary normal-tail eligibility, preserving the original stop rule.
        stops={s for s in range(n) if rng.random()<.75}
        allowed=lambda s:s in stops
        paths=list(enumerate_paths(n,g,fallback=fallback,allowed=allowed))
        p=_furthest_completed_prefix_path(n,g) if fallback else minimum_completed_prefix_path(n,g,terminal_allowed=allowed)
        if not paths:
            assert p is None
            continue
        best=min(cost(es,lookup,fallback) for es in paths)
        assert p is not None and cost(p.edges,lookup,fallback)==best
        assert sum(e-s for s,e,w in p.edges)==n


REAL_POINTS=[2724.50,2714.20,2716.80,2709.69,2717.21,2710.40,2714.40,
             2708.57,2712.79,2702.64,2711.49,2702.52,2717.15,2698.89,2702.71,2689.15]

def atoms(points):
    return [dict(idx=i+1,p1=a,p2=b,low=min(a,b),high=max(a,b),
                 direction='up' if b>a else 'down',is_sure=True,
                 t1=f'2025.01.01 00:{i:02}:00',t2=f'2025.01.01 00:{i+1:02}:00')
            for i,(a,b) in enumerate(zip(points,points[1:]))]


@pytest.mark.parametrize('level',['L0','L1','L2','L3','L4'])
@pytest.mark.parametrize('sign',[1,-1])
def test_real_price_geometry_nine_three_three_all_levels(level,sign):
    # Same price excerpt, relabelled from 1 for this unit test. Full context is
    # separately verified against the complete formal L0 saved input.
    rows=atoms([sign*x for x in REAL_POINTS]);original=deepcopy(rows)
    p=classify_l0_whole_priority(rows,base_level=level)
    ws=[u for u in p['final_units'] if u['unit_type']=='walk']
    assert [u['segment_count'] for u in ws]==[9,3,3]
    assert audit_final_same_level_walks(p)['fail_count']==0
    assert p['validation']['is_valid_full_cover']
    assert p['whole_priority_diagnostics']['objective']['three_seg_count_is_objective'] is False
    assert rows==original


@pytest.mark.parametrize('sign',[1,-1])
def test_candidate_gate_does_not_stop_after_five_is_rejected(sign):
    g,_=build_candidates(atoms([sign*x for x in REAL_POINTS]))
    assert [c['end_offset']+1 for c in g[0]]==[9,7,3] or sorted(c['end_offset']+1 for c in g[0])==[3,7,9]
    # 11, 13, 15 fail retained structure guards; maximizing head never adds them.
    assert not {11,13,15}.intersection(c['end_offset']+1 for c in g[0])
