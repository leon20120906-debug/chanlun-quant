"""Private candidate enumeration for the fixed-head independent replay only.

The outer context supplies storage lifetime, never candidates or conclusions.
A raw checkpoint must independently match all its BSP reads, the latest
confirmation bound and the DD/GG proof before enumerating the remaining ends.
Every call performs the reverse gate, qualification, completion and path solve.
"""
import marshal
from .l1_window_dependencies import RoleBank, active_l1_role_bank
from .l1_raw_suffix import use_raw_prefix_checkpoints
from .v70_incremental_prefix import V70PrefixContext, v70_frozen_completions_enabled
from .confirmed_reverse_bsp_boundary import prefix_replay_one_sided_endpoint_setting

MAX_ROWS = 192
MAX_SOURCE = 1024 * 1024
MAX_EXTENSIONS = 16


def independent_raw_prefix(domain, rows, context, by_idx, proof, policy, owner):
    from . import l0_whole_priority as L
    if type(owner) is not V70PrefixContext:
        return None
    prior = getattr(owner, "_private_standalone_raw", None)
    owner._private_standalone_raw = None
    if (not 24 <= len(domain) <= MAX_ROWS or len(domain) != len(rows)
            or len(by_idx) != len(rows) or len(context.rows) != len(rows)
            or len(proof.source_signature) != len(rows)
            or not all(type(r) is dict and r.get("is_sure") is True for r in domain)
            or not v70_frozen_completions_enabled() or policy != "legacy_compatible"
            or active_l1_role_bank() is not None or context._window_role_proofs is not None
            or not L._native_graph_pipeline_intact() or not L._native_event_replay(context)
            or any(getattr(L,k) is not fn or fn.__code__ is not code
                   for k,(fn,code) in L._V70_NATIVE_GRAPH_IDENTITIES.items())):
        return None
    try:
        rule = (L.RULE_VERSION, tuple(L.rule_configuration().items()), L.selected_l0_ruleset(),
                policy, prefix_replay_one_sided_endpoint_setting(), context.protect_origin_prefix)
        snapshot = marshal.dumps(domain, 2)
        identity = marshal.dumps((rule, proof.source_signature), 2)
        if (len(snapshot) + len(identity) > MAX_SOURCE
                or snapshot != marshal.dumps(rows, 2) or snapshot != marshal.dumps(context.rows, 2)
                or any(by_idx.get(r['idx']) is not r for r in domain)):
            return None
        append = (prior is not None and prior[2] < MAX_EXTENSIONS
                  and prior[0] == marshal.dumps(domain[:-1], 2)
                  and prior[1] == marshal.dumps((rule,proof.source_signature[:-1]), 2))
    except (OverflowError, ValueError, TypeError, RecursionError):
        return None
    bank = prior[3] if append else RoleBank(24)
    # Use an independent observer. No generator results, frozen decisions,
    # cache hits from another scope, or previously selected cuts enter it.
    private = L.L0ThirdBspContext(
        rows, protect_origin_prefix=context.protect_origin_prefix,
        _track_role_bsp_reads=False,
    )
    index = bank.index_source(private.rows, private._next_unconfirmed_position)
    if index is None:
        return None
    # Private per-owner, exact-source append lane only. Other L0 and L1
    # graph builders keep their existing checkpoint policies.
    bank._standalone_append = True
    private._standalone_raw_bank = bank
    from .standalone_open_events import AppendReads
    private._bsp_reads = AppendReads(index, private, bank.counts)
    own_proof = L._new_v28_endpoint_proof_cache(
        rows, third_bsp_context=private, segment_by_idx=by_idx,
    )
    with use_raw_prefix_checkpoints():
        result = L.build_candidates(
            domain, endpoint_policy=policy, third_bsp_context=private,
            apply_third_bsp_gate=True, _apply_reverse_origin_gate=False,
            _segment_by_idx=by_idx, _v28_proof_cache=own_proof,
        )
    # A right-suffix seed cannot certify a new right edge. Retain only the
    # bounded prefix book. One independent start per replay and no more than
    # one base with 16 exact appends; the context is dropped with its scan.
    bank.raw_suffix_seeds.clear()
    if bank.raw_prefix_seeds and len(bank.raw_prefix_seeds) == 1:
        owner._private_standalone_raw = (snapshot, identity, prior[2]+1 if append else 0, bank)
    return result
