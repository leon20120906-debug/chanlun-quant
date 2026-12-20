"""V71 isolated chronological selection. All local offsets are half-open."""
from .evidence import *
from .evidence import _unsplit_continuation_blocked_reasons
from statistics import median
from dataclasses import dataclass
from collections import Counter
import hashlib,json

def median_gate(values,turn):
    m=median(abs(y-x) for x,y in zip(values,values[1:]))
    v=values[turn]
    gap=(max(values)-v if v>values[0] else v-min(values))
    return gap>1e-10 and gap>=m-1e-10

def key_from_facts(fs,unchanged,indices):
    quality=tuple((int(a>0)+int(b>0),int(b>0) if ix==0 else 0) for ix,(a,b,c) in enumerate(fs))
    # Compare quality only at comparable positions. Number of legs as a tie
    # breaker follows max error, total error and the preserved fluctuation.
    worst=max(max(a,b) for a,b,c in fs)
    total=round(sum(a+b for a,b,c in fs),10)
    wave=round(sum(c for a,b,c in fs),10)
    return quality,worst,total,-wave,len(fs),not unchanged,indices

def prefer(a,b):
    aq,bq=a[0],b[0];n=min(len(aq),len(bq))
    if aq[:n]!=bq[:n]:return aq[:n]<bq[:n]
    return a[1:]<b[1:]

def adjacent(seq):
    return zip((0,)+seq,seq)

def best_price(v,seqs,old=None):
    def key(seq):
        fs=[]
        for a,b in adjacent(seq):
            sub=v[a:b+1]; lo,hi=min(sub),max(sub)
            s,e=(lo,hi) if sub[-1]>sub[0] else (hi,lo)
            fs.append((round(abs(sub[0]-s),10),round(abs(sub[-1]-e),10),round(abs(sub[-1]-sub[0]),10)))
        return key_from_facts(fs,seq==old,seq)
    best=None
    for path in seqs:
        if best is None or prefer(key(path),key(best)):best=path
    return best

def preview_turns(r):
    """Mutable preview pivot at a genuine low/high, never a formal segment."""
    if not r:return []
    v=[r[0]['p1']]+[z['p2'] for z in r]
    top=max if r[0]['direction']=='up' else min
    j=top(range(1,len(v)),key=v.__getitem__)
    return [j] if j==len(r) else [j,len(r)]

@dataclass(frozen=True)
class Path:
    ends:tuple
    proofs:tuple
    def signature(self):return self.ends

def hook(w):
    return channel(w) in (SHORT,'terminal_reverse_third_bsp_pending','terminal_pending_reverse_no_extreme')

def open_watch(g,i):
    if i>=g.n:return False
    if g.open(i):return True
    if i==0 and g.pred is not None and not any(a==i for a,b in g.done):
        rows=g.r
        if base._fixed_origin_break_wait(rows):
            if g.open_roles.witness(0,len(rows)-1) is not None:return False
            if base.stable_terminal_unabsorbable_ddgg_witness(rows,allow_failed_breakout_return=True):return False
            if base._reverse_origin_witness_from_graph(rows,g.q,0,len(rows)-1,include_break_at_end=True):return False
            return base._forming_tail_third_bsp_facts(rows,third_bsp_context=g.ctx,preserve_non_extreme_front_members=True)['passed']
    return False

def enumerate_paths(g):
    # Production proofs are created first, potential rights are a different set.
    branches=defaultdict(list);n=g.n
    for (i,j),w in g.proofs.items():
        if (i,j) not in g.done or j>=n:continue
        if g.pred is None and i==0 and g.facts(i,j)[0]:continue
        if completion_available_frontier(w)>g.r[-1]['idx']:raise ValueError('future')
        branches[i].append(((j,),(w,)))
    for (i,j,k),w in g.once.items():
        branches[i].append(((j,k),(w,g.proofs[j,k])))
    demanded={i:j for (i,j),proof in g.must.items() if (i,j) in g.done and channel(proof)=='entry_tail_reference_third_bsp' and proof.get('hard_cut_kind')=='reached_legal_entry_tail_reference'}
    @lru_cache(None)
    def suffix(i):
        seq=[]
        if open_watch(g,i) and i not in demanded:seq.append(Path((),()))
        for ends,ws in branches[i]:
            if i in demanded and ends[0]!=demanded[i]:continue
            if channel(ws[0])==SHORT and ends[0]-i==3 and g.open(i):continue
            for alt in suffix(ends[-1]):
                if hook(ws[-1]) and alt.ends:continue
                if alt.proofs and alt.proofs[0].get('independent_predecessor_required'):
                    if not base._independent_predecessor_confirmed_before(ws[-1],alt.proofs[0]['confirmation_effective_seg_idx']):continue
                seq.append(Path(ends+alt.ends,ws+alt.proofs))
                if len(seq)>20000:raise OverflowError('selection_budget')
        return seq
    result=suffix(0)
    suffix.cache_clear()
    return result

