"""Single-pass unauthoritative selection inputs owned by the independent audit.

A successful native L0 audit prepares the baseline and the inputs of a later
V70 selection together. Only the independent auditor's original causal slice
may use those inputs. Every standalone and every competing cut is tried by
the ordinary selector. No formal classification or audit verdict is cached.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import get_ident
from copy import deepcopy
import marshal
from . import l0_whole_priority as L
from . import earlier_extreme_boundary as boundary
from . import earlier_extreme_history as history
from . import v70_incremental_prefix as prefix
from . import confirmed_reverse_bsp_boundary as event
from .prepared_level_replay import active_prepared_level_replay, PreparedLevelReplay
from .v26_tail_scope import tail_scope_memo_binding
from .search_runtime import current_search_runtime
from .l1_window_dependencies import active_l1_role_bank
from . import seeded_candidate_rebuild as seeded
try:
    from ._candidate_binding import plain_audit_input as _plain
except (ImportError, OSError):
    _plain = None

_LIMIT = 64 << 20
_FRAME = ContextVar("independent_v70_two_consumers", default=None)
_REQUEST = ContextVar("independent_v70_causal_request", default=None)
_NATIVE = _plain
_RULE = L.RULE_VERSION
_CAPTURE = (PreparedLevelReplay.can_capture, PreparedLevelReplay.can_capture.__code__)
_MISS = (TypeError, ValueError, IndexError, KeyError, AttributeError,
         OverflowError, RecursionError, EOFError)
_METHODS = tuple(
    (mod, name, getattr(mod, name), getattr(mod, name).__code__)
    for mod, names in (
        (boundary, ("_candidate_map", "select_earlier_extreme_boundaries",
                    "_standalone_later_completion", "rebuild_verified_anchor_additions")),
        (event, ("confirmed_reverse_bsp_cuts", "completed_without_crossing", "protected_cuts_are_reachable")),
        (L, ("_inject_earlier_extreme_additions_copy_on_write", "_path_endpoint_penalty",
             "_v27_reverse_structure_confirmation_witness", "_v32_rooted_immediate_confirmation_witness",
             "select_completion_witness", "_new_v28_endpoint_proof_cache",
             "_v45_same_direction_third_bsp_return_completion_witness",
             "resolve_endpoint_rule_profile", "rule_configuration")),
        (prefix.V70PrefixContext, ("slice_qualification", "build_frozen_completions_with_aux")),
    ) for name in names
)


class _Frame:
    def __init__(self, owner, cache, memo):
        self.owner = owner
        self.cache = cache
        self.memo = memo
        self.thread = get_ident()
        self.prepared = active_prepared_level_replay()
        self.repeat_hint = False
        self.first_native = None
        self.links = {}
        self.charged = 0
        self.pending = self.validated = None

    def clear(self):
        self.pending = self.validated = None
        self.first_native = None
        self.links.clear()
        self.charged = 0
        self.owner = self.cache = self.memo = self.prepared = None


@contextmanager
def pass_scope(owner, cache, memo):
    frame = _Frame(owner, cache, memo)
    token = _FRAME.set(frame)
    try:
        yield frame
    finally:
        frame.clear()
        _FRAME.reset(token)


@contextmanager
def request(source, anchor=None):
    token = _REQUEST.set((_FRAME.get(), source, anchor))
    try:
        yield
    finally:
        _REQUEST.reset(token)


def _experimental_window():
    from .l0_whole_priority import active_l0_prepared_window
    return active_l0_prepared_window() is not None


def identity(source, rows, context, scope, *, reading):
    # This is reached AFTER normalization and scope resolution. No raw caller
    # flags, symbol, loose source range, or external cached pass is sufficient.
    req = _REQUEST.get()
    if (req is None or req[1] is not source or (req[2] is not None) != reading
            or _experimental_window()):
        return None
    try:
        frame = _FRAME.get()
        if (frame is None or frame is not req[0] or frame.owner is None
                or frame.thread != get_ident() or frame.cache is not boundary._AUDIT_ANCHOR_REPLAY_CACHE.get()
                or frame.memo is not event._AUDIT_INDEPENDENT_BSP_MEMO.get()):
            return None
        c = frame.owner
        if (type(rows) is not list or not 513 <= len(rows) <= 12288 or _plain is None
                or _plain is not _NATIVE or _RULE != L.RULE_VERSION
                or L.selected_endpoint_policy() != "legacy_compatible" or L.selected_l0_ruleset() != "ver9"
                or current_search_runtime() is not None or active_l1_role_bank() is not None
                or seeded._PASS.get() is not None or seeded._RESUME.get() is not None
                or event.prefix_replay_one_sided_endpoint_setting() is not None
                or event.prefix_replay_graph_cache() is not None or boundary.inside_standalone_replay()
                or boundary._LOCAL_RETIRED_PROPOSALS.get() or L._V70_REPLAY_SOURCE_BINDING.get() is not None
                or prefix.active_v70_prefix_context() is not c or not prefix.native_raw_slice_readers(c)
                or not prefix.v70_frozen_completions_enabled() or not prefix.v70_full_native_reuse_enabled()
                or c.policy != "legacy_compatible" or not c.protect_origin_prefix
                or c.head_prefix_rows or c.known_bsp_cut_ranges is not None
                or not L._visible_evidence._intact(context)
                or not all(getattr(mod,name,None) is fn and fn.__code__ is code
                           and (mod is not prefix.V70PrefixContext or name not in vars(c))
                           for mod,name,fn,code in _METHODS)):
            return None
        cold, rebase, plan = tail_scope_memo_binding()
        if cold is not True or rebase or plan is not None or scope is None or scope.get("status") != "new_level":
            return None
        if reading != history.history_replay_active() or reading != boundary.earlier_extreme_boundary_enabled():
            return None
        if reading and boundary.verified_earlier_extreme_anchors():
            return None
        span = c.match_sub_domain(rows)
        if (span is None or span[0] != 0 or span[1] != len(rows) or type(context.rows) is not list
                or any(type(r) is not dict or type(r.get("idx")) is not int or r.get("is_sure") is not True
                       or context.position_by_idx.get(r["idx"]) != i or c.pos_by_idx.get(r["idx"]) != i
                       for i,r in enumerate(rows))):
            return None
        # A single private audit builds the raw and frozen evidence once.
        # The copy below includes all source, provenance and confirmation
        # fields of this exact instant, even fields outside the V70 marker.
        value = (_RULE,L.rule_configuration(),L.EPSILON,c.policy,c.head_start_filtered,
                 c.allow_single_center_one_sided,c.protect_origin_prefix,scope,rows,
                 context.rows,c.domain[:len(rows)])
        if not _plain(value):
            return None
        image = marshal.dumps(value,2)
        if len(image) <= _LIMIT//2:
            return image
    except _MISS:
        pass
    return None


def project(edges, q0, completed, confirmations):
    """Project all possible selector reads, without testing or ranking cuts.

    On failure the selector advances one pair. A success replaces two
    neighbors and advances by two. Therefore no examined pair can contain
    a replacement. Include EVERY interior turn of EVERY original adjacent
    pair, even when an earlier filter would have rejected it. Build maps
    with the exact native last-candidate-wins behavior.
    """
    eligible = boundary._candidate_map(q0)
    done = boundary._candidate_map(completed)
    chosen = {}
    choices = {}
    evidence = {}
    for left, right in zip(edges,edges[1:]):
        start, old, walk = left
        other, end, next_walk = right
        if not walk or not next_walk or old != other:
            continue
        for turn in range(start+1, end):
            if turn == old:
                continue
            first, later = (start,turn), (turn,end)
            if first not in eligible or later not in eligible:
                continue
            chosen[first] = eligible[first]
            chosen[later] = eligible[later]
            if later in done:
                choices[later] = done[later]
            if later in confirmations:
                evidence[later] = confirmations[later]
    def columns(items):
        out = {}
        for edge, candidate in items.items():
            out.setdefault(edge[0],[]).append(candidate)
        return out
    return columns(chosen), columns(choices), evidence


def capture(key, path, prior, protected, mandatory, q0, completed, confirmations):
    """Only immutable intermediate data, no solver closures or later rows."""
    if key is None:
        return
    frame = _FRAME.get()
    frame.pending = None
    # Two certificates may share an instant. The first replay expects
    # exactly this prior set, while the second also depends on the first
    # newly confirmed pair. Keep the earlier packet, never apply it after
    # a change to the preceding bindings.
    if frame.validated is not None and frame.validated[0] == key:
        return
    frame.validated = None
    frame.first_native = None
    try:
        facts = project(path.edges,q0,completed,confirmations)
        payload = (path.edges,protected,mandatory,facts)
        if not _plain(prior) or not _plain(payload):
            return
        lock = marshal.dumps(tuple(prior),2)
        record = marshal.dumps(payload,4)
        if len(key)+len(lock)+len(record)+1024 <= _LIMIT:
            frame.pending = (key,lock,record)
    except _MISS:
        return


def same_instant(units):
    # Retention hint only. No decision input comes from either claim.
    # The real join below requires the entire normalized and raw source.
    if type(units) is not list or len(units) < 2:
        return False
    frontiers = []
    for unit in units[:2]:
        if type(unit) is not dict or not all(type(k) is str for k in unit):
            return False
        claim = unit.get("completion_confirmation_witness")
        if type(claim) is not dict or not all(type(k) is str for k in claim):
            return False
        asof = claim.get("boundary_decision_asof_seg_idx")
        if type(asof) is not int:
            return False
        frontiers.append(asof)
    return frontiers[0] == frontiers[1]


def _first_only():
    # Only a private audit with NO prior bindings has no additional
    # predecessor verification to perform. An outstanding prepared level,
    # frontier sink or frozen/connected predecessor always takes the old path.
    frame = _FRAME.get()
    prepared = active_prepared_level_replay()
    return (frame is not None and frame.repeat_hint and prepared is frame.prepared
            and not boundary.verified_earlier_extreme_anchors()
            and not L.completion_frontier_capture_active("L0")
            and (prepared is None or (
                type(prepared) is PreparedLevelReplay and not prepared._busy
                and "can_capture" not in vars(prepared)
                and PreparedLevelReplay.can_capture is _CAPTURE[0]
                and PreparedLevelReplay.can_capture.__code__ is _CAPTURE[1]
                and not prepared.can_capture("L0")
            )))


def remember_first(source, native):
    frame = _FRAME.get()
    if (frame is None or frame.owner is None or frame.pending is None
            or frame.validated is not None or frame.first_native is not None
            or not _first_only()):
        return
    try:
        if frame.pending[1] != marshal.dumps((),2) or not _plain(source) or not _plain(native):
            return
        raw = marshal.dumps(source,2)
        output = marshal.dumps(native,4)
        if sum(map(len,frame.pending))+len(raw)+len(output)+4096 <= _LIMIT:
            frame.first_native = raw, output
    except _MISS:
        return


def repeated_first(key, source):
    frame = _FRAME.get()
    if (frame is None or key is None or frame.owner is None
            or frame.first_native is None or frame.validated is None
            or key != frame.validated[0] or not _first_only()):
        return None
    try:
        raw, output = frame.first_native
        if _plain(source) and raw == marshal.dumps(source,2):
            return marshal.loads(output)
    except _MISS:
        pass
    return None


def approve(frame, binding, result):
    # The independently rebuilt witness, not the declared witness or an
    # existing saved audit, is the only bridge to a private read.
    packet,frame.pending = frame.pending,None
    if (packet is None or frame is not _FRAME.get() or result.get("passed") is not True
            or result.get("completion_evidence_matches") is not True
            or result.get("completion_confirming_seg_idx_matches") is not True
            or result.get("recomputed_witness") != result.get("declared_witness")):
        return
    try:
        normalized = (binding["anchor"],result["recomputed_witness"])
        if not _plain(normalized):
            return
        approval = marshal.dumps(normalized,2)
        if sum(map(len,packet))+len(approval)+1024 <= _LIMIT:
            frame.validated = packet+(approval,)
            if (frame.first_native is not None and
                    sum(map(len,frame.validated))+sum(map(len,frame.first_native))+4096 > _LIMIT):
                frame.first_native = None
    except _MISS:
        return


def load(key):
    frame = _FRAME.get()
    if key is None or frame is None or frame.validated is None:
        return None
    stored, lock, record, approval = frame.validated
    if stored != key:
        return None
    try:
        prior = history.prior_prefix_additions()
        if not _plain(prior) or marshal.dumps(tuple(prior),2) != lock:
            return None
        anchor, witness = marshal.loads(approval)
        request_anchor = _REQUEST.get()[2]
        if not _plain(request_anchor) or marshal.dumps(request_anchor,2) != marshal.dumps(anchor,2):
            return None
        return marshal.loads(record), witness
    except _MISS:
        return None


def resume(key, rows, domain):
    """Run the unmodified formal selection on the auditor's own material."""
    saved = load(key)
    if saved is None:
        return None
    (edges, protected, mandatory, facts), target = saved
    eligible, completed, evidence = facts
    prior = history.prior_prefix_additions()
    selected = boundary.select_earlier_extreme_boundaries(
        physical_rows=rows, domain=domain, selected_edges=edges,
        qualified_candidates=eligible, completed_candidates=completed,
        completion_confirmations=evidence, protected_ranges=protected,
        protected_edges=mandatory + tuple(tuple(item[name]) for item in prior
                                         for name in ("left_edge","right_edge")),
    )
    added = selected["additions"]
    # All proposals and ordered predecessor edges are reconstructed here.
    # Any ambiguity or disagreement routes through the original solver.
    if sum(a.get("witness") == target for a in added) != 1:
        return None
    if tuple(selected["edges"]) != tuple(edges):
        L._inject_earlier_extreme_additions_copy_on_write(eligible,completed,evidence,added)
    return dict(schema="v70_earlier_extreme_selection_only_v1",
                selected_additions=deepcopy(added),
                all_additions=[deepcopy(x) for x in (*prior,*added)],
                selected_edges=[[int(a),int(b),bool(t)] for a,b,t in selected["edges"]],
                blocked_counts=dict(selected["blocked_counts"]),
                domain_indices=[int(r["idx"]) for r in domain])
