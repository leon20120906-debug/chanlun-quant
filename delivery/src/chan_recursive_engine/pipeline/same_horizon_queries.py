"""V70 interior queries shared in one exact visible-prefix callback.

Each consumer builds its own two candidate graphs. Every row of the physical
suffix and both complete candidate graphs must match in field, type and order
(normalizing only local offsets). Both ends of each head and the initial
reverse choices are recomputed. No completed edge, path, final certificate,
or auditor verdict enters this store. V40, V48, V50, predecessor closure,
V66/V67 finalization, admission, selection and audit still run locally.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import marshal

from . import l0_whole_priority as L
from . import l0_rule_policy as policy
from . import v70_local_evidence as evidence
from . import formal_center_crossing_completion as crossing
from . import v66_completeness as nine
from . import source_segment_contract as contract
from .l1_window_dependencies import active_l1_role_bank
from .completion_frontiers import CompletionFrontiers
from .internal_rebound_boundary import InternalReboundBoundaryGuard as Guard
from . import internal_rebound_boundary as rebound
from .search_runtime import current_search_runtime

try:
    from ._candidate_binding import plain as _plain
except (ImportError, OSError):
    _plain = None

_FRAME = ContextVar("v70_same_horizon_queries", default=None)
_MAX_BYTES = 96 * 1024 * 1024
_MAX_ITEMS = 32768
_MAX_VALUE = 1024 * 1024
_NATIVE = _plain
_RULE = L.RULE_VERSION
_ID = tuple(
    (obj, name, getattr(obj, name), getattr(obj, name).__code__)
    for obj, names in (
        (Guard, ("__init__", "observation", "_rebuild", "_main_continuation_roles",
                 "_reverse_own_center_count", "_open_role_suffix_is_legal", "_confirmed_suffix",
                 "_suffix_endpoint_extreme")),
        (CompletionFrontiers, ("available", "reference_possibilities", "_adjacent_reverse_possible")),
        (L, ("_v27_reverse_structure_confirmation_witness", "_v32_rooted_immediate_confirmation_witness",
             "_v32_three_seg_qualification_witness", "_v34_legal_reverse_origin_break_confirmation_witness",
             "_v28_cached_endpoint_geometry_range", "_v28_new_endpoint_geometry_range_index",
             "_new_v28_endpoint_proof_cache", "select_completion_witness", "_v43_reverse_third_bsp_confirmation_witness",
             "_v45_same_direction_third_bsp_return_completion_witness",
             "_v45_confirmed_return_tail_hard_gates_pass", "_compute_v45_confirmed_return_tail_hard_gates",
             "_candidate_terminal_is_directional_p1_p2_extreme",
             "completion_confirmation_upper_bound", "recompute_v27_reverse_origin_witness",
             "stable_terminal_unabsorbable_ddgg_witness", "_forming_tail_third_bsp_facts")),
        (policy, ("completion_confirmation_upper_bound", "completion_available_frontier")),
        (L.L0ThirdBspContext, ("__init__", "_center_scope", "_first_event",
             "_first_return_after_event", "_prefix_role_bsp_issues", "_event_payload",
             "select_role_interpretation", "events_for_role_payload", "return_events_for_role_payload",
             "same_direction_return_completion_events")),
        (contract, ("checked_source_rows",)),
        (crossing, ("formal_center_crossing_completion_witness",
                    "formal_center_member_overlap_bridge_completion_witness",
                    "_bounded_role_context_source", "_compute_bounded_roles", "_selected_bounded_roles")),
        (nine, ("formal_center_nine_member_upgrade_completion_witness",)),
        (evidence, ("open_evidence",)),
        (evidence.LocalEvidence, ("__init__", "reference", "extreme")),
    ) for name in names
)


def _intact(ctx):
    return (type(ctx) is L.L0ThirdBspContext
            and ctx.protect_origin_prefix is True and ctx._bsp_reads is None
            and ctx._window_role_proofs is None and ctx._historical_role_bank is None
            and _plain is not None and _plain is _NATIVE and L.RULE_VERSION == _RULE
            and L.selected_l0_ruleset() == "ver9"
            and L.selected_endpoint_policy() == "legacy_compatible"
            and L._native_graph_pipeline_intact() and L._native_event_replay(ctx)
            and L._native_frontier_methods(ctx) and L._v70_native_source_preparation_available()
            and rebound.InternalReboundBoundaryGuard is Guard
            and L._reference_queries_intact() and current_search_runtime() is None
            and active_l1_role_bank() is None
            and all(getattr(obj, name, None) is fn and fn.__code__ is code
                    and (obj is not L.L0ThirdBspContext or name not in ctx.__dict__)
                    for obj, name, fn, code in _ID))


@contextmanager
def exact_call(owner):
    # This holder has exactly the lifetime of a single top-level replay.
    # A copied context cannot consume the table after this callback exits.
    scope = [owner, None]
    token = _FRAME.set(scope)
    try:
        yield
    finally:
        if scope[1] is not None:
            scope[1].clear()
        scope.clear()
        _FRAME.reset(token)


def _canonical(options, i, base, n):
    if type(options) not in (list, tuple) or len(options) > 256:
        raise ValueError
    ends = set()
    rows = []
    for c in options:
        if type(c) is not dict:
            raise ValueError
        a, b = c["start_offset"], c["end_offset"]
        if (type(a) is not int or type(b) is not int or a != i or not a <= b < n or b in ends
                or type(c["start_seg_idx"]) is not int or c["start_seg_idx"] != base + a
                or type(c["end_seg_idx"]) is not int or c["end_seg_idx"] != base + b
                or type(c["segment_count"]) is not int or c["segment_count"] != b-a+1
                or type(c["segment_indices"]) is not list or len(c["segment_indices"]) != b-a+1
                or any(type(k) is not int or k != base + a + j for j, k in enumerate(c["segment_indices"]))
                or type(c["direction"]) is not str or c["direction"] not in ("up", "down")
                or type(c.get("qualified_by_strict_successor")) not in (bool, type(None))):
            raise ValueError
        ends.add(b)
        rows.append(dict(c, start_offset=base+a, end_offset=base+b))
    return rows if type(options) is list else tuple(rows)


def _bound(rows, strict, qualified):
    n = len(rows)
    for graph in (strict, qualified):
        if (len(graph) > n or not _plain(graph)
                or any(type(i) is not int or not 0 <= i < n for i in graph)
                or sum(map(len, graph.values())) > _MAX_ITEMS):
            return False
    return True


def _column(strict, qualified, base, i, n):
    # Absent, empty tuple, empty list, order and nested types remain distinct.
    return marshal.dumps(tuple(
        _canonical(graph[i], i, base, n) if i in graph else None
        for graph in (strict, qualified)
    ), 2)


class _Table:
    def __init__(self, first, source, rule):
        self.first, self.source, self.rule = first, source, rule
        self.records = {}
        self.columns = []
        self.rows = None
        self.active = False
        self.used = len(source) + len(rule) + 1024

    def clear(self):
        self.source = self.rule = self.rows = None
        self.active = False
        self.columns.clear()
        self.records.clear()

    def fits(self, data, cost):
        if len(data) > _MAX_VALUE or self.used + len(data) + cost > _MAX_BYTES:
            return False
        self.used += len(data) + cost
        return True

    def bind_candidates(self, rows, strict, qualified):
        if not _bound(rows, strict, qualified):
            return False
        n = len(rows)
        for i in range(n):
            key = _column(strict, qualified, self.first, i, n)
            if not self.fits(key, 96):
                return False
            self.columns.append(key)
        return True

    def matches(self, rows, strict, qualified, shift):
        n = len(rows)
        return (shift > 0 and n+shift == len(self.columns)
                and _bound(rows, strict, qualified)
                and all(_column(strict, qualified, self.first+shift, i, n) == self.columns[i+shift]
                        for i in range(n)))

    def open(self, shift, qualified, frontiers, reference):
        # A reversal anchored at the new left edge and all the possible
        # immediate reverse starts at that edge always get a fresh proof.
        fresh = {0}
        for c in qualified.get(0, ()):
            fresh.add(c["end_offset"] + 1)
        out = Bundle(self, writing=False)
        for i, candidates in qualified.items():
            if not candidates or i in fresh:
                continue
            # A missing/inconsistent dependency never admits a partial record.
            block = self.records.get(i + shift)
            if block is None:
                return None
            decoded = marshal.loads(block)
            if len(decoded) != len(candidates):
                return None
            for c, item in zip(candidates, decoded):
                end = c["end_offset"]
                last, possible, refs, facts = item
                if end + shift != last:
                    return None
                # A shifted left boundary can change a viability mask on
                # the first few rows. Rebuild all channels of that edge.
                # With successor completion disabled these pre-terminal
                # queries read raw graph choices, never another edge's proof.
                if possible != frontiers.available(c, end) or refs != reference[end]:
                    continue
                out.read[i, end+1] = facts
        return out


class Bundle:
    def __init__(self, table, *, writing):
        self.table = table
        self.write = {} if writing else None
        self.read = None if writing else {}

    def seal(self, qualified, immediate, rooted, legacy, cross, members):
        # Store private typed alternatives, not mutable candidate objects.
        # Messages in this stage use source ids or candidate-relative positions.
        tab = self.table
        try:
            for i, candidates in qualified.items():
                if not candidates:
                    continue
                group = []
                for c in candidates:
                    end = c["end_offset"]
                    e = i, end+1
                    possible, refs, opts = self.write[e]
                    facts = (tuple((int(p), w) for p, w in opts), immediate.get(e),
                             rooted.get(e), legacy.get(e), cross[e][1] if e in cross else None,
                             members.get(e))
                    group.append((end, possible, refs, facts))
                if not _plain(group):
                    return
                block = marshal.dumps(group, 4)
                if not tab.fits(block, 384):
                    return
                tab.records[i] = block
            tab.active = True
        except (KeyError, IndexError, TypeError, ValueError, OverflowError, RecursionError):
            return
        finally:
            self.write.clear()
            if not tab.active:
                tab.clear()


def bind(domain, context, by_idx, local, strict, qualified, proof, frontiers, reference):
    scope = _FRAME.get()
    if not scope or type(local) is not evidence.LocalEvidence:
        return None
    from .earlier_extreme_boundary import inside_standalone_replay, _AUDIT_ANCHOR_REPLAY_CACHE
    from .v70_incremental_prefix import (V70PrefixContext, active_v70_prefix_context,
                                        v70_full_native_reuse_enabled, v70_frozen_completions_enabled)
    from .confirmed_reverse_bsp_boundary import prefix_replay_graph_cache
    if (type(scope[0]) is not V70PrefixContext or local.owner is not scope[0]
            or scope[0] is not active_v70_prefix_context() or v70_frozen_completions_enabled()
            or _AUDIT_ANCHOR_REPLAY_CACHE.get() is not None or prefix_replay_graph_cache() is not None
            or type(qualified) is not dict or type(strict) is not dict or not _intact(context)
            or type(frontiers) is not CompletionFrontiers or frontiers.rows is not domain
            or scope[0].protect_origin_prefix is not True or scope[0].policy != "legacy_compatible"
            or type(proof) is not L._V28EndpointProofCache or proof.third_bsp_context is not context
            or proof.segment_by_idx is not by_idx
            or type(local.source) is not bytes or local.rule != _RULE
            or local.rows is not domain or type(domain) is not list
            or not 192 <= len(domain) <= 12288 or len(local.source) > evidence.MAX_SOURCE_BYTES
            or type(context.rows) is not list or type(by_idx) is not dict
            or len(context.position_by_idx) != len(context.rows)):
        return None
    fixed = inside_standalone_replay()
    if local.standalone is not fixed or v70_full_native_reuse_enabled() != fixed:
        return None
    first = domain[0]["idx"]
    start = context.position_by_idx.get(first)
    if (type(start) is not int or start < 0 or start + len(domain) != len(context.rows)
            or any(row["idx"] != first+j or by_idx.get(first+j) is not row
                   or context.position_by_idx.get(first+j) != start+j for j,row in enumerate(domain))):
        return None
    try:
        if (len(proof.source_signature) != len(context.rows)
                or proof.source_signature != L._new_v28_endpoint_proof_cache(
                    context.rows, third_bsp_context=context, segment_by_idx=by_idx,
                ).source_signature):
            return None
        physical = context.rows[start:]
        if not _plain(physical) or marshal.dumps(physical,2) != local.source:
            return None
        rule = marshal.dumps((L.RULE_VERSION, L.rule_configuration(), L.EPSILON,
                              rebound._ENDPOINT_EPSILON, tuple(sorted(rebound.STRUCTURAL_CHANNELS)),
                              scope[0].allow_single_center_one_sided),2)
        table = scope[1]
        if not fixed:
            if table is not None:
                return None
            table = _Table(first, local.source, rule)
            if not table.bind_candidates(domain, strict, qualified):
                return None
            scope[1] = table
            return Bundle(table, writing=True)
        else:
            if table is None or not table.active or table.rule != rule or first <= table.first:
                return None
            # Byte equality includes every row field, type, order, nested
            # evidence and the exact right boundary. No digest-only match.
            if first - table.first + len(domain) != len(table.columns):
                return None
            if table.rows is None:
                encoded = tuple(marshal.dumps(r,2) for r in marshal.loads(table.source))
                cost = sum(len(r) + 96 for r in encoded)
                if table.used + cost > _MAX_BYTES:
                    return None
                table.rows = encoded
                table.used += cost
            shift = first - table.first
            if shift + len(domain) != len(table.rows) or any(
                    marshal.dumps(r,2) != table.rows[shift+j] for j,r in enumerate(domain)):
                return None
            if not table.matches(domain, strict, qualified, shift):
                return None
            return table.open(shift, qualified, frontiers, reference)
    except (KeyError, IndexError, TypeError, ValueError, OverflowError, RecursionError, EOFError):
        return None