def compare(g,paths,prior,counters):
    n=g.n;r=g.r;v=[r[0]['p1']]+[z['p2'] for z in r]
    def priority(p):
        special=[]
        for h,(i,j) in enumerate(adjacent(p.ends)):
            if channel(p.proofs[h]) in FORCE:
                special.append((i,j))
        return special
    # A forced boundary is considered only at a reachable left end.
    # Seats decided on a previous tick are not reopened.
    def folds(p):
        ix=(0,)+p.ends
        return {(i,j) for t,(i,j) in enumerate(adjacent(p.ends)) if t>0 and
          (channel(p.proofs[t]) in DIRECT or channel(p.proofs[t]) in FORCE)
          and ((t+1<len(p.ends)) or any(k==j and b>j for k,b in g.candidates))}
    # Protect selected, evidenced boundaries. A label on an unselected
    # branch does not create a barrier on competing interpretations.
    candidates_force=set().union(*(priority(p) for p in paths))
    prior_edges=set(adjacent(prior))
    # Only final selections are protected by V68, never a previous preview.
    # Every previously committed edge is outside this suffix.
    forced=set()
    forced.update((i,j) for i,j in candidates_force if channel(g.proofs.get((i,j),{})).startswith('formal_center_'))
    def hard(p):
        matched=set(adjacent(p.ends))
        return tuple((a,b) in matched for a,b in sorted(forced))
    if forced:
        win=max(hard(p) for p in paths)
        paths=[p for p in paths if hard(p)==win]
    # A fully soft middle leg needs an actual independent predecessor
    # protected by the prefix and no better feasible alternative at this origin.
    if len(paths)>1:
        for depth in range(max(len(p.ends) for p in paths)):
            def quality(p):
                if len(p.ends)<=depth:return None
                i=p.ends[depth-1] if depth else 0
                return int(all(g.facts(i,p.ends[depth])[:2]))
            strong={p.ends[:depth] for p in paths if quality(p)==0}
            paths=[p for p in paths if not (quality(p)==1 and p.ends[:depth] in strong)]
    complete=[p for p in paths if p.ends]
    if not complete:return paths[0]
    if any(not p.ends for p in paths) and not candidates_force:
        # An admissible unsplit tail still has priority unless a separately
        # completed reversal and the subsequent formed leg require a fold.
        if not any(folds(p) for p in complete):
            return next(p for p in paths if not p.ends)
    paths=complete
    # Resolve the connected disagreements only; compare at earliest reconnection.
    baseline=next((p for p in paths if p.ends==prior),None)
    def compare_local(a,b):
        if a.ends==b.ends:return False
        ca=(0,)+a.ends;cb=(0,)+b.ends
        offset=0
        while offset+1<min(len(ca),len(cb)) and ca[offset+1]==cb[offset+1]:offset+=1
        left=ca[offset]
        shared=sorted(set(ca[offset+1:])&set(cb[offset+1:]))
        right=shared[0] if shared else n
        # If a difference shares the return boundary, widen until it joins.
        for z in shared:
            right=z
            aa=ca[ca.index(z)+1:];bb=cb[cb.index(z)+1:]
            if aa[:1]==bb[:1]:break
            right=n
        if right>left and len(ca)>offset+2 and len(cb)>offset+2 and right>max(ca[offset+2],cb[offset+2]):counters['expand']+=1
        aa=tuple(t for t in ca[offset+1:] if t<=right)
        bb=tuple(t for t in cb[offset+1:] if t<=right)
        if baseline:
            extremes={min(v[left:right+1]),max(v[left:right+1])}
            keep={v[t] for t in baseline.ends if left<t<right} & extremes
            x,y=keep-{v[t] for t in aa},keep-{v[t] for t in bb}
            if len(x)!=len(y):return len(x)<len(y)
        fa={(i,j) for i,j in folds(a) if left<=i and j<=right}
        fb={(i,j) for i,j in folds(b) if left<=i and j<=right}
        # Retain an independent fold in preference to swallowing the entire turn.
        def swallowed(folds_,other):
            return any(any(l<=i and j<=u and (l<i or u>j) for l,u in zip((left,)+other,other)) for i,j in folds_)
        ax,bx=swallowed(fa,bb),swallowed(fb,aa)
        if ax!=bx and not (fa and fb):return ax
        if not aa or not bb:return bool(aa)
        if baseline and (a is baseline or b is baseline) and not ax and not bx and aa[-1]==bb[-1]:
            base_seq=(left,)+tuple(z for z in prior if left<z<=right)
            if len(base_seq)>=3:
                if not any(median_gate(v[i:k+1],j-i) for i,j,k in zip(base_seq,base_seq[1:],base_seq[2:])):
                    return a is baseline
                counters['review']+=1
        def key(pp,ends):
            fs=[g.facts(i,j) for i,j in zip((left,)+ends,ends)]
            return key_from_facts(fs,pp is baseline,ends)
        # Avoid a gratuitous split if the alternative remains a legal whole
        # over the same source. Retain completion evidence ahead of a raw tail.
        ka=key(a,aa);kb=key(b,bb)
        if ka[0][:1]==kb[0][:1] and aa[-1]!=bb[-1] and len(aa)==len(bb)==1:
            return g.facts(left,aa[0])[2]>g.facts(left,bb[0])[2]
        return prefer(ka,kb)
    win=baseline or paths[0]
    for challenger in sorted(paths,key=lambda p:p.ends):
        if compare_local(challenger,win):win=challenger
    return win

