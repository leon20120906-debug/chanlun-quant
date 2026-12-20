"""Keep a fixed-center reverse BSP cut that was selected on its confirmed prefix."""
from __future__ import annotations

from bisect import bisect_right
from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import marshal
from typing import Any, Iterator, Mapping, Sequence

from .l0_rule_policy import completion_available_frontier
from .search_runtime import current_search_runtime, run_in_isolated_search_scope, runtime_check
from .v26_tail_scope import use_cold_full_initialization


# Prefix proofs re-run the native classifier without inheriting an outer
# optimizer, cache or requested alternative. Carry just the preceding proved cut.
_PREFIX_ANCHOR: ContextVar[tuple[int, ...] | None] = ContextVar(
    "reverse_bsp_prefix_anchor", default=None,
)
_PREFIX_ALLOW_SINGLE_CENTER_ONE_SIDED_ENDPOINT: ContextVar[bool | None] = (
    ContextVar(
        "reverse_bsp_prefix_allow_single_center_one_sided_endpoint",
        default=None,
    )
)
_PREFIX_GRAPH_CACHE: ContextVar[PrefixReplayGraphCache | None] = ContextVar(
    "reverse_bsp_prefix_graph_cache", default=None,
)
_V70_BSP_MEMO: ContextVar[dict[Any, Any] | None] = ContextVar(
    "v70_reverse_bsp_prefix_memo", default=None,
)
_AUDIT_INDEPENDENT_BSP_MEMO: ContextVar[dict[Any, Any] | None] = ContextVar(
    "v70_audit_independent_reverse_bsp_prefix_memo", default=None,
)
_PREFIX_GRAPH_CACHE_MAX_BYTES = 128 * 1024 * 1024
_PREFIX_GRAPH_CACHE_MAX_ENTRIES = 8


@contextmanager
def use_v70_bsp_prefix_memo(
    memo: dict[Any, Any] | None = None,
) -> Iterator[dict[Any, Any]]:
    """Share isolated V68 prefix cut proofs within one V70 history replay."""
    store = {} if memo is None else memo
    token = _V70_BSP_MEMO.set(store)
    try:
        yield store
    finally:
        _V70_BSP_MEMO.reset(token)


@contextmanager
def use_audit_independent_bsp_memo(
    memo: dict[Any, Any] | None = None,
) -> Iterator[dict[Any, Any]]:
    """Share isolated independent-replay V68 proofs within one audit call."""
    store = {} if memo is None else memo
    token = _AUDIT_INDEPENDENT_BSP_MEMO.set(store)
    try:
        yield store
    finally:
        _AUDIT_INDEPENDENT_BSP_MEMO.reset(token)


class PrefixReplayGraphCache:
    """Typed snapshots for one isolated native prefix, never a later prefix.

    This deliberately does not activate the outer classifier graph cache or
    any cold-history/search scope. Keys are supplied by the graph builder and
    must bind every effective source and policy input. Values are frozen and
    reconstructed on reads so downstream qualification cannot alter a saved
    raw graph. Both serialized keys and values count against the byte bound.
    """

    def __init__(self) -> None:
        self.entries: OrderedDict[bytes, bytes] = OrderedDict()
        self._identities: dict[int, Any] = {}
        self.bytes = 0
        self.stats = dict.fromkeys(
            ("hits", "misses", "stores", "oversized", "bypassed", "evictions"), 0,
        )

    def get(self, key: bytes) -> Any | None:
        if type(key) is not bytes:
            self.stats["bypassed"] += 1
            return None
        encoded = self.entries.get(key)
        if encoded is None:
            self.stats["misses"] += 1
            return None
        try:
            value = marshal.loads(encoded)
        except (EOFError, TypeError, ValueError):
            del self.entries[key]
            self.bytes -= len(key) + len(encoded)
            self.stats["bypassed"] += 1
            return None
        self.entries.move_to_end(key)
        self.stats["hits"] += 1
        return value

    def put(self, key: bytes, value: Any) -> bool:
        if type(key) is not bytes:
            self.stats["bypassed"] += 1
            return False
        try:
            encoded = marshal.dumps(value, 4)
        except (TypeError, ValueError, OverflowError, RecursionError):
            self.stats["bypassed"] += 1
            return False
        size = len(key) + len(encoded)
        if size > _PREFIX_GRAPH_CACHE_MAX_BYTES:
            self.stats["oversized"] += 1
            return False
        previous = self.entries.pop(key, None)
        if previous is not None:
            self.bytes -= len(key) + len(previous)
        while self.entries and (
            len(self.entries) >= _PREFIX_GRAPH_CACHE_MAX_ENTRIES
            or self.bytes + size > _PREFIX_GRAPH_CACHE_MAX_BYTES
        ):
            old_key, old_value = self.entries.popitem(last=False)
            self.bytes -= len(old_key) + len(old_value)
            self.stats["evictions"] += 1
        self.entries[key] = encoded
        self.bytes += size
        self.stats["stores"] += 1
        return True

    def retain_identity(self, value: Any) -> int:
        """Keep a callable owner alive for the lifetime of its numeric key."""
        identity = id(value)
        if identity in self._identities and self._identities[identity] is not value:
            raise RuntimeError("prefix_graph_cache_identity_collision")
        self._identities[identity] = value
        return identity

    def clear(self) -> None:
        self.entries.clear()
        self._identities.clear()
        self.bytes = 0


