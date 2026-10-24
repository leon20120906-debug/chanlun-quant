"""Historical tie tests adapted only where the approved front-extension order differs.
Original expectations and oracle are preserved in review/history.
"""
import random
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import minimum_completed_prefix_path as prefer_front, _furthest_completed_prefix_path as prefer_front_fallback
from chan_recursive_engine.pipeline.l0_whole_priority import minimum_completed_prefix_path, _furthest_completed_prefix_path

def edge(start,length,penalty=0):
    return {'start_offset':start,'end_offset':start+length-1,'direction':'up' if start%2==0 else 'down','strict_endpoint_extreme_score':2-penalty}

def test_same_walk_count_prefers_five_five_over_three_seven():
    graph={0:[edge(0,3),edge(0,5,1)],3:[edge(3,7)],5:[edge(5,5)]}
    assert prefer_front(10,graph).edges==((0,5,True),(5,10,True))

def test_front_extension_precedes_global_three_count():
    graph={0:[edge(0,13),edge(0,9)],13:[edge(13,3)],16:[edge(16,3)],9:[edge(9,5)],14:[edge(14,5)]}
    assert prefer_front(19,graph).edges==((0,13,True),(13,16,True),(16,19,True))

def test_fewer_total_walks_still_beats_zero_threes():
    graph={0:[edge(0,3),edge(0,5)],3:[edge(3,3)],6:[edge(6,19)],5:[edge(5,5)],10:[edge(10,5)],15:[edge(15,5)],20:[edge(20,5)]}
    assert prefer_front(25,graph).walk_count==3

def test_three_still_selected_when_only_cover():
    graph={0:[edge(0,3)],3:[edge(3,3)]}
    assert prefer_front(6,graph).edges==((0,3,True),(3,6,True))

def test_full_cover_priority_and_tail_eligibility_unchanged():
    graph={0:[edge(0,3),edge(0,5)],3:[edge(3,3)]}
    assert prefer_front(6,graph).edges==((0,3,True),(3,6,True))
    assert prefer_front(7,{},terminal_allowed=lambda s:False) is None
    assert prefer_front(7,{},terminal_allowed=lambda s:True).edges==((0,7,False),)

def test_fallback_prefers_longest_prefix_before_counting_three():
    graph={0:[edge(0,3),edge(0,5)],3:[edge(3,3)]}
    path=prefer_front_fallback(7,graph)
    assert path.edges==((0,3,True),(3,6,True),(6,7,False))

def test_fallback_same_prefix_uses_same_single_tiebreak():
    graph={0:[edge(0,3),edge(0,5,1)],3:[edge(3,7)],5:[edge(5,5)]}
    assert prefer_front_fallback(12,graph).edges==((0,5,True),(5,10,True),(10,12,False))

def all_paths(size,graph,pos=0,prior=''):
    if pos==size:
        yield (0,0,(),0,0),()
        return
    options=graph.get(pos,[])
    if not options:
        yield (1,0,(),0,size-pos),((pos,size,False),)
    for c in options:
        if c['direction']==prior:continue
        end=c['end_offset']+1
        for t,es in all_paths(size,graph,end,c['direction']):
            yield (t[0],t[1]+1,(pos-end,)+t[2],t[3]+2-c['strict_endpoint_extreme_score'],t[4]),((pos,end,True),)+es

def test_small_random_graphs_match_exhaustive_global_optimum():
    rng=random.Random(20260916)
    for _ in range(300):
        n=rng.randint(3,20);g={}
        for s in range(n):
            for length in range(3,n-s+1,2):
                if rng.random()<0.4:g.setdefault(s,[]).append(edge(s,length,rng.randrange(3)))
        paths=list(all_paths(n,g)); result=prefer_front(n,g)
        best=min(c for c,_ in paths)
        lookup={(s,c['end_offset']+1):c for s,cs in g.items() for c in cs}
        actual=(int(result.unresolved_segment_count>0),result.walk_count,tuple(s-e for s,e,w in result.edges if w),result.endpoint_penalty,result.unresolved_segment_count)
        assert actual==best
        assert sum(e-s for s,e,w in result.edges)==n