def guarded_freeze_boundary_witness(g, a, b, read_idx):
    """The selected edge's separate causal freeze proof (decision 3A)."""
    witness = g.must.get((a, b))
    if not (witness and (a, b) in g.done
            and channel(witness) == 'entry_tail_reference_third_bsp'
            and witness.get('hard_cut_kind') == 'reached_legal_entry_tail_reference'
            and completion_available_frontier(witness) <= read_idx
            and g.open(b)):
        return None
    return witness


def whole_explains_inner_reference(g,a,b,proof):
    if channel(proof)!='reverse_third_bsp_completion':return False
    e=proof.get('third_bsp_event') or {}
    if not (e.get('reference_kind')=='origin_prefix_first_three' and e.get('origin_prefix_reference') and e.get('relation_to_walk')=='reverse'):
        return False
    member=set(e.get('center_member_global_indices') or ())
    if len(member)!=3:return False
    w=g.ctx.select_role_interpretation(g.r[a:b],apply_bsp_gate=True,preserve_non_extreme_front_members=True)
    if not w.get('valid'):return False
    centers=w.get('centers') or []
    if len(centers)<3:return False
    sign=1 if g.r[a]['direction']=='up' else -1
    ordered=lambda one,two: one['gg']<two['dd'] if sign>0 else one['dd']>two['gg']
    for i in range(1,len(centers)-1):
        m={g.r[a+k]['idx'] for k in centers[i]['member_relative_offsets']}
        if member<=m and ordered(centers[i-1],centers[i]) and ordered(centers[i],centers[i+1]):
            return True
    return False

def ordinary_terminal_has_unresolved_family(g, winner, moves, keep):
    """A rejoining route does not retire its independently completed open sibling."""
    if keep < 2:
        return False
    a, b, proof = moves[keep - 1]
    if (channel(proof) != 'immediate_strict_reverse' or (a, b) in g.must
            or channel(moves[keep - 2][2]) != 'immediate_strict_reverse'):
        return False
    paths = getattr(g, '_guard_legal_paths', ())
    if len(paths) < 2:
        return False
    prefix = winner.ends[:keep-1]
    family = [p for p in paths if len(p.ends) > len(prefix)
              and p.ends[:len(prefix)] == prefix and p.ends[len(prefix)] != b]
    rejoining_prefixes = set()
    for p in family:
        if b in p.ends:
            i = p.ends.index(b)
            rejoining_prefixes.update(p.ends[:n] for n in range(len(prefix)+1, i+1))
    if not rejoining_prefixes:
        return False
    for p in family:
        if p.ends not in rejoining_prefixes:
            continue
        # Do not displace a whole segment for an optional opening leg with
        # a non-extreme endpoint; that is a split candidate, not equal footing.
        start_dev, end_dev, _ = g.facts(a, p.ends[len(prefix)])
        if start_dev or end_dev:
            continue
        # Actual left and right completion proofs, not a bare preview or a
        # one-shot borrowed leg. These are already legal in this observed batch.
        right = p.proofs[len(prefix):]
        routes = {channel(w) for w in right if not whole_explains_inner_reference(g,a,b,w)}
        if ONE in routes or not any(
                c in {'reverse_third_bsp_completion', 'same_direction_third_bsp_return_completion',
                      'confirmed_reverse_atom_origin_break', 'confirmed_legal_reverse_origin_break',
                      'unabsorbable_continuation_successor_completion'}
                or c.startswith('formal_center_') for c in routes):
            continue
        if g.open(p.ends[-1]):
            return True
    return False