def prefix_replay_graph_cache() -> PrefixReplayGraphCache | None:
    """Only the current unbudgeted native prefix may use its private memo."""
    if _PREFIX_ANCHOR.get() is None or current_search_runtime() is not None:
        return None
    return _PREFIX_GRAPH_CACHE.get()


def prefix_replay_runtime():
    return current_search_runtime() if _PREFIX_ANCHOR.get() is not None else None


def prefix_replay_one_sided_endpoint_setting() -> bool | None:
    """Return the receipt-bound V69 endpoint policy inside prefix replay."""
    return _PREFIX_ALLOW_SINGLE_CENTER_ONE_SIDED_ENDPOINT.get()


def _event_key(event):
    if (event.get("requires_split") is not True
            or event.get("relation_to_walk") != "reverse"
            or event.get("origin_prefix_reference")
            or int(event.get("center_id", -1)) < 0):
        return None
    return (
        event["event_type"], tuple(event["center_core_global_indices"]),
        event["center_zd"], event["center_zg"], event["cut_extreme_global_idx"],
        event["leave_global_idx"], event["confirm_global_idx"],
    )


def _selected_at_event(rows, level, anchor, cold_scope):
    from .l0_whole_priority import classify_l0_whole_priority

    token = _PREFIX_ANCHOR.set(anchor)
    cache = None
    cache_token = None
    try:
        cache = PrefixReplayGraphCache() if current_search_runtime() is None else None
        cache_token = _PREFIX_GRAPH_CACHE.set(cache)
        with use_cold_full_initialization(enabled=cold_scope):
            result = classify_l0_whole_priority(
                rows, base_level=level, endpoint_policy="legacy_compatible",
                fixed_classification_head=bool(anchor) or not cold_scope,
                _allow_cold_short_pending_initialization=False,
                _emit_completion_frontier=False, _honor_completion_selection_prefix=False,
            )
        return result["final_units"]
    finally:
        if cache_token is not None:
            _PREFIX_GRAPH_CACHE.reset(cache_token)
        if cache is not None:
            cache.clear()
        _PREFIX_ANCHOR.reset(token)


def _selected_at_event_with_endpoint_policy(
    rows, level, anchor, cold_scope,
    allow_single_center_one_sided_directional_endpoint,
    v70_ctx=None,
    use_frozen=False,
):
    token = _PREFIX_ALLOW_SINGLE_CENTER_ONE_SIDED_ENDPOINT.set(
        bool(allow_single_center_one_sided_directional_endpoint)
    )
    try:
        if v70_ctx is not None:
            from .v70_incremental_prefix import use_v70_prefix_context

            with use_v70_prefix_context(
                v70_ctx,
                use_frozen_completions=bool(use_frozen),
                allow_full_native=True,
            ):
                return _selected_at_event(rows, level, anchor, cold_scope)
        return _selected_at_event(rows, level, anchor, cold_scope)
    finally:
        _PREFIX_ALLOW_SINGLE_CENTER_ONE_SIDED_ENDPOINT.reset(token)


