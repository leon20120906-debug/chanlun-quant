"""Frame-local incremental facts for native V70 prefix replay only.

No selected cut, acceptance of a rebound, terminal eligibility, or final
confirmation is reusable here. The two reference functions are pure with
fixed read horizons. Geometry is a predicate of an inclusive source span.
"""
from __future__ import annotations

import marshal

from .classifier_candidate_graph_cache import _plain_cache_identity
from .cross_boundary_reference_bsp import (
    cross_boundary_reference_bsp_completion_witness as _cross,
    entry_tail_reference_bsp_completion_witness as _entry,
)
from .search_runtime import current_search_runtime
from .v70_incremental_prefix import active_v70_prefix_context

# Two separate slots per prefix scope: the main solve and its independent
# fixed-start replay. Each retains at most one sealed generation. Consume
# its previous one before storing another. No product keeps the old rows.
MAX_ROWS = 12288
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_VALUES_BYTES = 2 * 1024 * 1024
MAX_FACTS = 4096
_MISS = object()


def seal_role_rows(rows):
    """Use exact native row encodings, at most 8 MiB for this replay."""
    if (not 0 < len(rows) <= MAX_ROWS or not _plain_cache_identity(rows)
            or not all(type(r) is dict and type(r.get("idx")) is int for r in rows)):
        return None
    try:
        result, remaining = [], MAX_SOURCE_BYTES
        for row in rows:
            content = marshal.dumps(row, 2)
            remaining -= len(content)
            if remaining < 0:
                return None
            result.append(content)
        return tuple(result)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None