"""
R4F experiment: recover a blocked completed prefix with explicit center-exit evidence.
The structurally valid first-source full-range exception is *not* an endpoint extreme.
This optional confirmation lane never changes geometric truth, membership or a hard gate.
"""
def _continuation_reasons(g,i,h):
    s=g.r[i:h]
    return _unsplit_continuation_blocked_reasons(
        s,s,third_bsp_context=g.ctx,
        stable_ddgg_fn=base.stable_terminal_unabsorbable_ddgg_witness,
        forming_bsp_fn=base._forming_tail_third_bsp_facts,
        open_role_index=g.open_roles,domain_start_offset=i,domain_end_offset=h-1)

CENTER_EXIT_BRIDGE='center_exit_nonextreme_rooted_successor_bridge'

def center_exit_bridges(g):
    """Return extra proofs only for a fixed, audited, same-level upper-layer domain."""
    if g.pred is None or not g.r[0].get('source_level'):
        return {}
    r=g.r; seen=r[-1]['idx']
    rights=defaultdict(list)
    for (a,b),w in g.proofs.items():
        if (a,b) in g.done and channel(w)=='immediate_strict_reverse':
            rights[a].append((b,w))
    if not rights:return {}
    reasons={}
    result={}
    for (i,j),c in sorted(g.candidates.items()):
        if not rights.get(j) or (i,j) not in g.hard or (i,j) in g.proofs:
            continue
        if (c.get('partition_endpoint_status')!='allowed_first_segment_full_range_exception'
            or not c.get('strict_start_endpoint_is_extreme')
            or not c.get('first_segment_spans_full_range')
            or c.get('strict_end_endpoint_is_extreme') or g.open(i)):
            continue
        if any(t.get('is_sure') is not True for t in r[i:j]):continue
        if any(i<=a<j and (a,b)!=(i,j) for a,b in g.must):continue
        role=g.ctx.select_role_interpretation(r[i:j],apply_bsp_gate=True,preserve_non_extreme_front_members=True)
        centers=role.get('centers',())
        roles=role.get('segment_roles',())
        if not role.get('valid') or len(centers)!=1 or not roles:continue
        z=centers[0]; direct=c['direction']; end=r[j-1]['p2']
        if roles[0]['role']!='connector' or roles[-1]['role']!='leave':continue
        if not (end>z['zg'] if direct=='up' else end<z['zd']):continue
        eligible={}
        for b,w in sorted(rights[j],key=lambda x:x[0]):
            native=[r[j]['idx'],r[b-1]['idx']]
            root=w.get('confirmation_root_range',())
            ready=w['confirmation_effective_seg_idx']
            if (direct==r[j]['direction'] or len(root)!=2
                or not native[-1]<root[0]<=root[1]<=seen or ready!=root[1]
                or not w.get('confirmation_root_natural_q0')
                or not w.get('confirmation_root_terminal_is_directional_extreme')
                or w.get('confirmation_root_direction')!=direct
                or completion_available_frontier(w)>seen
                or not g.independent(c,native)):
                continue
            n=root[1]-r[0]['idx']+1
            reason=reasons.setdefault((i,n),None)
            if reason is None: reasons[i,n]=reason=_continuation_reasons(g,i,n)
            if 'center_dd_gg_overlap' not in reason:continue
            eligible[b]=dict(right_completed=native,right_root=list(root),right_confirmation=ready)
        if eligible:
            b=min(eligible,key=lambda k:(eligible[k]['right_confirmation'],k))
            result[i,j]=dict(confirmation_channel=CENTER_EXIT_BRIDGE,
                 policy='same_level_center_exit_independent_successor',confirmation_effective_seg_idx=eligible[b]['right_confirmation'],
                 boundary_decision_asof_seg_idx=seen,evidence_confirmation_asof_seg_idx=seen,
                 bridge_center_member_indices=[r[i+x]['idx'] for x in z['member_relative_offsets']],
                 bridge_center_core=[z['zd'],z['zg']],bridge_center_range=[z['dd'],z['gg']],
                 bridge_right_completed=eligible[b]['right_completed'],bridge_right_root=eligible[b]['right_root'],
                 bridge_required_next_offset=b,bridge_right_options=list(eligible.values()),
                 endpoint_is_directional_extreme=False,requires_unabsorbable_center_overlap=True)
    return result

