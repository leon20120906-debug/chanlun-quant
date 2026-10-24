"""V20: one complete, jointly legal role witness, at every recursive level."""
from copy import deepcopy
import random
import pytest
from chan_recursive_engine.pipeline.l0_whole_priority import (
    normalize_source, build_candidates, classify_l0_whole_priority,
    V9NineRoleFeasibilityIndex, V9UnabsorbableDdggIndex,
)
from chan_recursive_engine.pipeline.l0_movement_classifier import (
    _detect_complete_walk_internal_centers_v2 as parse,
    _l0_v2_hard_structure_violations as hard,
)
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.final_walk_audit import audit_final_same_level_walks

P258=[2765.98,2757.22,2763.93,2751.99,2760.93,2748.21,2755.96,2748.21,2754.19,2744.57]
P164=[2724.50,2714.20,2716.80,2709.69,2717.21,2710.40,2714.40,2708.57,2712.79,2702.64,2711.49,2702.52]

def atoms(prices,start=1):
    return normalize_source([dict(idx=start+i,p1=a,p2=b,low=min(a,b),high=max(a,b),
        direction='up' if b>a else 'down',is_sure=True,
        t1=f'2025.01.01 00:{i:02d}:00',t2=f'2025.01.01 00:{i+1:02d}:00')
        for i,(a,b) in enumerate(zip(prices,prices[1:]))])

def keys(graph):
    return {(s,c['end_offset']) for s,cs in graph.items() for c in cs}

@pytest.mark.parametrize('level',['L0','L1','L2','L3','L4'])
@pytest.mark.parametrize('sign',[1,-1])
def test_three_atom_entry_is_real_admissible_interpretation(level,sign):
    rows=atoms([sign*p for p in P258]); saved=deepcopy(rows)
    result=classify_l0_whole_priority(rows,base_level=level)
    walks=[u for u in result['final_units'] if u['unit_type']=='walk']
    assert [w['segment_count'] for w in walks]==[9]
    roles=walks[0]['l0_whole_priority_role_facts']
    assert roles['candidate_selection']['entry_relative_offsets']==[0,1,2]
    assert [c['core_relative_offsets'] for c in roles['centers']]==[[3,4,5]]
    assert [c['member_relative_offsets'] for c in roles['centers']]==[[3,4,5,6,7]]
    assert roles['terminal_leave_relative_offsets']==[8]
    assert roles['protected_structure_violations']==[]
    assert roles['candidate_selection']['alternative_ddgg_candidate_indices']
    assert audit_final_same_level_walks(result)['fail_count']==0
    assert result['validation']['is_valid_full_cover'] and rows==saved

@pytest.mark.parametrize('sign',[1,-1])
def test_eleven_atom_previous_case_follows_same_rule(sign):
    rows=atoms([sign*p for p in P164]); roles=parse(rows,policy='ver9')
    assert roles['protected_structure_violations']==[]
    assert roles['centers'][0]['member_count']==7
    assert roles['candidate_selection']['entry_relative_offsets']==[0,1,2]
    assert (0,10) in keys(build_candidates(rows)[0])

@pytest.mark.parametrize('sign',[1,-1])
def test_258_to_268_still_fails_endpoint_gate(sign):
    rows=atoms([sign*p for p in P258+[2758.83,2753.86]])
    assert (0,8) in keys(build_candidates(rows)[0])
    assert (0,10) not in keys(build_candidates(rows)[0])

@pytest.mark.parametrize('prices',[
 [0,10,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,9,4,12],
 [0,10,4,9,5,15,12,14,12,14,12,14,12,14,12,14,12,14,12,14,12,14,12,18],
])
@pytest.mark.parametrize('sign',[1,-1])
def test_true_nine_and_hidden_center_not_renamed_away(prices,sign):
    rows=atoms([sign*p for p in prices]);roles=parse(rows,policy='ver9')
    assert 'center_segment_count_gte_9' in roles['protected_structure_violations']
    assert not roles['candidate_selection']['selected_interpretation_hard_clean']
    assert (0,len(rows)-1) not in keys(build_candidates(rows)[0])