def _native_prefix_context(level, allow_single_center_one_sided_directional_endpoint):
    from .v70_incremental_prefix import (
        active_v70_prefix_context,
        v70_frozen_completions_enabled,
    )

    caller_v70_ctx = active_v70_prefix_context()
    propagate_ctx = (
        caller_v70_ctx
        if (
            caller_v70_ctx is not None
            and str(level).upper() == "L0"
            and caller_v70_ctx.policy == "legacy_compatible"
            and caller_v70_ctx.allow_single_center_one_sided
            == bool(allow_single_center_one_sided_directional_endpoint)
        )
        else None
    )
    propagate_frozen = bool(v70_frozen_completions_enabled()) if propagate_ctx is not None else False
    return propagate_ctx, propagate_frozen


def _selected_prefix_units(
    rows, level, anchor, cold_scope,
    allow_single_center_one_sided_directional_endpoint,
):
    propagate_ctx, propagate_frozen = _native_prefix_context(
        level, allow_single_center_one_sided_directional_endpoint,
    )
    return run_in_isolated_search_scope(
        (
            f"bsp-prefix/{level}/{rows[0]['idx']}/{rows[-1]['idx']}/{anchor}"
            f"/one-sided-{int(bool(allow_single_center_one_sided_directional_endpoint))}"
        ),
        _selected_at_event_with_endpoint_policy,
        rows,
        level,
        anchor,
        cold_scope,
        allow_single_center_one_sided_directional_endpoint,
        propagate_ctx,
        propagate_frozen,
    )


def _matching_prefix_cuts(
    rows, level, anchor, cold_scope, positions, eligible,
    allow_single_center_one_sided_directional_endpoint,
):
    units = _selected_prefix_units(
        rows, level, anchor, cold_scope,
        allow_single_center_one_sided_directional_endpoint,
    )
    if anchor and not any(
        unit["unit_type"] == "walk" and unit.get("is_sure") is True
        and (unit["start_seg_idx"], unit["end_seg_idx"]) == anchor for unit in units
    ):
        return ()
    matches = []
    for unit in units:
        if unit["unit_type"] != "walk" or unit.get("is_sure") is not True:
            continue
        start = positions[unit["start_seg_idx"]]
        end = positions[unit["end_seg_idx"]] + 1
        proof = unit.get("completion_confirmation_witness")
        if not proof or completion_available_frontier(proof) > rows[-1]["idx"]:
            continue
        if any((start, end, _event_key(e)) in eligible for e in unit.get("third_bsp_events") or ()):
            matches.append((start, end))
    return tuple(matches)


_NATIVE_PREFIX_REPLAY_FUNCTIONS = tuple(
    (name, function, function.__code__)
    for name, function in (
        ("_event_key", _event_key),
        ("_selected_at_event", _selected_at_event),
        ("_selected_at_event_with_endpoint_policy", _selected_at_event_with_endpoint_policy),
        ("_native_prefix_context", _native_prefix_context),
        ("_selected_prefix_units", _selected_prefix_units),
        ("_matching_prefix_cuts", _matching_prefix_cuts),
    )
)
_NATIVE_SELECTION_MEMO_KEY = ("native_prefix_selected_event_facts", 1)


def _native_prefix_selection_cache(memo, v70_memo, *, level, one_sided):
    if current_search_runtime() is not None:
        return None
    if any(
        globals().get(name) is not function or function.__code__ is not code
        for name, function, code in _NATIVE_PREFIX_REPLAY_FUNCTIONS
    ):
        return None
    from . import l0_whole_priority as classifier

    identity = getattr(classifier, "_V68_NATIVE_CLASSIFIER_IDENTITY", None)
    solver_identity = getattr(classifier, "_V68_NATIVE_SOLVER_IDENTITY", None)
    if (
        not identity
        or classifier.classify_l0_whole_priority is not identity[0]
        or classifier.classify_l0_whole_priority.__code__ is not identity[1]
        or not solver_identity
        or classifier._solve_whole_priority_rows is not solver_identity[0]
        or classifier._solve_whole_priority_rows.__code__ is not solver_identity[1]
    ):
        return None
    owner, frozen = _native_prefix_context(level, one_sided)
    if frozen:
        return None
    from .native_prefix_selection_memo import NativePrefixSelectionMemo

    # The existing outcome memo also spans native standalone classifications;
    # those create a new V70-local memo and would otherwise hide the parent's
    # identical prefix facts. Both stores remain inside their existing
    # producer/auditor lane. A later completion graph supplies no answer.
    store = memo if memo is not None else v70_memo
    if store is None:
        return None
    cached = store.get(_NATIVE_SELECTION_MEMO_KEY)
    if not isinstance(cached, NativePrefixSelectionMemo):
        cached = NativePrefixSelectionMemo(store)
        store[_NATIVE_SELECTION_MEMO_KEY] = cached
    elif cached.store_owner is not store:
        cached = cached.copy_for_store(store)
        store[_NATIVE_SELECTION_MEMO_KEY] = cached
    # The surrounding legacy memo evicts its oldest dictionary key. Keep this
    # independently bounded fact cache while its entries are actively used.
    store.pop(_NATIVE_SELECTION_MEMO_KEY)
    store[_NATIVE_SELECTION_MEMO_KEY] = cached
    signature = tuple(item for _, fn, code in _NATIVE_PREFIX_REPLAY_FUNCTIONS for item in (fn, code)) + identity + solver_identity
    cached.bind(owner, signature)
    return cached