class LocalEvidence:
    def __init__(self, rows, source, rule, old, scope, *, standalone=False):
        self.standalone = standalone
        self.owner = scope
        self.rows = rows
        self.source = source
        self.rule = rule
        self.size = len(rows)
        self.previous = old.facts if old is not None else {}
        self.facts = {}
        self.used = 0
        self.append = old is not None
        self.hits = [0, 0, 0]
        self.misses = [0, 0, 0]
        self.fallback = 0
        self.local_hits = 0
        self._role_checked_from = self.size
        self._role_origin = None
        self._role_index = None
        self._role_binding = getattr(scope, "_open_role_observations", None)

    def open_role(self, start):
        # Only share the answer to the precise open-role query. Current
        # physical extrema, rebound and final absorption still run natively.
        binding = self._role_binding
        if binding is None or self.owner is None or not 0 <= start < self.size:
            return None
        if self._role_origin is None:
            span = self.owner.match_sub_domain(self.rows)
            if span is None:
                self._role_binding = None
                return None
            self._role_origin = span
        base, through = self._role_origin
        encoded, first_failure, geometry = binding
        dead = first_failure[base + start]
        if through - base - start < 2:
            return None
        # The order of intake does not matter. Check every row in the
        # requested suffix including explicit-field lists and confirmations.
        try:
            for i in range(self._role_checked_from - 1, start - 1, -1):
                if marshal.dumps(self.rows[i], 2) != encoded[base + i]:
                    self._role_binding = None
                    return None
        except (TypeError, ValueError, RecursionError, OverflowError):
            self._role_binding = None
            return None
        self._role_checked_from = min(self._role_checked_from, start)
        if through <= dead:
            return through < dead
        # Beyond the first failure we must solve the query again, including
        # reversals of the earlier answer. Prefix counts exclude cores whose
        # third/ninth member is beyond the query, and pair extensions receive
        # the explicit inclusive end. The mutable tables are frame-local.
        if self._role_index is None:
            from copy import copy
            self._role_index = copy(geometry)
            self._role_index.cache = {}
            self._role_index._v33_cache = {}
            self._role_index._core_exts = {}
            self._role_index._core_ext_complete = set()
        return self._role_index.witness(base + start, through - 1) is None

    def close(self):
        self.previous = {}
        self.rows = None
        self._role_binding = None
        self._role_index = None
        scope, self.owner = self.owner, None
        # Never publish a partially evaluated graph on a failed call.
        if active_v70_prefix_context() is scope:
            if self.standalone:
                scope._standalone_local_evidence = self
            else:
                scope._v70_local_evidence = self

    def store(self, key, value):
        weight = len(value) if type(value) is bytes else 0
        if len(self.facts) < MAX_FACTS and self.used + weight <= MAX_VALUES_BYTES:
            self.facts[key] = value
            self.used += weight
        else:
            self.fallback += 1

    def extreme(self, candidate, native, proof_cache):
        # The native terminal test reads these three fields plus p1/p2
        # over the inclusive source interval. All rows were proven sure.
        if type(candidate) is not dict:
            return native(self.rows, candidate, proof_cache=proof_cache)
        a, b, d = candidate["start_offset"], candidate["end_offset"], candidate.get("direction")
        if (type(a) is not int or type(b) is not int
                or not 0 <= a <= b < self.size or type(d) is not str or d not in ("up", "down")):
            return native(self.rows, candidate, proof_cache=proof_cache)
        key = (0, a, b, d)
        result = self.facts.get(key)
        if result is not None:
            self.local_hits += 1
            return result
        result = self.previous.get(key)
        if result is None:
            self.misses[0] += 1
            result = native(self.rows, candidate, proof_cache=proof_cache)
        else:
            self.hits[0] += 1
        self.store(key, result)
        return result

    def reference(self, candidate, channel):
        # Candidate reads of both functions: start, end, direction and
        # "qualified_by_strict_successor is True". Upper bound is always None.
        # Cross: initial 3, then 0/2/4 members, leave and retrace. Reaching
        # 9 returns immediately. Last possible read is end+8. Entry: end+2.
        native = _cross if channel == 1 else _entry
        if type(candidate) is not dict:
            return native(self.rows, candidate)
        a, b, d = candidate["start_offset"], candidate["end_offset"], candidate.get("direction")
        last = 8 if channel == 1 else 2
        if (type(a) is not int or type(b) is not int
                or not 0 <= a <= b < self.size - last or type(d) is not str or d not in ("up", "down")):
            self.fallback += 1
            return native(self.rows, candidate)
        key = (channel, a, b, d, candidate.get("qualified_by_strict_successor") is True)
        encoded = self.previous.get(key, _MISS)
        if encoded is _MISS:
            self.misses[channel] += 1
            result = native(self.rows, candidate)
            try:
                encoded = None if result is None else marshal.dumps(result, 4)
            except (TypeError, ValueError, RecursionError, OverflowError):
                self.fallback += 1
                return result
        else:
            self.hits[channel] += 1
            result = None if encoded is None else marshal.loads(encoded)
        self.store(key, encoded)
        return result


def open_evidence(rows, rule):
    scope = active_v70_prefix_context()
    if scope is None:
        return None
    # A main solve and a standalone solve often alternate at every frontier.
    # A single slot evicts BOTH prefixes. Never ask the other solve for
    # evidence. Both still require a complete, typed, one-row extension.
    from .earlier_extreme_boundary import inside_standalone_replay
    standalone = inside_standalone_replay()
    if standalone:
        old = getattr(scope, "_standalone_local_evidence", None)
        scope._standalone_local_evidence = None
    else:
        old = getattr(scope, "_v70_local_evidence", None)
        scope._v70_local_evidence = None
    if (current_search_runtime() is not None or type(rows) is not list
            or not 0 < len(rows) <= MAX_ROWS
            or not all(type(r) is dict and r.get("is_sure") is True for r in rows)
            or not _plain_cache_identity(rows)):
        return None
    try:
        source = marshal.dumps(rows, 2)
        if len(source) > MAX_SOURCE_BYTES:
            return None
        if (type(old) is not LocalEvidence or old.standalone is not standalone
                or old.rows is not None or old.rule != rule
                or old.size + 1 != len(rows) or marshal.dumps(rows[:-1], 2) != old.source):
            old = None
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None
    return LocalEvidence(rows, source, rule, old, scope, standalone=standalone)