@pytest.mark.parametrize('sign',[1,-1])
def test_cannot_splice_passes_from_different_interpretations(sign):
    rows=atoms([sign*p for p in P258])
    # The early chain fails DDGG, the later structurally clean chain fails
    # this independent gate. Neither full chain passes ALL checks.
    def gate(cs):
        return ['third_bsp_return_to_center_after_confirmation'] if cs[0]['core_relative_offsets'][0]==3 else []
    role=parse(rows,policy='ver9',interpretation_validator=gate)
    assert not role['candidate_selection']['selected_interpretation_hard_clean']
    assert role['protected_structure_violations']

@pytest.mark.parametrize('field',['core_relative_offsets','member_relative_offsets','zd','dd','segment_roles'])
def test_independent_audit_rejects_forged_stored_roles(field):
    p=classify_l0_whole_priority(atoms(P258));p=deepcopy(p)
    r=p['final_units'][0]['l0_whole_priority_role_facts']
    if field=='segment_roles': r[field][0]['role']='center_member'
    elif field in ['zd','dd']:r['centers'][0][field]+=0.1
    else:r['centers'][0][field]=r['centers'][0][field][1:]
    audit=audit_final_same_level_walks(p)
    assert audit['fail_count']==1
    assert 'selected_role_witness_mismatch' in str(audit)

@pytest.mark.parametrize('seed',[17,258,164])
def test_shortcut_and_full_role_solver_agree_random_windows(seed):
    rng=random.Random(seed)
    # Same source used for both gate paths; no regenerated prices between runs.
    for _ in range(100):
        n=rng.randrange(5,26);p=[100.]
        for i in range(n):p.append(p[-1]+(1 if i%2==0 else -1)*rng.randrange(1,16))
        rows=atoms(p); ctx=L0ThirdBspContext(rows)
        fast=build_candidates(rows,third_bsp_context=ctx,use_nine_shortcut=True)[0]
        slow=build_candidates(rows,third_bsp_context=ctx,use_nine_shortcut=False)[0]
        assert keys(fast)==keys(slow)
        # Every accepted witness must have unique exact role coverage and
        # all independent member envelopes non-overlapping (touching fails).
        for start,cs in fast.items():
            for c in cs:
                rr=rows[start:c['end_offset']+1]
                roles=ctx.select_role_interpretation(rr)
                assert roles['protected_structure_violations']==[]
                assert [r['relative_offset'] for r in roles['segment_roles']]==list(range(len(rr)))
                assigned=[]
                for center in roles['centers']:
                    m=center['member_relative_offsets'];assigned.extend(m)
                    assert len(m)<9 and len(m)%2==1
                    assert m==list(range(m[0],m[-1]+1))
                    core=center['core_relative_offsets'];cr=[rr[x] for x in core]
                    assert center['zd']==max(x['low'] for x in cr)
                    assert center['zg']==min(x['high'] for x in cr)
                    assert center['dd']==min(rr[x]['low'] for x in m)
                    assert center['gg']==max(rr[x]['high'] for x in m)
                assert len(assigned)==len(set(assigned))
                for i,a in enumerate(roles['centers']):
                    for b in roles['centers'][i+1:]:
                        assert max(a['dd'],b['dd'])>min(a['gg'],b['gg'])

@pytest.mark.parametrize('low,allowed',[(107,False),(108,False),(109,True)])
@pytest.mark.parametrize('sign',[1,-1])
def test_real_selected_ddgg_overlap_and_touch_still_rejected(low,allowed,sign):
    rows=atoms([sign*p for p in [80,108,98,106,100,126,110,120,low,138]])
    r=parse(rows,policy='ver9')
    assert (not r['protected_structure_violations'])==allowed
    if not allowed:
        assert r['candidate_selection']['alternative_ddgg_candidate_indices']
        assert not r['candidate_selection']['selected_interpretation_hard_clean']
    assert ((0,8) in keys(build_candidates(rows)[0]))==allowed