def _selected_prefix_event_facts(rows, level, anchor, cold_scope, one_sided):
    units = _selected_prefix_units(rows, level, anchor, cold_scope, one_sided)
    anchor_present = not anchor or any(
        unit["unit_type"] == "walk" and unit.get("is_sure") is True
        and (unit["start_seg_idx"], unit["end_seg_idx"]) == anchor for unit in units
    )
    if not anchor_present:
        return False, ()
    facts = []
    for unit in units:
        if unit["unit_type"] != "walk" or unit.get("is_sure") is not True:
            continue
        proof = unit.get("completion_confirmation_witness")
        if not proof or completion_available_frontier(proof) > rows[-1]["idx"]:
            continue
        facts.append((
            unit["start_seg_idx"], unit["end_seg_idx"],
            tuple(_event_key(event) for event in unit.get("third_bsp_events") or ()),
        ))
    return True, tuple(facts)


def _matching_selected_prefix_facts(facts, positions, eligible):
    anchor_present, selected = facts
    if not anchor_present:
        return ()
    matches = []
    for begin, last, events in selected:
        start, end = positions[begin], positions[last] + 1
        if any((start, end, event) in eligible for event in events):
            matches.append((start, end))
    return tuple(matches)


_NATIVE_PREFIX_REPLAY_FUNCTIONS += tuple(
    (name, function, function.__code__)
    for name, function in (
        ("_selected_prefix_event_facts", _selected_prefix_event_facts),
        ("_matching_selected_prefix_facts", _matching_selected_prefix_facts),
        ("completion_available_frontier", completion_available_frontier),
    )
)


