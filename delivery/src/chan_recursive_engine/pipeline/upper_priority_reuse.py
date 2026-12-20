"""Auditor-owned L1 path facts for separate questions about the same physical level.

Only the source solver is shared. The current request must independently bind
its path, requested walk and predecessor before the probe. Each unit's own
claims, BSP protections, confirmation, endpoint and roles are checked afterwards.
No path result, witness or verdict is taken from the generator.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import get_ident
import marshal

_SLOT = ContextVar('auditor_l1_path_fact_sink', default=None)
_MAX_KEY = 8 * 1024 * 1024
_MAX_PROOF = 256 * 1024
_ERRORS = (AttributeError, TypeError, ValueError, OverflowError, RecursionError, KeyError, IndexError, EOFError)
_DUMPS = marshal.dumps
_LOADS = marshal.loads


@contextmanager
def checking():
    pending = []
    token = _SLOT.set(pending)
    try:
        yield pending
    finally:
        _SLOT.reset(token)


def _eligible(cache, payload, ctx, rows):
    from . import l0_whole_priority as L, final_walk_audit as A
    from .staged_finalization import active_staged_phase
    from .v26_tail_scope import tail_scope_memo_binding
    from .l1_window_dependencies import active_l1_role_bank, active_l1_edit_roots
    from .v70_incremental_prefix import active_v70_prefix_context
    from .search_runtime import current_search_runtime

    phase = active_staged_phase()
    cold, changed, plan = tail_scope_memo_binding()
    return (
        type(cache) is dict and cache is A._AUDIT_REPLAY_CACHE.get()
        and cache.get("share_level_preparation") is True
        and not cache.get("verified_full_rebaseline")
        and cold is True and not changed and plan is None
        and phase is not None and phase["mode"] == "evidence" and phase["level"] == "L0"
        and active_l1_role_bank() is not None and not active_l1_edit_roots()
        and current_search_runtime() is None and active_v70_prefix_context() is None
        and type(ctx) is A.L0ThirdBspContext and ctx.protect_origin_prefix is True
        and ctx._bsp_reads is not None and ctx._bsp_reads.collector is None
        and ctx._window_role_proofs is not None and ctx._historical_role_bank is None
        and ctx._window_role_proofs.bank is active_l1_role_bank()
        and ctx._window_role_proofs.source is ctx._bsp_reads
        and type(rows) is list and 3 <= len(rows) <= 4096
        and type(payload) is dict and payload.get("base_level") == "L1"
        and payload.get("rule_version") == L.RULE_VERSION
        and L.selected_l0_ruleset() == "ver9" and L.selected_endpoint_policy() == "legacy_compatible"
        and L._native_graph_pipeline_intact() and L._v70_native_source_preparation_available()
        and A._native_plain_audit_input is not None
        and A._native_plain_audit_input is A._AUDIT_INPUT_PROOF
        and marshal.dumps is _DUMPS and marshal.loads is _LOADS
        and all(getattr(A, name, None) is f and f.__code__ is code for name, f, code in A._UPPER_AUDIT_NATIVE)
    )


def lookup(cache, payload, ctx, rows, path, first, policy):
    """Use exact ordered typed bytes, including every physical and provenance field."""
    if _SLOT.get() is None:
        return None, None
    from . import l0_whole_priority as L, final_walk_audit as A
    try:
        if not _eligible(cache, payload, ctx, rows):
            return None, None
        # Only unit-specific inputs are outside the source proof. Their entire
        # validation runs even on a hit. Path and actual policy checks are bound.
        common = {k: v for k, v in payload.items()
                  if k not in ("final_units", "third_bsp_boundary_protections", "targeted_audit_context")}
        dep = (cache["binding"], common, path, first, policy,
               L.RULE_VERSION, L.rule_configuration(), L.EPSILON)
        if (not A._native_plain_audit_input(dep) or not A._native_plain_audit_input(payload)
                or not all(row.get("is_sure") is True for row in rows)
                or _DUMPS(rows, 2) != _DUMPS(common["segments"], 2)
                or _DUMPS(ctx.rows, 2) != _DUMPS(rows, 2)):
            return None, None
        key = _DUMPS(dep, 2)
        if len(key) > _MAX_KEY:
            return None, None
        work = cache.setdefault("upper_priority_work", {"hits": 0, "misses": 0, "stored": 0, "bytes": 0})
        prior = cache.get("upper_priority_proof")
        if prior is not None and prior[0] == get_ident() and prior[1] == key:
            proof = _LOADS(prior[2])
            work["hits"] += 1
            return None, proof
        work["misses"] += 1
        return key, None
    except _ERRORS:
        return None, None


def remember(cache, key, cuts, kind, signature, hold):
    pending = _SLOT.get()
    if key is None or pending is None or pending:
        return
    try:
        encoded = _DUMPS((tuple(tuple(edge) for edge in cuts), kind, signature, hold), 2)
        if len(encoded) <= _MAX_PROOF:
            pending.append((cache, get_ident(), key, encoded))
    except _ERRORS:
        return


def approve(pending):
    # Publish only after the independent targeted audit has passed. One entry
    # per scoped auditor. A different thread or a changed key cannot read it.
    if not pending:
        return
    from .final_walk_audit import _AUDIT_REPLAY_CACHE
    cache, owner, key, encoded = pending[0]
    if cache is _AUDIT_REPLAY_CACHE.get() and owner == get_ident():
        cache["upper_priority_proof"] = (owner, key, encoded)
        work = cache["upper_priority_work"]
        work["stored"] += 1
        work["bytes"] = len(key) + len(encoded)
