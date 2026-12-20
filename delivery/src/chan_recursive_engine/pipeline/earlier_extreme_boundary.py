"""Prefer a true earlier extreme when the later walk is independently complete.

This module only selects already-qualified source chunks.  The caller keeps the
native solver and materializer responsible for producing the final walk units.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from copy import deepcopy
from hashlib import sha256
import marshal
from typing import Any, Iterator, Mapping, Sequence

from .internal_rebound_boundary import InternalReboundBoundaryGuard
from .fixed_core_member_continuity import bridge_source_fields_were_explicit


COMPLETION_CHANNEL = "earlier_extreme_completed_pair"
CERTIFICATE_SCHEMA = "v70_earlier_extreme_completion_v1"
VERIFIED_ANCHOR_SCHEMA = "v70_verified_earlier_extreme_anchor_v1"
EPSILON = 1e-10

_DISABLED: ContextVar[bool] = ContextVar(
    "v70_earlier_extreme_boundary_disabled", default=False
)
_VERIFIED_ANCHORS: ContextVar[tuple[dict[str, Any], ...]] = ContextVar(
    "v70_verified_earlier_extreme_anchors", default=()
)
_AUDIT_ANCHOR_REPLAY_CACHE: ContextVar[
    dict[Any, tuple[dict[str, Any], tuple[int, ...]]] | None
] = ContextVar("v70_audit_anchor_replay_cache", default=None)
_STANDALONE_INITIAL_GATE_SOURCE: ContextVar[tuple[Any, bytes] | None] = ContextVar(
    "v70_standalone_initial_gate_source", default=None,
)
_STANDALONE_SUFFIX: ContextVar[Any] = ContextVar("v70_standalone_suffix", default=None)


def inside_standalone_replay() -> bool:
    """Select a storage slot only. This flag proves no input or result."""
    return _STANDALONE_SUFFIX.get() is not None


def is_standalone_suffix(source: Any) -> bool:
    """Only the direct, private fixed-start check consumes just the selected walks."""
    return source is not None and _STANDALONE_SUFFIX.get() is source


@contextmanager
def use_audit_anchor_replay_cache(
    existing: dict[Any, tuple[dict[str, Any], tuple[int, ...]]] | None = None,
) -> Iterator[
    dict[Any, tuple[dict[str, Any], tuple[int, ...]]]
]:
    """Memoize identical anchor decision-prefix replays within one audit scope."""
    cache: dict[Any, tuple[dict[str, Any], tuple[int, ...]]] = (
        {} if existing is None else existing
    )
    token = _AUDIT_ANCHOR_REPLAY_CACHE.set(cache)
    try:
        yield cache
    finally:
        _AUDIT_ANCHOR_REPLAY_CACHE.reset(token)


@contextmanager
def disable_earlier_extreme_boundary() -> Iterator[None]:
    """Rebuild a native V69 prefix without recursively applying V70."""
    token = _DISABLED.set(True)
    try:
        yield
    finally:
        _DISABLED.reset(token)


def earlier_extreme_boundary_enabled() -> bool:
    return not _DISABLED.get()


def verified_anchor_source_digest(
    rows: Sequence[Mapping[str, Any]], through_idx: int,
) -> str:
    """Bind a verified anchor to the exact causal source prefix."""
    fields = (
        "idx", "t1", "t2", "p1", "p2", "low", "high",
        "direction", "is_sure",
    )
    payload = [
        tuple(row.get(field) for field in fields)
        + (bridge_source_fields_were_explicit(row),)
        for row in rows
        if int(row["idx"]) <= int(through_idx)
    ]
    return "sha256:" + sha256(marshal.dumps(payload, 2)).hexdigest()


@contextmanager
def use_verified_earlier_extreme_anchors(
    anchors: Sequence[Mapping[str, Any]],
) -> Iterator[tuple[dict[str, Any], ...]]:
    """Carry only source-rebuilt prior V70 anchors into one classifier call."""
    normalized: list[dict[str, Any]] = []
    required = {
        "schema", "earlier_range", "displaced_native_range", "later_range",
        "native_pair_range", "old_turn", "new_turn", "direction",
        "boundary_decision_asof_seg_idx", "source_frontier", "source_digest",
    }
    for position, raw in enumerate(anchors):
        anchor = dict(raw)
        if set(anchor) != required:
            raise ValueError(
                f"verified earlier-extreme anchor {position} has invalid fields"
            )
        if anchor["schema"] != VERIFIED_ANCHOR_SCHEMA:
            raise ValueError(
                f"verified earlier-extreme anchor {position} has invalid schema"
            )
        for name in (
            "earlier_range", "displaced_native_range", "later_range",
            "native_pair_range",
        ):
            values = anchor[name]
            if not isinstance(values, (list, tuple)) or len(values) != 2:
                raise ValueError(
                    f"verified earlier-extreme anchor {position} {name} is invalid"
                )
            anchor[name] = [int(values[0]), int(values[1])]
        anchor["old_turn"] = int(anchor["old_turn"])
        anchor["new_turn"] = int(anchor["new_turn"])
        anchor["boundary_decision_asof_seg_idx"] = int(
            anchor["boundary_decision_asof_seg_idx"]
        )
        anchor["direction"] = str(anchor["direction"])
        anchor["source_frontier"] = dict(anchor["source_frontier"])
        anchor["source_digest"] = str(anchor["source_digest"])
        normalized.append(anchor)
    token = _VERIFIED_ANCHORS.set(tuple(normalized))
    try:
        yield tuple(deepcopy(normalized))
    finally:
        _VERIFIED_ANCHORS.reset(token)


def verified_earlier_extreme_anchors() -> tuple[dict[str, Any], ...]:
    return tuple(deepcopy(_VERIFIED_ANCHORS.get()))


# Shadow research only: this scheduler removes local rebuilding of
# a proposal already rejected by exact replay. May alter local anchor selection.
_LOCAL_RETIRED_PROPOSALS: ContextVar[frozenset[tuple[int,int,int,int]]] = ContextVar(
    "v70_local_retired_proposals", default=frozenset(),
)


@contextmanager
def use_local_retired_proposals(keys):
    tok = _LOCAL_RETIRED_PROPOSALS.set(frozenset(keys))
    try:
        yield
    finally:
        _LOCAL_RETIRED_PROPOSALS.reset(tok)


def _candidate_map(
    graph: Mapping[int, Sequence[Mapping[str, Any]]],
) -> dict[tuple[int, int], Mapping[str, Any]]:
    return {
        (int(start), int(candidate["end_offset"]) + 1): candidate
        for start, options in graph.items()
        for candidate in options
    }


def _better(direction: str, candidate: float, incumbent: float) -> bool:
    return (
        candidate > incumbent + EPSILON
        if direction == "up"
        else candidate < incumbent - EPSILON
    )


def _rank(direction: str, price: float, global_turn: int) -> tuple[float, int]:
    return (price if direction == "up" else -price, -global_turn)


def _overlaps_protection(
    start_idx: int,
    end_idx: int,
    protected_ranges: Sequence[Sequence[int]],
) -> bool:
    return any(
        len(raw) == 2
        and start_idx <= int(raw[1])
        and int(raw[0]) <= end_idx
        for raw in protected_ranges
    )


def standalone_initial_reverse_gate_required(
    domain: Sequence[Mapping[str, Any]],
) -> bool:
    """Keep the ordinary initial reverse gate for this exact standalone input."""
    binding = _STANDALONE_INITIAL_GATE_SOURCE.get()
    if binding is None:
        return False
    from .v70_incremental_prefix import (
        active_v70_prefix_context,
        v70_frozen_completions_enabled,
        v70_full_native_reuse_enabled,
    )

    if (
        binding[0] is not active_v70_prefix_context()
        or v70_frozen_completions_enabled()
        or not v70_full_native_reuse_enabled()
    ):
        return False
    try:
        return marshal.dumps(list(domain), 2) == binding[1]
    except (TypeError, ValueError, OverflowError, RecursionError):
        return False


@contextmanager
def _use_standalone_prefix_source(ctx: Any, identity: bytes) -> Iterator[None]:
    from .v70_incremental_prefix import use_v70_prefix_context

    token = _STANDALONE_INITIAL_GATE_SOURCE.set((ctx, identity))
    try:
        with use_v70_prefix_context(
            ctx, use_frozen_completions=False, allow_full_native=True,
        ):
            yield
    finally:
        _STANDALONE_INITIAL_GATE_SOURCE.reset(token)


def _source_bound_standalone_prefix(
    suffix: Sequence[Mapping[str, Any]],
):
    """Reuse native source qualification without borrowing frozen completion.

    The standalone check still classifies its entire physical suffix, builds
    the exact completion graph and materializes the native selected walks.  A
    live exact-prefix scope already owns the same raw/Q0 source facts; these
    are safe to slice only after the full typed source and policy agree.
    """
    from . import l0_whole_priority as classifier
    from .l0_whole_priority import (
        _single_center_one_sided_endpoint_policy_enabled,
        selected_endpoint_policy,
        selected_l0_ruleset,
    )
    from .v70_incremental_prefix import (
        V70PrefixContext,
        active_v70_prefix_context,
        v70_frozen_completions_enabled,
        v70_full_native_reuse_enabled,
    )
    from .search_runtime import current_search_runtime

    ctx = active_v70_prefix_context()
    if (
        type(ctx) is not V70PrefixContext
        or current_search_runtime() is not None
        or v70_frozen_completions_enabled()
        or v70_full_native_reuse_enabled()
        or selected_l0_ruleset() != "ver9"
        or selected_endpoint_policy() != "legacy_compatible"
        or ctx.policy != "legacy_compatible"
        or ctx.protect_origin_prefix is not True
        or ctx.allow_single_center_one_sided != (
            _single_center_one_sided_endpoint_policy_enabled(None)
        )
    ):
        return nullcontext()
    identities = getattr(classifier, "_V70_NATIVE_GRAPH_IDENTITIES", None)
    if type(identities) is not dict:
        return nullcontext()
    native_functions = (
        ("classify_l0_whole_priority", getattr(classifier, "_V68_NATIVE_CLASSIFIER_IDENTITY", None)),
        ("_solve_whole_priority_rows", getattr(classifier, "_V68_NATIVE_SOLVER_IDENTITY", None)),
        *((name, identities.get(name)) for name in (
            "build_candidates", "_v27_extreme_reverse_filtered_graph",
            "_v30_three_seg_strict_successor_qualified_graph",
        )),
    )
    for name, identity in native_functions:
        current = getattr(classifier, name, None)
        if (
            type(identity) is not tuple or len(identity) != 2
            or current is not identity[0]
            or current.__code__ is not identity[1]
        ):
            return nullcontext()
    if not suffix or any(
        type(row) is not dict or row.get("is_sure") is not True
        for row in suffix
    ):
        return nullcontext()
    span = ctx.match_sub_domain(suffix)
    if span is None or (span[0] == 0 and ctx.head_start_filtered):
        return nullcontext()
    # Matching indices alone is insufficient: an edited price, confirmation,
    # provenance field or type must fall back to the unchanged native build.
    # marshal v2 preserves builtin value types and does not run user callbacks.
    try:
        source_identity = marshal.dumps(list(suffix), 2)
        same_source = source_identity == marshal.dumps(
            list(ctx.domain[span[0]:span[1]]), 2
        )
    except (TypeError, ValueError, OverflowError, RecursionError):
        same_source = False
    if not same_source:
        return nullcontext()
    return _use_standalone_prefix_source(ctx, source_identity)


def _standalone_later_completion(
    physical_rows: Sequence[Mapping[str, Any]],
    *,
    later_start_idx: int,
    later_end_idx: int,
) -> tuple[dict[str, Any] | None, str]:
    from .l0_whole_priority import classify_l0_whole_priority

    suffix = [
        dict(row) for row in physical_rows
        if int(row["idx"]) >= later_start_idx
    ]
    if not suffix:
        return None, "later_suffix_missing"
    with disable_earlier_extreme_boundary(), _source_bound_standalone_prefix(suffix):
        token = _STANDALONE_SUFFIX.set(suffix)
        try:
            result = classify_l0_whole_priority(
                suffix,
                base_level="L0",
                fixed_classification_head=True,
            )
        finally:
            _STANDALONE_SUFFIX.reset(token)
    matching = [
        unit for unit in result.get("final_walks") or []
        if (
            int(unit["start_seg_idx"]), int(unit["end_seg_idx"])
        ) == (later_start_idx, later_end_idx)
    ]
    if len(matching) != 1:
        return None, "later_not_selected_in_standalone_replay"
    unit = dict(matching[0])
    witness = dict(unit.get("completion_confirmation_witness") or {})
    reverse_range = list(witness.get("reverse_structure_range") or [])
    if witness.get("confirmation_channel") != "immediate_strict_reverse":
        return None, "later_completion_is_not_immediate_strict_reverse"
    if witness.get("confirmation_root_natural_q0") is not True:
        return None, "later_confirmation_root_is_not_natural"
    if witness.get("reverse_structure_requires_own_completion") is not False:
        return None, "later_completion_borrows_chained_successor"
    if len(reverse_range) != 2 or int(reverse_range[0]) != later_end_idx + 1:
        return None, "later_confirmation_is_not_immediately_adjacent"
    return unit, ""


def rebuild_verified_anchor_additions(
    *,
    physical_rows: Sequence[Mapping[str, Any]],
    domain: Sequence[Mapping[str, Any]],
    protected_ranges: Sequence[Sequence[int]] = (),
    fixed_classification_head: bool = False,
) -> list[dict[str, Any]]:
    """Replay each prior anchor only at its original causal decision prefix."""
    anchors = verified_earlier_extreme_anchors()
    if not anchors:
        return []
    from .earlier_extreme_history import current_prefix_only
    from .l0_whole_priority import classify_l0_whole_priority

    position_by_idx = {int(row["idx"]): pos for pos, row in enumerate(domain)}
    rebuilt: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []
    for anchor in sorted(
        anchors, key=lambda value: int(value["earlier_range"][0])
    ):
        earlier = [int(value) for value in anchor["earlier_range"]]
        displaced = [int(value) for value in anchor["displaced_native_range"]]
        later = [int(value) for value in anchor["later_range"]]
        native_pair = [int(value) for value in anchor["native_pair_range"]]
        decision = int(anchor["boundary_decision_asof_seg_idx"])
        if (
            earlier[0] != displaced[0]
            or earlier[0] != native_pair[0]
            or earlier[1] != int(anchor["new_turn"])
            or displaced[1] != int(anchor["old_turn"])
            or later[1] != native_pair[1]
            or decision > int(domain[-1]["idx"])
            or earlier[1] not in position_by_idx
            or later[0] not in position_by_idx
            or later[1] not in position_by_idx
            or earlier[0] not in position_by_idx
        ):
            raise RuntimeError("verified earlier-extreme anchor range is invalid")
        start = position_by_idx[earlier[0]]
        turn = position_by_idx[earlier[1]] + 1
        later_start = position_by_idx[later[0]]
        end = position_by_idx[later[1]] + 1
        if turn != later_start or native_pair != [earlier[0], later[1]]:
            raise RuntimeError("verified earlier-extreme anchor is disconnected")
        outer = (start, end)
        if any(outer[0] < right and left < outer[1] for left, right in occupied):
            raise RuntimeError("verified earlier-extreme anchors overlap")
        if _overlaps_protection(earlier[0], later[1], protected_ranges):
            raise RuntimeError("verified earlier-extreme anchor overlaps protection")
        if verified_anchor_source_digest(physical_rows, decision) != anchor[
            "source_digest"
        ]:
            raise RuntimeError("verified earlier-extreme anchor source digest changed")
        frontier = dict(anchor["source_frontier"])
        if any(
            int(frontier.get(name, -1)) != decision
            for name in (
                "last_confirmed_seg_idx", "decision_asof_seg_idx",
                "evidence_confirmation_asof_seg_idx",
            )
        ):
            raise RuntimeError("verified earlier-extreme anchor frontier is invalid")
        replay_cache = _AUDIT_ANCHOR_REPLAY_CACHE.get()
        cache_key = None
        cached_entry = None
        if replay_cache is not None:
            prior_sig = tuple(
                (
                    tuple(
                        int(v)
                        for v in (item.get("witness") or {}).get(
                            "native_pair_range"
                        )
                        or ()
                    ),
                    tuple(
                        int(v)
                        for v in (item.get("witness") or {}).get(
                            "earlier_range"
                        )
                        or ()
                    ),
                    tuple(
                        int(v)
                        for v in (item.get("witness") or {}).get(
                            "later_range"
                        )
                        or ()
                    ),
                    int(
                        (item.get("witness") or {}).get(
                            "boundary_decision_asof_seg_idx", -1
                        )
                    ),
                )
                for item in rebuilt
            )
            cache_key = (
                anchor["source_digest"],
                tuple(earlier),
                tuple(displaced),
                tuple(later),
                tuple(native_pair),
                decision,
                bool(fixed_classification_head),
                prior_sig,
            )
            cached_entry = replay_cache.get(cache_key)
        if cached_entry is not None:
            addition = deepcopy(cached_entry[0])
            replay_indices = list(cached_entry[1])
        else:
            replay_source = [
                deepcopy(row) for row in physical_rows
                if int(row["idx"]) <= decision
            ]
            anchor_token = _VERIFIED_ANCHORS.set(())
            disabled_token = _DISABLED.set(False)
            try:
                from .audit_native_stage import request
                with current_prefix_only(rebuilt), request(replay_source, anchor):
                    replayed = classify_l0_whole_priority(
                        replay_source,
                        base_level="L0",
                        fixed_classification_head=fixed_classification_head,
                        _emit_completion_frontier=False,
                        _v70_selection_only=True,
                    )
            finally:
                _DISABLED.reset(disabled_token)
                _VERIFIED_ANCHORS.reset(anchor_token)
            matches = [
                deepcopy(item)
                for item in replayed.get("selected_additions") or []
                if list((item.get("witness") or {}).get("native_pair_range") or ())
                == native_pair
                and list((item.get("witness") or {}).get("earlier_range") or ())
                == earlier
                and list((item.get("witness") or {}).get("later_range") or ())
                == later
                and int((item.get("witness") or {}).get(
                    "boundary_decision_asof_seg_idx", -1
                )) == decision
            ]
            if len(matches) != 1:
                raise RuntimeError(
                    "verified earlier-extreme anchor did not replay at its decision prefix"
                )
            addition = matches[0]
            replay_indices = [
                int(value) for value in replayed.get("domain_indices") or []
            ]
            if replay_cache is not None and cache_key is not None:
                replay_cache[cache_key] = (
                    deepcopy(addition),
                    tuple(replay_indices),
                )
        addition["left_edge"] = (start, turn)
        addition["right_edge"] = (later_start, end)
        for candidate_name, edge in (
            ("left_candidate", (start, turn)),
            ("right_candidate", (later_start, end)),
        ):
            candidate = dict(addition[candidate_name])
            candidate["start_offset"] = int(edge[0])
            candidate["end_offset"] = int(edge[1]) - 1
            addition[candidate_name] = candidate
        predecessors = []
        for edge_start, edge_end, is_walk in addition.get(
            "predecessor_edges"
        ) or ():
            predecessors.append((
                position_by_idx[replay_indices[int(edge_start)]],
                position_by_idx[replay_indices[int(edge_end) - 1]] + 1,
                bool(is_walk),
            ))
        addition["predecessor_edges"] = tuple(predecessors)
        addition["witness"]["verified_anchor"] = {
            "schema": VERIFIED_ANCHOR_SCHEMA,
            "source_digest": anchor["source_digest"],
        }
        rebuilt.append(addition)
        occupied.append(outer)
    return rebuilt


def _use_suffix_contract(domain) -> bool:
    from .v70_incremental_prefix import active_v70_prefix_context
    if active_v70_prefix_context() is None:
        # The cold final selector has checked the complete native row array.
        # All prior predicates still use their original values. A suffix is
        # invalid exactly through the last unconfirmed or incomplete row.
        from .final_raw_replay import contract
        if not contract(domain):
            return False
    if len(domain) >= 256:
        return True
    # The native short replay uses the same ordered source contract. A
    # custom/one-shot declaration is not eligible for reordering reads.
    from .fixed_core_member_continuity import _EXPLICIT_FIELDS_KEY, _MISSING_FIELDS_KEY
    if (bridge_source_fields_were_explicit is not _NATIVE_BRIDGE[0]
            or bridge_source_fields_were_explicit.__code__ is not _NATIVE_BRIDGE[1]):
        return False
    for row in domain:
        if type(row) is not dict:
            return False
        declared = row.get(_EXPLICIT_FIELDS_KEY)
        if (type(declared) not in (list, tuple)
                or type(row.get(_MISSING_FIELDS_KEY)) not in (tuple, list, type(None))
                or type(row.get("dir")) not in (str, type(None))
                or any(type(key) is not str for key in declared)):
            return False
    return True


_NATIVE_BRIDGE = (
    bridge_source_fields_were_explicit, bridge_source_fields_were_explicit.__code__
)


def _last_invalid_source(domain, start: int) -> int:
    """Last suffix position failing the original exact source contract."""
    for i in range(len(domain) - 1, start - 1, -1):
        row = domain[i]
        if row.get("is_sure") is not True or not bridge_source_fields_were_explicit(row):
            return i
    return -1


def select_earlier_extreme_boundaries(
    *,
    physical_rows: Sequence[Mapping[str, Any]],
    domain: Sequence[Mapping[str, Any]],
    selected_edges: Sequence[tuple[int, int, bool]],
    qualified_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    completed_candidates: Mapping[int, Sequence[Mapping[str, Any]]],
    completion_confirmations: Mapping[tuple[int, int], Mapping[str, Any]],
    protected_ranges: Sequence[Sequence[int]] = (),
    protected_edges: Sequence[tuple[int, int]] = (),
) -> dict[str, Any]:
    """Return a revised completed path plus classifier-owned certificates."""
    confirmed_physical = [
        row for row in physical_rows if row.get("is_sure") is True
    ]
    if not domain or not confirmed_physical:
        return {
            "edges": tuple(selected_edges), "additions": [],
            "blocked_counts": {}, "standalone_replay_count": 0,
        }
    decision_asof = int(domain[-1]["idx"])
    confirmed_physical = [
        row for row in confirmed_physical
        if int(row["idx"]) <= decision_asof
    ]
    raw_by_idx = {int(row["idx"]): row for row in physical_rows}
    candidates = _candidate_map(qualified_candidates)
    completed = _candidate_map(completed_candidates)
    protected_edge_set = {
        (int(start), int(end)) for start, end in protected_edges
    }
    guard = InternalReboundBoundaryGuard(
        domain, physical_rows=confirmed_physical,
    )
    edges = list(selected_edges)
    additions: list[dict[str, Any]] = []
    blocked: dict[str, int] = {}
    standalone_cache: dict[
        tuple[int, int], tuple[dict[str, Any] | None, str]
    ] = {}

    # Find the latest source-contract failure once, lazily. A suffix is
    # invalid precisely when it includes that position. Still certify each
    # cut against the original graphs and the visible current frontier.
    last_invalid_source: int | None = None
    # Regular classifier feeds native row dictionaries and string provenance.
    # Keep custom/public input handling and the independent audit path unchanged.
    use_suffix_contract = _use_suffix_contract(domain)

    retired_proposals = _LOCAL_RETIRED_PROPOSALS.get()
    position = 0
    while position + 1 < len(edges):
        left = edges[position]
        right = edges[position + 1]
        start, old_turn_exclusive, left_walk = left
        right_start, end, right_walk = right
        if (
            not left_walk or not right_walk
            or old_turn_exclusive != right_start
            or (start, old_turn_exclusive) in protected_edge_set
            or (right_start, end) in protected_edge_set
        ):
            position += 1
            continue
        direction = str(domain[start].get("direction") or "")
        right_direction = str(domain[right_start].get("direction") or "")
        if not direction or direction == right_direction:
            position += 1
            continue
        pair_start_idx = int(domain[start]["idx"])
        pair_end_idx = int(domain[end - 1]["idx"])
        if use_suffix_contract and last_invalid_source is None:
            # The walk advances in order. No source result survives this call.
            last_invalid_source = _last_invalid_source(domain, start)
        if (
            start <= last_invalid_source
            if last_invalid_source is not None else any(
                row.get("is_sure") is not True
                or not bridge_source_fields_were_explicit(row)
                for row in domain[start:]
            )
        ):
            blocked["decision_dependency_source_contract_failed"] = (
                blocked.get("decision_dependency_source_contract_failed", 0) + 1
            )
            position += 1
            continue
        if _overlaps_protection(pair_start_idx, pair_end_idx, protected_ranges):
            blocked["protected_pair"] = blocked.get("protected_pair", 0) + 1
            position += 1
            continue
        incumbent_price = float(domain[old_turn_exclusive - 1]["p2"])
        options: list[tuple[tuple[float, int], dict[str, Any]]] = []
        for new_right_start in range(start + 1, end):
            if new_right_start == old_turn_exclusive:
                continue
            proposed_left = candidates.get((start, new_right_start))
            proposed_right = candidates.get((new_right_start, end))
            if proposed_left is None or proposed_right is None:
                continue
            if (
                str(proposed_left.get("direction") or "") != direction
                or str(proposed_right.get("direction") or "") == direction
            ):
                continue
            if str(
                proposed_left.get("strict_endpoint_extreme_level") or ""
            ) != "both_strict":
                continue
            later_edge = (new_right_start, end)
            full_later_witness = completion_confirmations.get(later_edge)
            if later_edge not in completed or full_later_witness is None:
                blocked["later_not_completed_in_full_graph"] = (
                    blocked.get("later_not_completed_in_full_graph", 0) + 1
                )
                continue
            chunk = list(domain[start:new_right_start])
            if not chunk:
                continue
            if not all(
                all(
                    field in raw_by_idx.get(int(row["idx"]), {})
                    for field in (
                        "p1", "p2", "low", "high", "t1", "t2", "is_sure"
                    )
                )
                for row in chunk
            ):
                blocked["earlier_source_fields_not_explicit"] = (
                    blocked.get("earlier_source_fields_not_explicit", 0) + 1
                )
                continue
            new_price = float(chunk[-1]["p2"])
            full_low = min(float(row["low"]) for row in chunk)
            full_high = max(float(row["high"]) for row in chunk)
            start_price = float(chunk[0]["p1"])
            start_extreme = abs(
                start_price - (full_low if direction == "up" else full_high)
            ) <= EPSILON
            end_extreme = abs(
                new_price - (full_high if direction == "up" else full_low)
            ) <= EPSILON
            if not start_extreme or not end_extreme or not _better(
                direction, new_price, incumbent_price
            ):
                continue
            if guard._rebuild(start, new_right_start - 1, end - 1) is not None:
                blocked["normal_center_oscillation_absorbable"] = (
                    blocked.get("normal_center_oscillation_absorbable", 0) + 1
                )
                continue
            later_start_idx = int(domain[new_right_start]["idx"])
            later_end_idx = pair_end_idx
            cache_key = (later_start_idx, later_end_idx)
            if (
                retired_proposals and (
                    pair_start_idx, int(domain[old_turn_exclusive-1]["idx"]),
                    int(domain[new_right_start-1]["idx"]), pair_end_idx,
                ) in retired_proposals
            ):
                blocked["retired_proposal_standalone_not_replayed"] = (
                    blocked.get("retired_proposal_standalone_not_replayed", 0) + 1
                )
                continue
            if cache_key not in standalone_cache:
                with use_local_retired_proposals(()):
                    standalone_cache[cache_key] = _standalone_later_completion(
                        confirmed_physical,
                        later_start_idx=later_start_idx,
                        later_end_idx=later_end_idx,
                    )
            standalone, failure = standalone_cache[cache_key]
            if standalone is None:
                blocked[failure] = blocked.get(failure, 0) + 1
                continue
            standalone_witness = dict(
                standalone.get("completion_confirmation_witness") or {}
            )
            evidence_asof = max(
                int(full_later_witness.get("evidence_confirmation_asof_seg_idx") or 0),
                int(standalone_witness.get("evidence_confirmation_asof_seg_idx") or 0),
                later_end_idx,
            )
            confirmation_idx = max(
                int(full_later_witness.get("confirmation_effective_seg_idx") or 0),
                int(standalone_witness.get("confirmation_effective_seg_idx") or 0),
                later_end_idx,
            )
            new_turn_idx = int(domain[new_right_start - 1]["idx"])
            witness = {
                "schema": CERTIFICATE_SCHEMA,
                "confirmation_channel": COMPLETION_CHANNEL,
                "earlier_range": [pair_start_idx, new_turn_idx],
                "displaced_native_range": [
                    pair_start_idx, int(domain[old_turn_exclusive - 1]["idx"])
                ],
                "later_range": [later_start_idx, later_end_idx],
                "native_pair_range": [pair_start_idx, pair_end_idx],
                "old_turn": int(domain[old_turn_exclusive - 1]["idx"]),
                "new_turn": new_turn_idx,
                "direction": direction,
                "old_price": incumbent_price,
                "new_price": new_price,
                "full_envelope": {
                    "low": full_low, "high": full_high,
                    "start_is_directional_extreme": True,
                    "end_is_directional_extreme": True,
                },
                "reverse_structure_range": [later_start_idx, later_end_idx],
                # The later leg may have become complete earlier, but this new
                # boundary is first adopted only at the actual decision prefix.
                "confirmation_effective_seg_idx": decision_asof,
                "boundary_decision_asof_seg_idx": decision_asof,
                "evidence_confirmation_asof_seg_idx": decision_asof,
                "decision_asof_seg_idx": decision_asof,
                "source_frontier": {
                    "last_confirmed_seg_idx": int(domain[-1]["idx"]),
                    "decision_asof_seg_idx": decision_asof,
                    "evidence_confirmation_asof_seg_idx": decision_asof,
                },
                "later_completion": {
                    "full_prefix_completed_edge": True,
                    "standalone_selected": True,
                    "full_prefix_witness": deepcopy(dict(full_later_witness)),
                    "standalone_witness": deepcopy(standalone_witness),
                    "completion_evidence": standalone.get("completion_evidence"),
                    "later_confirmation_effective_seg_idx": confirmation_idx,
                    "later_evidence_confirmation_asof_seg_idx": evidence_asof,
                },
                "anti_absorption": {"rebuilt": True, "absorbable": False},
                "protection": {
                    "frozen_or_protected_overlap": False,
                    "confirmed_reverse_bsp_overlap": False,
                },
                "source_ranges_exact_once": True,
            }
            options.append((
                _rank(direction, new_price, new_turn_idx),
                {
                    "left_edge": (start, new_right_start),
                    "right_edge": (new_right_start, end),
                    "left_candidate": dict(proposed_left),
                    # Preserve the classifier's completed candidate, not the
                    # shape-only Q0 copy; the materializer reads its sure flag.
                    "right_candidate": dict(completed[later_edge]),
                    "right_witness": deepcopy(dict(full_later_witness)),
                    "predecessor_edges": tuple(edges[:position]),
                    "witness": witness,
                },
            ))
        if not options:
            position += 1
            continue
        _score, selected = max(options, key=lambda value: value[0])
        left_edge = selected["left_edge"]
        right_edge = selected["right_edge"]
        edges[position : position + 2] = [
            (left_edge[0], left_edge[1], True),
            (right_edge[0], right_edge[1], True),
        ]
        additions.append(selected)
        position += 2

    return {
        "edges": tuple(edges),
        "additions": additions,
        "blocked_counts": dict(sorted(blocked.items())),
        "standalone_replay_count": len(standalone_cache),
    }