def confirmed_reverse_bsp_cuts(
    domain: Sequence[Mapping[str, Any]],
    completed: Mapping[int, Sequence[Mapping[str, Any]]],
    *, window_start: int, level: str, cold_scope: bool, has_physical_suffix: bool,
    independent_replay: bool = False,
    allow_single_center_one_sided_directional_endpoint: bool = True,
) -> tuple[tuple[int, int], ...]:
    """Return exact, nonoverlapping completed edges, in local half-open coordinates.

    A candidate is only a lookup hint. Replay all rivals through its actual
    confirmation, then require the selected unit, selected fixed core, event
    and available completion proof to agree. Later frontiers start at the
    preceding protected walk so its right side has its real predecessor.
    """
    if not domain:
        return ()
    positions = {int(row["idx"]): pos for pos, row in enumerate(domain)}
    anchor = _PREFIX_ANCHOR.get()
    if anchor is not None:
        runtime_check("reverse_bsp_prefix_selection")
        if not anchor or anchor[0] not in positions or anchor[1] not in positions:
            return ()
        return ((positions[anchor[0]], positions[anchor[1]] + 1),)

    events = defaultdict(set)
    for start, options in completed.items():
        if start < window_start:
            continue
        for candidate in options:
            cut = int(candidate["end_offset"])
            for event in candidate.get("third_bsp_events") or ():
                key = _event_key(event)
                if key is None or key[4] != domain[cut]["idx"]:
                    continue
                asof = positions.get(key[6])
                if asof is not None and cut < asof and (asof < len(domain) - 1 or has_physical_suffix):
                    events[asof].add((start, cut + 1, key))

    # During V70's fast chronological scan (when no prior V70 lock precedes the
    # active window), reuse the parent full-domain solver's already-proved V68
    # confirmed reverse BSP cuts directly. Any V70 hit is still certified by a
    # full exact replay with frozen mode disabled.
    if events and not independent_replay:
        from .v70_incremental_prefix import (
            active_v70_prefix_context,
            v70_frozen_completions_enabled,
        )

        v70_ctx = active_v70_prefix_context()
        if (
            v70_ctx is not None
            and v70_frozen_completions_enabled()
            and v70_ctx.known_bsp_cut_ranges is not None
        ):
            known_ranges = v70_ctx.known_bsp_cut_ranges
            fast_cuts: list[tuple[int, int]] = []
            for _asof, alternatives in sorted(events.items()):
                previous_end = fast_cuts[-1][1] if fast_cuts else window_start
                matched = sorted({
                    (start, cut_end)
                    for start, cut_end, _key in alternatives
                    if start >= previous_end
                    and (
                        int(domain[start]["idx"]),
                        int(domain[cut_end - 1]["idx"]),
                    )
                    in known_ranges
                })
                for cut in matched:
                    if not fast_cuts or cut[0] >= fast_cuts[-1][1]:
                        fast_cuts.append(cut)
            return tuple(fast_cuts)

    # Memoize only the result of this isolated native replay. The classifier
    # and the independent auditor each populate their own request-local memo.
    # Budgeted/checkpointed runs must still visit every original runtime stage.
    memo = None
    audit_memo = _AUDIT_INDEPENDENT_BSP_MEMO.get()
    v70_memo = (
        audit_memo
        if (independent_replay or audit_memo is not None)
        else _V70_BSP_MEMO.get()
    )
    if events and current_search_runtime() is None and len(positions) == len(domain):
        if independent_replay:
            from .final_walk_audit import independent_bsp_prefix_matches
            memo = independent_bsp_prefix_matches()
        elif audit_memo is not None:
            memo = audit_memo
        else:
            from .classifier_candidate_graph_cache import classifier_bsp_prefix_matches
            memo = classifier_bsp_prefix_matches()
    if memo is None and events and v70_memo is not None and len(positions) == len(domain):
        memo = v70_memo
    memo_limit = 8192 if memo is v70_memo and v70_memo is not None else 2048
    if memo is not None:
        from .classifier_candidate_graph_cache import _plain_cache_identity
        from .l0_whole_priority import rule_configuration
        policy = tuple(rule_configuration().items())
    cuts = []
    for asof, alternatives in sorted(events.items()):
        previous_end = cuts[-1][1] if cuts else window_start
        eligible = {item for item in alternatives if item[0] >= previous_end}
        if not eligible:
            continue
        first = cuts[-1][0] if cuts else window_start
        anchor = (domain[first]["idx"], domain[previous_end - 1]["idx"]) if cuts else ()
        runtime_check("reverse_bsp_confirmed_prefix")
        rows = domain[first:asof + 1]
        key = None
        if memo is not None and _plain_cache_identity(rows):
            try:
                marker = "_v65_failed_breakout_missing_source_fields"
                digest_rows = (
                    [
                        {k: v for k, v in row.items() if k != marker}
                        if type(row) is dict and marker in row and type(row[marker]) is list and not row[marker]
                        else row
                        for row in rows
                    ]
                    if any(
                        type(row) is dict and marker in row and type(row[marker]) is list and not row[marker]
                        for row in rows
                    )
                    else rows
                )
                row_digest = hashlib.sha256(marshal.dumps(digest_rows, 2)).digest()
            except (ValueError, TypeError, OverflowError, RecursionError):
                pass
            else:
                key = (
                    policy,
                    bool(allow_single_center_one_sided_directional_endpoint),
                    level,
                    cold_scope,
                    anchor,
                    first,
                    row_digest,
                    frozenset(eligible),
                )
        matches = memo.get(key) if key is not None else None
        if matches is None and key is not None and v70_memo is not None and v70_memo is not memo:
            matches = v70_memo.get(key)
        offset_ticket = None
        if (matches is None and key is not None and audit_memo is not None
                and memo is audit_memo and not independent_replay):
            from . import audit_event_offsets
            matches, offset_ticket = audit_event_offsets.lookup(memo, key, rows, positions)
            if matches is not None:
                # Maintain the same normal memo and eviction order as a cold
                # lookup. Later requests at this offset need no translation.
                if len(memo) >= memo_limit:
                    memo.pop(next(iter(memo)))
                memo[key] = matches
        if matches is None:
            selected_cache = (
                _native_prefix_selection_cache(
                    memo, v70_memo, level=level,
                    one_sided=allow_single_center_one_sided_directional_endpoint,
                ) if key is not None else None
            )
            if selected_cache is None:
                matches = _matching_prefix_cuts(
                    rows, level, anchor, cold_scope, positions, eligible,
                    allow_single_center_one_sided_directional_endpoint,
                )
            else:
                # Neither local offsets nor the current alternative events are
                # inputs of the isolated native solver. Its selected source
                # facts can be reused; the complete current event filter cannot.
                selection_key = (
                    policy,
                    bool(allow_single_center_one_sided_directional_endpoint),
                    level, cold_scope, anchor, row_digest,
                )
                facts = selected_cache.get(selection_key)
                if facts is None:
                    facts = _selected_prefix_event_facts(
                        rows, level, anchor, cold_scope,
                        allow_single_center_one_sided_directional_endpoint,
                    )
                    selected_cache.put(selection_key, facts)
                matches = _matching_selected_prefix_facts(facts, positions, eligible)
            if key is not None:
                if len(memo) >= memo_limit:
                    memo.pop(next(iter(memo)))
                memo[key] = matches
                if offset_ticket is not None:
                    audit_event_offsets.remember(offset_ticket, matches)
        if key is not None and v70_memo is not None and v70_memo is not memo:
            if len(v70_memo) >= 8192:
                v70_memo.pop(next(iter(v70_memo)))
            v70_memo[key] = matches
        cuts.extend(matches)
        runtime_check("reverse_bsp_confirmed_prefix")
    return tuple(cuts)


