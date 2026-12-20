"""Isolated V71. Build hard structural evidence on just the currently visible suffix.
Offsets in an edge are zero-based and half-open. Source idx is never an array index.
No request to this module supplies any symbols, manual labels, old state or prices to match.
"""
from collections import defaultdict
from functools import lru_cache
from chan_recursive_engine.pipeline import l0_whole_priority as base
from chan_recursive_engine.pipeline.internal_rebound_boundary import InternalReboundBoundaryGuard
from chan_recursive_engine.pipeline.source_segment_contract import checked_source_rows
from chan_recursive_engine.pipeline.l0_rule_policy import completion_available_frontier
from chan_recursive_engine.pipeline.v66_completeness import _unsplit_continuation_blocked_reasons
from chan_recursive_engine.pipeline.l0_third_bsp import L0ThirdBspContext
from chan_recursive_engine.pipeline.l0_role_prefix import V9OpenRolePrefixIndex

ONE="v71_adjacent_once"
SHORT="terminal_short_reverse_origin_break"
FORCE=frozenset({"formal_center_nine_member_upgrade_completion","formal_center_opposite_core_crossing_completion",
 "formal_center_member_overlap_bridge_completion","reverse_third_bsp_completion",
 "same_direction_third_bsp_return_completion","entry_tail_reference_third_bsp",
 "confirmed_prefix_third_bsp_follow","cross_boundary_reference_third_bsp","terminal_reverse_third_bsp_pending"})
DIRECT=frozenset({"immediate_strict_reverse","confirmed_reverse_atom_origin_break",
 "confirmed_legal_reverse_origin_break","reverse_third_bsp_completion","same_direction_third_bsp_return_completion",
 "formal_center_opposite_core_crossing_completion","formal_center_member_overlap_bridge_completion",
 "formal_center_nine_member_upgrade_completion"})

def geometry(rows):
    """The chosen quotes come from real endpoints. Use full extrema for scoring."""
    memo={}
    def facts(i,j):
        if (i,j) not in memo:
            x=rows[i]['p1'];y=rows[j-1]['p2']
            low=min(r['low'] for r in rows[i:j]);high=max(r['high'] for r in rows[i:j])
            a,b=(low,high) if y>x else (high,low)
            memo[i,j]=round(abs(x-a),10),round(abs(y-b),10),round(abs(x-y),10)
        return memo[i,j]
    return facts

def edges(g):
    return {(i,c['end_offset']+1):c for i,cs in g.items() for c in cs}

def channel(w):
    return w.get('confirmation_channel','')

