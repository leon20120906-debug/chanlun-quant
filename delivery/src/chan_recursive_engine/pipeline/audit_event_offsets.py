"""Rebase positions of an existing audit-only event replay in one pass.

Only the original independent memo stores the result. This bounded directory
links equivalent requests that differ only by an additive local offset.
It is neither an event filter nor a source of cuts. Every real input to
_selected_prefix_units must match, as must all the current alternatives.
"""
import marshal
from threading import get_ident

from . import confirmed_reverse_bsp_boundary as event
from . import audit_native_stage as stage
from . import v70_incremental_prefix as prefix
from . import l0_whole_priority as L
from .search_runtime import current_search_runtime

_LIMIT = 32 << 20
_ENTRY = 2 << 20
_ITEMS = 512
_RELATIVE = tuple((name,fn,code)for name,fn,code in event._NATIVE_PREFIX_REPLAY_FUNCTIONS)
_ROLES = tuple((a,n,getattr(a,n),getattr(a,n).__code__)for a,n in (
    (event,"run_in_isolated_search_scope"), (event,"confirmed_reverse_bsp_cuts"),
    (prefix.V70PrefixContext,"slice_qualification"),
    (prefix.V70PrefixContext,"build_frozen_completions_with_aux"),
))


def _permitted(frame, memo, key):
    if (frame is None or frame.owner is None or frame.thread != get_ident()
            or frame.memo is not memo or type(memo) is not dict
            or memo is not event._AUDIT_INDEPENDENT_BSP_MEMO.get()
            or frame.cache is not stage.boundary._AUDIT_ANCHOR_REPLAY_CACHE.get()
            or stage._REQUEST.get() is None or stage._REQUEST.get()[0] is not frame
            or key[2] != "L0" or key[3] is not True or type(key[5]) is not int
            or key[5] < 0 or current_search_runtime() is not None
            or event._PREFIX_ANCHOR.get() is not None
            or stage._plain is None or stage._plain is not stage._NATIVE
            or L.RULE_VERSION != stage._RULE or not L._v70_native_source_preparation_available()
            or not L._native_graph_pipeline_intact() or not L._reference_queries_intact()):
        return False
    owner,frozen=event._native_prefix_context(key[2],key[1])
    return (owner is frame.owner and frozen is True and prefix.v70_full_native_reuse_enabled()
            and prefix.native_raw_slice_readers(owner) and owner.known_bsp_cut_ranges is None
            and owner.protect_origin_prefix is True and owner.policy=="legacy_compatible"
            and all(getattr(event,name,None) is fn and fn.__code__ is code for name,fn,code in _RELATIVE)
            and all(getattr(mod,n,None) is fn and fn.__code__ is code
                    and (mod is not prefix.V70PrefixContext or n not in vars(owner))
                    for mod,n,fn,code in _ROLES))


def _encode(owner, rows, positions, key):
    n = len(rows)
    if (type(rows) is not list or not 1 <= n <= 1024 or type(positions) is not dict
            or not stage._plain(rows) or not stage._plain(key)):
        return None
    start = key[5]
    span = owner.match_sub_domain(rows)
    if span is None or span[1]-span[0] != n:
        return None
    if any(type(r) is not dict or type(r.get("idx")) is not int or r.get("is_sure") is not True
           or positions.get(r["idx"]) != start+i or owner.pos_by_idx.get(r["idx"]) != span[0]+i
           for i,r in enumerate(rows)):
        return None
    relative = []
    for a,b,proof in key[7]:
        if type(a) is not int or type(b) is not int or not start<=a<b<=start+n:
            return None
        relative.append(marshal.dumps((a-start,b-start,proof),2))
    # The original raw row digest is retained. Exact input bytes additionally
    # cover nested fields and spelling of explicit/missing source markers.
    seal = marshal.dumps((key[:5],key[6],tuple(sorted(relative)),span,rows,
                          owner.domain[span[0]:span[1]]),2)
    return seal if len(seal) <= _ENTRY else None


def _translate(matches, old_first, new_first, width):
    if type(matches) is not tuple:
        return None
    shifted = []
    for item in matches:
        if type(item) is not tuple or len(item)!=2:
            return None
        a,b=item
        if type(a) is not int or type(b) is not int or not old_first<=a<b<=old_first+width:
            return None
        shifted.append((a-old_first+new_first,b-old_first+new_first))
    return tuple(shifted)


def lookup(memo,key,rows,positions):
    frame=stage._FRAME.get()
    if frame is None or frame.owner is None:
        return None,None
    try:
        if not _permitted(frame,memo,key):
            return None,None
        seal=_encode(frame.owner,rows,positions,key)
        if seal is None:
            return None,None
        saved=frame.links.get(seal)
        if saved is not None:
            prior_key,original=saved
            previous=memo.get(prior_key)
            if previous is not None and previous is original:
                answer=_translate(previous,prior_key[5],key[5],len(rows))
                if answer is not None:
                    return answer,None
        return None,(frame,seal,key,len(rows))
    except stage._MISS:
        return None,None


def remember(ticket,matches):
    frame,seal,key,n=ticket
    if frame is not stage._FRAME.get() or frame.owner is None or frame.memo.get(key) is not matches:
        return
    try:
        if _translate(matches,key[5],key[5],n) is None:
            return
        # Charge immutable prior keys, result tuples and a generous control
        # allowance, including retained scalar/container overhead.
        size=len(seal)+2048+12*len(marshal.dumps((key,matches),2))
        if size > _LIMIT or frame.charged+size > _LIMIT or len(frame.links)>=_ITEMS:
            return
        frame.charged+=size
        frame.links[seal]=(key,matches)
    except stage._MISS:
        return