def completed_without_crossing(completed, cuts):
    """Do not let a different predecessor jump over a selected BSP walk."""
    starts = [start for start, _ in cuts]
    protected = dict(cuts)
    result = {}
    for start, options in completed.items():
        i = bisect_right(starts, start)
        if start in protected:
            limit = protected[start]
            result[start] = [row for row in options if row["end_offset"] + 1 == limit]
        elif i and start < cuts[i - 1][1]:
            continue
        elif i < len(starts):
            result[start] = [row for row in options if row["end_offset"] < starts[i]]
        else:
            result[start] = options
    return result


def protected_cuts_are_reachable(
    completed, cuts, mandatory_completed_edges=(), *,
    domain=(), terminal_pending_allowed=None,
):
    """Return whether one alternating path reaches every cut and a legal tail."""
    if not cuts:
        return True
    directions_at = {0: {""}}
    required = {
        int(end): {
            str(candidate.get("direction") or "")
            for candidate in completed.get(int(start), ())
            if int(candidate.get("end_offset", -1)) + 1 == int(end)
        }
        for start, end in cuts
    }
    last_end = int(cuts[-1][1])
    domain_size = len(domain) if domain else last_end
    mandatory_by_start = {}
    for start, end in mandatory_completed_edges:
        start = int(start)
        mandatory_by_start[start] = min(
            int(end), mandatory_by_start.get(start, int(end))
        )
    for start in range(0, domain_size):
        prior_directions = directions_at.get(start, ())
        if not prior_directions:
            continue
        for candidate in completed.get(start, ()):
            end = int(candidate.get("end_offset", -1)) + 1
            direction = str(candidate.get("direction") or "")
            if (
                not start < end <= domain_size
                or not direction
                or candidate.get("terminal_pending_reverse_completion")
                is True
                or (
                    start in mandatory_by_start
                    and end != mandatory_by_start[start]
                )
            ):
                continue
            if any(
                not prior or direction != prior
                for prior in prior_directions
            ):
                directions_at.setdefault(end, set()).add(direction)
    cuts_reached = all(
        bool(expected.intersection(directions_at.get(int(end), ())))
        for end, expected in required.items()
    )
    if not cuts_reached or terminal_pending_allowed is None:
        return cuts_reached
    if directions_at.get(domain_size):
        return True
    for start in range(last_end, domain_size):
        if (
            start in mandatory_by_start
            or not terminal_pending_allowed(start)
        ):
            continue
        direction = str(domain[start].get("direction") or "")
        if any(
            not prior or direction != prior
            for prior in directions_at.get(start, ())
        ):
            return True
    return False
