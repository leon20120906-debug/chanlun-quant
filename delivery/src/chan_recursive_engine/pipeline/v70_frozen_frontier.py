"""Exact per-request book of frozen completion eligibility.

Only cutoff events whose effective source is already present are activated.
No trace, outcome mask or external persisted decisions are read.
"""
from bisect import bisect_left
from collections import Counter
from heapq import heappush, heappop
from .v70_incremental_prefix import _shift_candidate, STRUCTURAL_CHANNELS

SIDE = ("rooted", "legacy", "v66_rooted", "v66_legacy")
class FrozenFrontier:
    def __init__(self, ctx):
        self.ctx=ctx
        self.base=self.through=-1
        self.counters=Counter()
        self.v47=[]
        self.completion=[]
        self.ready47={}
        self.ready={}
        self.epoch=0
        self.keys47=()
        self.keys=()

    def _at(self, idx):
        return bisect_left(self.ctx.indices,idx)+1

    def _enqueue(self,s):
        c=self.ctx
        opts=c.qualified_candidates.get(s,())
        aux=c.has_pre_barrier_snapshot
        margin=max(c.max_edge_len+4,24)
        for option in opts:
            e=int(option["end_offset"])+1
            k=(s,e)
            g=c.pure_v47_boundaries.get(k)
            h=c.entry_tail_boundaries.get(k)
            for source in (g,h):
                if source is not None:
                    self.epoch+=1
                    heappush(self.v47,(max(e,self._at(source[0])),self.epoch,k))
            if k in c.edge_is_terminal_only:
                continue
            complete=c.completed_by_edge.get(k)
            requirements=[e,c.rebound_dead_at[s],e+c.max_rev_len_at[e]+1,c.open_role_dead_at[e]]
            maps=(c.rooted_by_edge,c.legacy_by_edge,c.v66_rooted_by_edge,c.v66_legacy_by_edge)
            bound=tuple(m.get(k) for m in maps) if aux else ()
            cross=c.cross_boundary_by_edge.get(k) if aux else None
            requirements.extend(self._at(m[0]) for m in (*bound,cross) if m is not None)
            if complete is None:
                requirements.append(e+margin+1)
            else:
                available=c.edge_base_avail_idx.get(k)
                if available is None:continue
                requirements.append(self._at(available))
            self.epoch+=1
            heappush(self.completion,(max(requirements),self.epoch,k,complete,bound,cross))
            self.counters["completion_dependencies_added"]+=1

    def advance(self, base, through):
        c=self.ctx
        if base!=self.base or through<self.through:
            previous=base
            self.base=base
            self.v47.clear()
            self.completion.clear()
            self.ready.clear()
            self.ready47.clear()
            self.keys47=self.keys=()
            self.counters["reseed"]+=1
        else:
            previous=self.through
            self.counters["append_or_repeat"]+=1
        for s in range(previous,through):self._enqueue(s)
        end_idx=c.indices[through-1]
        dirty47=bool(self.v47 and self.v47[0][0]<=through)
        dirty=bool(self.completion and self.completion[0][0]<=through)
        while self.v47 and self.v47[0][0]<=through:
            _,_,k=heappop(self.v47)
            primary=c.pure_v47_boundaries.get(k)
            alternative=c.entry_tail_boundaries.get(k)
            choice=primary if primary is not None and primary[0]<=end_idx else alternative
            assert choice is not None and choice[0]<=end_idx
            self.ready47[k]=choice[1]
        while self.completion and self.completion[0][0]<=through:
            _,_,k,complete,maps,cross=heappop(self.completion)
            self.ready[k]=(complete,maps,cross)
            self.counters["completion_events"]+=1
        order=lambda k:(k[0], self._positions(k[0])[k[1]])
        if dirty:self.keys=tuple(sorted(self.ready,key=order))
        if dirty47:self.keys47=tuple(sorted(self.ready47,key=order))
        self.through=through

    def materialize(self,base,through):
        self.advance(base,through)
        c=self.ctx
        idx=c.indices[through-1]
        def clock(witness):
            x=dict(witness)
            if str(x.get("confirmation_channel") or "") in STRUCTURAL_CHANNELS:
                x["boundary_decision_asof_seg_idx"]=idx
                x["evidence_confirmation_asof_seg_idx"]=max(idx,int(x.get("confirmation_effective_seg_idx") or 0))
            return x
        def local(k):return k[0]-base,k[1]-base
        # The old build visits candidate starts and options in source order.
        # Preserve that order even when multiple clocks activate differently.
        edges={}
        sides={name:{} for name in SIDE} if c.has_pre_barrier_snapshot else {}
        cross_edges={}
        for k in self.keys:
            e=local(k)
            cand, maps, cross=self.ready[k]
            edges[e]=None if cand is None else (_shift_candidate(cand,shift=base,through_idx=idx),clock(c.confirmations[k]))
            for n,value in zip(SIDE,maps):
                if value is not None:sides[n][e]=clock(value[1])
            if cross is not None:
                cross_edges[e]=(_shift_candidate(cross[1],shift=base,through_idx=idx),dict(cross[2]))
        if c.has_pre_barrier_snapshot:sides["cross_boundary"]=cross_edges
        sides.update(shared_span_reasons_cache=c.shared_span_reasons_cache,
                     shared_full_tail_reasons_cache=c.shared_full_tail_reasons_cache)
        return edges,{local(k):dict(self.ready47[k]) for k in self.keys47},sides

    def _positions(self,s):
        if not hasattr(self,"order"):self.order={}
        if s not in self.order:
            self.order[s]={int(v["end_offset"])+1:i for i,v in reversed(list(enumerate(self.ctx.qualified_candidates.get(s,()))))}
        return self.order[s]