class Graph:
    def __init__(self,r,pred=None,*,support=True):
        self.r=r;self.n=n=len(r);self.pred=pred
        self.facts=geometry(r)
        self.ctx=ctx=L0ThirdBspContext(r,protect_origin_prefix=True)
        self.lookup=by={v['idx']:v for v in r}
        pc=base._new_v28_endpoint_proof_cache(r,third_bsp_context=ctx,segment_by_idx=by)
        self.raw,diag=base.build_candidates(r,endpoint_policy='legacy_compatible',third_bsp_context=ctx,
            _apply_reverse_origin_gate=False,_segment_by_idx=by,_v28_proof_cache=pc)
        self.rawedges=edges(self.raw)
        kw=dict(third_bsp_context=ctx,segment_by_idx=by,proof_cache=pc)
        q0,_=base._v27_extreme_reverse_filtered_graph(r,self.raw,**kw)
        self.q,self.rejected,self.qual=base._v30_three_seg_strict_successor_qualified_graph(r,self.raw,q0,**kw)
        self.head=base._fixed_head_confirmed_prefix_third_bsp_follow_facts(r,r,self.raw,
            fixed_classification_head=pred is not None,policy='legacy_compatible')
        if self.head:self.q=base._inject_confirmed_prefix_third_bsp_follow_qualification(self.q,self.head)
        self.strict=base._v30_q0_survivor_graph(q0,self.q)
        self.hard=edges(self.strict)
        self.candidates=edges(self.q)
        self.open_roles=V9OpenRolePrefixIndex(r,preserve_non_extreme_front_members=True)
        self.open_cache={};self.holds={}
        self.injected=set()
        self.done={};self.proofs={};self.once={};self.must={}
        if n<4:return
        co,proof=base._v27_completed_candidate_graph(r,self.q,
            allow_strict_successor_confirmation=True,strict_confirmation_graph=self.strict,
            strict_successor_qualification_witnesses=self.qual,
            allow_legal_reverse_origin_break_confirmation=True,
            allow_reverse_third_bsp_completion=True,allow_same_direction_third_bsp_return_completion=True,
            allow_origin_prefix_member_overlap_completion=False,
            allow_terminal_pending_reverse_confirmation=True,raw_structure_graph=self.raw,
            terminal_physical_end_offset=n-1,terminal_pending_allowed=self.open,
            member_overlap_boundary_sink=self.must,**kw)
        if self.head:
            co,proof=base._inject_confirmed_prefix_third_bsp_follow_completion(co,proof,self.q,self.head,r)
        self.done=edges(co);self.proofs=dict(proof)
        # V67: at the moving origin the preceding independent completion can already be frozen.
        if pred is not None and (0,3) in self.rawedges and (0,3) not in self.done and pred['independent'] and pred['at']<r[3]['idx']:
            a=self.rawedges[0,3]
            if pred['direction']!=a['direction'] and a.get('partition_endpoint_status')=='three_segment_terminal_extreme_soft':
                w=base._v50_confirmed_reverse_atom_origin_break_witness(r,a,strict_edges=frozenset(self.hard),allow_nonextreme_three_segment_end=True)
                if w:
                    self.done[0,3]=a;self.proofs[0,3]=dict(w,independent_predecessor_required=True)
        # A legal complete role reading can absorb an internal origin breach only
        # when the shorter counter-movement is not a required independent boundary.
        self.absorptions()
        if support:self.single_support()

    def absorptions(self):
        r=self.r
        for (i,j),c in self.rawedges.items():
            if (i,j) in self.candidates or j-i<7 or not base._possible_reverse_origin_break(r,i,j):continue
            if not base._candidate_terminal_is_v28_qualified(r,c,third_bsp_context=self.ctx,segment_by_idx=self.lookup):continue
            w=base._reverse_origin_witness_from_graph(r,self.q,i,j)
            if not w:continue
            if any(i<=a and b<j and channel(p) in FORCE for (a,b),p in self.proofs.items() if a==i):continue
            # Never use new availability as the root of another qualification.
            self.candidates[i,j]=c; self.injected.add((i,j))
            if j>=self.n:continue
            direct=base._v27_reverse_structure_confirmation_witness(r,self.strict,c)
            if direct and self.independent(c,direct['reverse_structure_range']):
                self.proofs[i,j]=dict(direct,absorption_rechecked=True)
                self.done[i,j]=c

    def open(self,i):
        if i in self.open_cache:return self.open_cache[i]
        r=self.r; n=len(r)
        if i>=n:return False
        if n-i==1:return True
        if self.head and self.head.get('status')=='wait' and i==0:
            self.open_cache[i]=True;return True
        span=r[i:]
        reasons=_unsplit_continuation_blocked_reasons(span,span,third_bsp_context=self.ctx,
            stable_ddgg_fn=base.stable_terminal_unabsorbable_ddgg_witness,
            forming_bsp_fn=base._forming_tail_third_bsp_facts, open_role_index=self.open_roles,
            domain_start_offset=i,domain_end_offset=n-1,stop_after_first_block=True)
        valid=not reasons
        if valid and base._reverse_origin_witness_from_graph(r,self.q,i,n-1,include_break_at_end=True):
            valid=(i,n) in self.injected
        self.open_cache[i]=valid
        return valid

    def independent(self,c,segment_range):
        if not hasattr(self,'guard'):self.guard=InternalReboundBoundaryGuard(self.r,physical_rows=self.r)
        return self.guard.observation(c,dict(confirmation_channel='immediate_strict_reverse',
                                      reverse_structure_range=segment_range)) is None

    def single_support(self):
        r=self.r
        eligible=defaultdict(list); standalone={}
        for (j,k),p in self.proofs.items():
            if channel(p) not in DIRECT or (j,k) not in self.done:continue
            a,b,_=self.facts(j,k)
            if a or not b or k>=len(r):continue
            if (j,k) not in self.hard and not (k-j==3 and self.done[j,k].get('qualified_by_strict_successor') and channel(p)=='immediate_strict_reverse'
                  and p.get('confirmation_root_natural_q0') and p.get('confirmation_root_terminal_is_directional_extreme')):continue
            eligible[j].append(k)
        for (i,j),c in self.hard.items():
            if (i,j) in self.done or j not in eligible or any(self.facts(i,j)[:2]):continue
            for k in eligible[j]:
                if not self.independent(c,[r[j]['idx'],r[k-1]['idx']]):continue
                if j:
                    if j not in standalone:standalone[j]=Graph(r[j:],None,support=False)
                    sub=standalone[j]
                    p=sub.proofs.get((0,k-j))
                    if not p or channel(p) not in DIRECT:continue
                self.once[i,j,k]=dict(confirmation_channel=ONE,reverse=(j,k),native=channel(p),
                    confirmation_effective_seg_idx=max(p['confirmation_effective_seg_idx'],self.proofs[j,k]['confirmation_effective_seg_idx']),
                    evidence_confirmation_asof_seg_idx=r[-1]['idx'])

