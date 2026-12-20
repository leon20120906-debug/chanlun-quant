"""Source-only handoff to a fixed-origin replay at the very same final horizon.

An outer cold L0 scan already enumerated raw starts before checking reverse
admissibility.  For any *interior* start that raw enumeration reads only the
rows beginning at that start, against the same right edge.  Events use source
ids and candidate-relative coordinates. No Q0, role choice by the classifier,
winner, confirmation or audit state can be imported from a parent solver.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import get_ident
import marshal

from . import l0_whole_priority as L
from . import earlier_extreme_boundary as E
from . import earlier_extreme_history as H
from . import v70_incremental_prefix as V
from . import confirmed_reverse_bsp_boundary as events
from . import same_horizon_queries as native
from . import seeded_candidate_rebuild as seeded
from .v26_tail_scope import tail_scope_memo_binding
from .search_runtime import current_search_runtime

_PASS = ContextVar('private_final_l0_raw_columns',default=None)
_CAP = 80 << 20
_COL = 2 << 20
_MAX_N = 12288
_GONE = (TypeError, KeyError, ValueError, IndexError, AttributeError, OverflowError, RecursionError, EOFError)
_NATIVE = tuple((m,n,getattr(m,n),getattr(m,n).__code__) for m,names in (
    (L,('build_candidates','build_classifier_candidates','_apply_reverse_origin_gate_to_raw_candidates',
        '_filter_reverse_origin_candidates','_single_center_one_sided_endpoint_policy_enabled',
        'rule_configuration','resolve_endpoint_rule_profile')),
    (E,('bridge_source_fields_were_explicit','_last_invalid_source','is_standalone_suffix')),
    (V,('native_raw_slice_readers',)),
)for n in names)


def _valid():
    return (current_search_runtime() is None and V.active_v70_prefix_context() is None
            and E._AUDIT_ANCHOR_REPLAY_CACHE.get() is None and not E.verified_earlier_extreme_anchors()
            and events._AUDIT_INDEPENDENT_BSP_MEMO.get() is None
            and events.prefix_replay_graph_cache() is None and events.prefix_replay_one_sided_endpoint_setting() is None
            and L._V70_REPLAY_SOURCE_BINDING.get() is None and not H.history_replay_active()
            and seeded._PASS.get() is None and seeded._RESUME.get() is None
            and L.active_l0_prepared_window() is None
            and L.RULE_VERSION == native._RULE and L.selected_endpoint_policy() == 'legacy_compatible'
            and L.selected_l0_ruleset() == 'ver9'
            and native._plain is not None and native._plain is native._NATIVE
            and L._v70_native_source_preparation_available() and L._native_graph_pipeline_intact()
            and all(getattr(m,n,None) is fn and fn.__code__ is code for m,n,fn,code in _NATIVE))


def _rule():
    return marshal.dumps((L.RULE_VERSION,L.rule_configuration(),L.EPSILON,
                          L._single_center_one_sided_endpoint_policy_enabled(None)),2)


def _column(opts,i,end):
    if type(opts) is not list or len(opts)>256 or not native._plain(opts):
        raise ValueError
    for c in opts:
        if (type(c) is not dict or type(c.get('start_offset')) is not int
                or c['start_offset']!=i or type(c.get('end_offset')) is not int
                or not i<=c['end_offset']<end):
            raise ValueError
    blob=marshal.dumps(opts,2)
    if len(blob)>_COL:raise ValueError
    return blob


def _matches(frame,domain):
    if not frame or frame[0]!=get_ident() or frame[1] is not domain:
        return False
    try:
        return (frame[2]==_rule() and len(domain)==len(frame[3])
                and native._plain(domain)
                and all(marshal.dumps(v,2)==b for v,b in zip(domain,frame[3])))
    except _GONE:
        return False


def capture(domain, rows, owner, ctx, left, right):
    """Capture the real pre-scan input and RAW graph, never returned answers."""
    try:
        cold,change,plan=tail_scope_memo_binding()
        n=len(domain)
        if (cold is not True or change or plan is not None or not _valid() or _PASS.get() is not None
                or type(owner) is not V.V70PrefixContext or type(domain) is not list
                or not 256<=n<=_MAX_N or not V.native_raw_slice_readers(owner)
                or owner.policy!='legacy_compatible' or owner.protect_origin_prefix is not True
                or owner.allow_single_center_one_sided!=L._single_center_one_sided_endpoint_policy_enabled(None)
                or not native._intact(ctx) or len(owner.domain)!=n or type(owner.raw_candidates) is not dict
                or type(rows) is not list or not native._plain(rows) or right-left!=n
                or not all(r.get('is_sure') is False for r in rows[right:])
                or len(ctx.rows)!=len(rows) or marshal.dumps(rows,2)!=marshal.dumps(ctx.rows,2)):
            return None
        # An unconfirmed physical tail terminates the native event reader.
        # No tail row participates in an inherited column or enters a child.
        first=domain[0]['idx']
        if any(type(v) is not dict or v.get('is_sure') is not True
               or type(v['idx']) is not int or v['idx']!=first+i
               or owner.domain[i] is not v or rows[left+i] is not v
               or ctx.position_by_idx.get(v['idx'])!=left+i
               or ctx._next_unconfirmed_position[left+i]!=right
               for i,v in enumerate(domain)):
            return None
        src=tuple(marshal.dumps(r,2)for r in domain)
        cost=sum(map(len,src))+n*384+4096
        if cost>_CAP:return None
        columns={}
        for i,opts in owner.raw_candidates.items():
            if type(i) is not int or not 0<=i<n:return None
            if not i:continue  # The outer head may have been filtered.
            blob=_column(opts,i,n)
            cost+=len(blob)
            if cost>_CAP:return None
            columns[i]=blob
        return [get_ident(),domain,_rule(),src,columns,cost]
    except _GONE:
        return None


def _ready(frame, domain, owner):
    if (not frame or not _valid() or not _matches(frame,domain)
            or type(owner) is not V.V70PrefixContext or type(owner.raw_candidates) is not dict
            or len(domain)!=len(owner.domain)):
        return False
    try:
        g=owner.raw_candidates
        return (all(x is y for x,y in zip(owner.domain,domain))
                and len(g)-int(0 in g)==len(frame[4])
                and all(type(i) is int and (not i or frame[4][i]==_column(v,i,len(domain)))
                        for i,v in g.items()))
    except _GONE:
        return False


@contextmanager
def final_selection(frame,domain,owner):
    # No shared context is installed on the ordinary V70 or audit readers.
    if not frame:
        yield
        return
    token=None
    try:
        if _ready(frame,domain,owner):
            token=_PASS.set(frame)
        yield
    finally:
        frame.clear()
        if token is not None:_PASS.reset(token)


def contract(domain):
    frame=_PASS.get()
    return bool(frame and frame[0]==get_ident() and frame[1] is domain and _valid())


def project(domain,rows,source,ctx):
    frame=_PASS.get()
    if not frame or frame[0]!=get_ident() or not E.is_standalone_suffix(source):
        return None
    try:
        n=len(domain)
        shift=len(frame[3])-n
        if (not 0<shift or n<192 or not _valid() or _rule()!=frame[2] or not native._intact(ctx)
                or len(rows)!=n or len(ctx.rows)!=n or len(source)!=n or E.earlier_extreme_boundary_enabled()
                or not native._plain((source,rows,ctx.rows))
                or any(v is not rows[k] or ctx.position_by_idx.get(v['idx'])!=k or v.get('is_sure') is not True
                       or ctx._next_unconfirmed_position[k]!=n
                       or marshal.dumps(v,2)!=frame[3][shift+k] for k,v in enumerate(domain))
                or marshal.dumps(source,2)!=marshal.dumps(domain,2)
                or marshal.dumps(ctx.rows,2)!=marshal.dumps(domain,2)):
            return None
        # Each read detaches its own graph. A nested classifier may not mutate
        # its caller or the next independent check via a shared witness.
        return frame[4],shift,n
    except _GONE:
        return None


def read(binding):
    cols,shift,n=binding
    result={}
    for i in range(shift,shift+n):
        if i not in cols:continue
        entries=marshal.loads(cols[i])
        for c in entries:
            c['start_offset']-=shift
            c['end_offset']-=shift
        if entries:result[i-shift]=entries
    return result