def blocked_center_exit_paths(g, counters):
    """No mutation survives a failed rescue. Run the same full path enumerator under all hard gates."""
    added=center_exit_bridges(g)
    if not added:return []
    for (i,j),w in added.items():g.done[i,j]=g.candidates[i,j];g.proofs[i,j]=w
    ok=[]
    try:
        for p in enumerate_paths(g):
            if all(channel(w)!=CENTER_EXIT_BRIDGE or (k+1<len(p.ends) and
                        p.ends[k+1]==w['bridge_required_next_offset'])
                   for k,w in enumerate(p.proofs)):
                ok.append(p)
    finally:
        active={(i,j) for p in ok for i,j in adjacent(p.ends)}
        for edge in added.keys()-active:
            del g.done[edge];del g.proofs[edge]
    if ok:counters['blocked_center_exit_witnessed']+=1
    return ok


def decide(g,prior,counters):
    paths=enumerate_paths(g)
    if not paths and g.r[0].get('source_level') in {'L0','L1','L2'} and g.r[0].get('seen_root') is not None:
        paths=blocked_center_exit_paths(g,counters)
    g._guard_legal_paths=paths
    if not paths:return (),None,'blocked'
    winner=compare(g,paths,prior,counters)
    if not winner.ends:return (),winner,'forming'
    cut=len(winner.ends);r=g.r
    # Competitors only affect the prefix from their own start. A later
    # breach alone never retires a candidate. Require a legal continuation.
    indexes=defaultdict(list)
    for (i,j) in g.candidates:indexes[i].append(j)
    competing=[]
    for h,(i,j) in enumerate(adjacent(winner.ends)):
        w=winner.proofs[h];ch=channel(w)
        if ch in FORCE or w.get('independent_predecessor_required'):continue
        short=ch==SHORT and j-i==3
        if short and (g.open(i) or any(p.ends[:h]==winner.ends[:h] and p.ends[h:h+1]!=(j,) for p in paths)):
            cut=h;break
        cur=g.facts(i,j);sg=1 if r[i]['direction']=='up' else -1
        for t in indexes[i]:
            if t==j or t>=g.n:continue
            # Completed competing routes have already taken part in ranking.
            if any(p.ends[:h]==winner.ends[:h] and p.ends[h:h+1]==(t,) for p in paths):continue
            st,en,amp=g.facts(i,t)
            if int(bool(st))+int(bool(en))>int(bool(cur[0]))+int(bool(cur[1])) or en:continue
            if not (cur[1] or (cur[0] and not st) or sg*(r[t-1]['p2']-r[j-1]['p2'])>1e-10):continue
            if not g.open(t) and not any(k<g.n and g.open(k) for k in indexes[t]):continue
            if r[t]['direction']==r[i]['direction']:continue
            competing.append(winner.ends[:h]+(t,))
            cut=h;break
        if cut==h:break
        if cur[0] and cur[1]:
            # Never put a double deviation at a free first origin.
            # The preceding extreme must be protected by the actual prefix.
            pred_good=(h and bool(winner.proofs[h-1])) or (not h and g.pred is not None)
            if not pred_good or ch not in DIRECT|FORCE|{'unabsorbable_continuation_successor_completion'}:
                cut=h;break
    # Compare families, not individual completions: a family rejoins if a
    # legal continuation can reach one of the winner's subsequent boundaries.
    groups={}
    for alt in paths:
        if not alt.ends or alt is winner:continue
        h=0
        for a,b in zip(winner.ends,alt.ends):
            if a!=b:break
            h+=1
        if h>=cut or h>=len(alt.ends):continue
        groups.setdefault((h,alt.ends[h]),set()).update(alt.ends[h:])
    for (h,_),available in groups.items():
        if h<cut and available.isdisjoint(winner.ends[h:]):
            cut=h
            counters['unjoined']+=1
    if competing:
        shared=0
        for v,other in zip(winner.ends,competing[0]):
            if v!=other:break
            shared+=1
        cut=min(cut,shared)
    if cut and channel(winner.proofs[cut-1])==ONE:cut-=1
    return tuple((i,j,winner.proofs[h]) for h,(i,j) in enumerate(adjacent(winner.ends)) if h<cut),winner,('waiting' if cut<len(winner.ends) else 'commit')