def brute_role_chains(rows):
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
    def dfs(chain):
        last=chain[-1]
        opts=[c for c in cs if c['s']>last['e'] and (c['z'][1]<last['z'][0] or c['z'][0]>last['z'][1])]
        if not opts:
            if not hidden(last['e']+1,n-1,True):result.append(tuple(c['s'] for c in chain))
            return
        for c in opts:
            if c['e']-c['s']+1>=9 or hidden(last['e']+1,c['s']-1) or hidden(last['e']+1,c['s']-1,True):continue
            if any(max(c['dd'],d['dd'])<=min(c['gg'],d['gg']) for d in chain):continue
            dfs(chain+[c])
    for c in cs:
        if c['e']-c['s']+1<9 and not hidden(0,c['s']-1) and not hidden(0,c['s']-1,True):dfs([c])
    return result

@pytest.mark.parametrize('seed',[19,266,330])
def test_role_existence_matches_independent_raw_price_enumeration(seed):
    rng=random.Random(seed)
    for _ in range(200):
        n=rng.choice([3,5,7,9,11,13,15,17,19,21,23]);p=[100.]
        for i in range(n):p.append(p[-1]+(1 if i%2==0 else -1)*rng.randrange(1,21))
        rows=atoms(p); expected=brute_role_chains(rows);actual=parse(rows,policy='ver9')
        assert (not actual['protected_structure_violations'])==bool(expected)
        if expected:
            starts=tuple(c['core_relative_offsets'][0] for c in actual['centers'])
            assert starts==min(expected)

@pytest.mark.parametrize('seed',[33,189,772])
def test_open_prefix_never_rejects_a_known_legal_completion(seed):
    from chan_recursive_engine.pipeline.l0_role_prefix import V9OpenRolePrefixIndex
    rng=random.Random(seed)
    for _ in range(200):
        p=[100.]
        for i in range(31):p.append(p[-1]+(1 if i%2==0 else -1)*rng.randrange(1,16))
        rows=atoms(p);index=V9OpenRolePrefixIndex(rows)
        for end in range(4,31,2):
            r=parse(rows[:end+1],policy='ver9')
            if not r['protected_structure_violations']:
                for prefix_end in range(4,end+1):
                    assert index.witness(0,prefix_end) is None


def test_open_tail_does_not_discard_future_core_option_or_hide_internal_conflict():
    from chan_recursive_engine.pipeline.l0_role_prefix import V9OpenRolePrefixIndex
    # A later partial core can still reassign the end: do not prematurely reject.
    rows=atoms([80,108,98,106,100,126,110,120,107,138])
    assert V9OpenRolePrefixIndex(rows).witness() is None
    # Real saved L1 case, not a hardcoded production branch. By seg207 all
    # alternatives are blocked internally; allowing an unknown last core
    # cannot move that conflict outside the physical left boundary.
    p=[3323.37,3348.51,3287.56,3313.23,3298.24,3325.2,3245.19,3330.41,3271.21,
       3391.77,3350.81,3360.27,3332.91,3384.43,3360.85,3403.24,3339.2,3367.66,3293.33,3338.0]
    rows=atoms(p);index=V9OpenRolePrefixIndex(rows)
    assert index.witness(0,16) is None
    witness=index.witness(0,18)
    assert witness is not None and 'center_dd_gg_overlap' in witness['blocking_conditions']
    # Both odd and even tails must use this evidence, without source mutation.
    rows=atoms(p+[3300.0]);index=V9OpenRolePrefixIndex(rows)
    assert index.witness() is not None
    rows[-1]['is_sure']=False
    assert V9OpenRolePrefixIndex(rows).witness() is None
