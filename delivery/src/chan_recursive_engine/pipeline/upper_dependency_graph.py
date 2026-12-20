"""Request-scoped native graph products for strict staged finalization.

The product deliberately stops before formal movement materialization.  It
contains only source-bound candidate/completion/confirmation facts produced by
the native solver.  A later normal classifier call may consume the stored
continuation once; the normal call still owns formal units, centers and audit.
"""
from __future__ import annotations

import hashlib
import marshal
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping, Sequence


FormalContinuation = Callable[[float], dict[str, Any]]
ProjectionResolver = Callable[[int, int], dict[str, Any]]
CoverabilityResolver = Callable[[], dict[str, Any]]
EntryResolver = Callable[[], dict[str, Any]]
PrefixResolver = Callable[[Sequence[tuple[int, int]]], dict[str, Any]]


def dependency_graph_identity(
    rows: Sequence[Mapping[str, Any]], *, symbol: str, base_level: str,
    policy: str, rule_version: str, ruleset: str,
    rule_configuration: Mapping[str, Any],
    fixed_classification_head: bool,
    allow_cold_short_pending_initialization: bool,
    emit_completion_frontier: bool,
    honor_completion_selection_prefix: bool,
    requested_selection_prefix: Sequence[tuple[int, int]] | None,
) -> str:
    """Bind a live graph product to every solver input that can change it."""
    from .v26_tail_scope import tail_scope_memo_binding

    scope_binding = tail_scope_memo_binding()
    normalized_prefix = (
        None
        if requested_selection_prefix is None
        else tuple(
            tuple(int(value) for value in edge)
            for edge in requested_selection_prefix
        )
    )
    payload = (
        str(rule_version), str(ruleset), str(symbol), str(base_level).upper(),
        str(policy), dict(rule_configuration),
        bool(fixed_classification_head),
        bool(allow_cold_short_pending_initialization),
        bool(emit_completion_frontier), bool(honor_completion_selection_prefix),
        normalized_prefix,
        scope_binding,
        [dict(row) for row in rows],
    )
    try:
        # A private typed round-trip keeps Python value/container types and
        # mapping order while removing identity/reference-count differences.
        encoded = marshal.dumps(
            marshal.loads(marshal.dumps(payload, 4)), 4,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "upper dependency graph source/scope is not typed-marshalable"
        ) from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _requested_range(child: Mapping[str, Any]) -> tuple[int, int] | None:
    raw_indices = child.get("segment_indices") or child.get("source_segment_indices")
    if raw_indices:
        indices = [int(value) for value in raw_indices]
        return min(indices), max(indices)
    start = child.get("start_seg_idx")
    end = child.get("end_seg_idx")
    if start is None:
        start = child.get("source_start_seg_idx")
    if end is None:
        end = child.get("source_end_seg_idx")
    if start is None or end is None:
        return None
    return int(start), int(end)


def _completion_available_frontier(entry: Mapping[str, Any]) -> int | None:
    raw = entry.get("completion_available_seg_idx")
    if raw is None:
        raw = entry.get("completion_confirming_seg_idx")
    return int(raw) if raw is not None else None


@dataclass
class UpperDependencyGraphProduct:
    """Immutable evidence snapshots plus a one-shot formal continuation."""

    identity: str
    symbol: str
    base_level: str
    actual_read_scope: dict[str, Any]
    selected_edges: tuple[dict[str, Any], ...]
    completed_edges: tuple[dict[str, Any], ...]
    diagnostics: dict[str, Any]
    native_frontier: dict[str, Any]
    _continuation: FormalContinuation = field(repr=False)
    _projection_resolver: ProjectionResolver = field(repr=False)
    _entry_resolver: EntryResolver = field(repr=False)
    _prefix_resolver: PrefixResolver = field(repr=False)
    _coverability_resolver: CoverabilityResolver = field(repr=False)
    _boundary_resolver: ProjectionResolver = field(repr=False)
    _consumed: bool = field(default=False, init=False, repr=False)
    _projection_cache: dict[tuple[int, int], dict[str, Any]] = field(
        default_factory=dict, init=False, repr=False,
    )
    _coverability_cache: dict[tuple[Any, ...], dict[str, Any]] = field(
        default_factory=dict, init=False, repr=False,
    )
    _boundary_cache: dict[tuple[Any, ...], dict[str, Any]] = field(
        default_factory=dict, init=False, repr=False,
    )

    def _evidence_memo_binding(self, resolver: Callable[..., Any]) -> tuple[Any, ...]:
        # The native identity already binds all source, rule, scope and selected
        # prefix inputs.  These memos belong only to this immutable product;
        # never share a receipt with a different resolver or physical scope.
        return (
            self.identity, self.symbol, self.base_level, id(resolver),
            marshal.dumps(self.actual_read_scope, 4),
        )

    def receipt(self) -> dict[str, Any]:
        return {
            "schema_version": "upper_dependency_graph_product_v1",
            "status": "prepared",
            "identity": self.identity,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "actual_read_scope": deepcopy(self.actual_read_scope),
            "selected_edges": deepcopy(list(self.selected_edges)),
            "completed_edge_count": len(self.completed_edges),
            "formal_materialization": "deferred_to_normal_classifier_entry",
            "formal_audit": "not_run_by_graph_preparation",
            "diagnostics": deepcopy(self.diagnostics),
        }

    def query_completion_cut(
        self, *, start_seg_idx: int, end_seg_idx: int | None = None,
        require_projection: bool = False,
    ) -> dict[str, Any]:
        """Return a native selected completion cut without inventing projection."""
        start = int(start_seg_idx)
        end = int(end_seg_idx) if end_seg_idx is not None else None
        matching = [
            edge for edge in self.selected_edges
            if edge.get("is_walk") is True
            and int(edge["start_seg_idx"]) == start
            and (end is None or int(edge["end_seg_idx"]) == end)
        ]
        if len(matching) != 1:
            dependencies = [
                {
                    "kind": "selected_native_completion_cut",
                    "start_seg_idx": start,
                    "end_seg_idx": end,
                }
            ]
            return {
                "status": "needs_dependencies",
                "dependencies": dependencies,
                "reason": (
                    "requested_range_is_not_one_unambiguous_selected_completed_edge"
                ),
                "actual_read_scope": deepcopy(self.actual_read_scope),
            }
        entry = deepcopy(matching[0])
        if not entry.get("completion_confirmation"):
            return {
                "status": "needs_dependencies",
                "dependencies": [{
                    "kind": "native_completion_confirmation",
                    "start_seg_idx": int(entry["start_seg_idx"]),
                    "end_seg_idx": int(entry["end_seg_idx"]),
                }],
                "reason": "selected_walk_has_no_native_completion_confirmation",
                "actual_read_scope": deepcopy(self.actual_read_scope),
            }
        if require_projection:
            return {
                "status": "needs_dependencies",
                "dependencies": [{
                    "kind": "targeted_formal_walk_materialization_and_audit",
                    "start_seg_idx": int(entry["start_seg_idx"]),
                    "end_seg_idx": int(entry["end_seg_idx"]),
                }],
                "reason": "native_graph_does_not_claim_unaudited_formal_projection",
                "actual_read_scope": deepcopy(self.actual_read_scope),
                "native_entry": entry,
            }
        return {
            "status": "resolved",
            "entry": entry,
            "frontier": _completion_available_frontier(entry),
            "actual_read_scope": deepcopy(self.actual_read_scope),
            "evidence": {
                "source_bound": True,
                "native_completion_graph": True,
                "formal_projection_audited": False,
            },
        }

    def close_direct_parent(
        self, child: Mapping[str, Any], frontier: int | Mapping[str, Any] | None,
        *, require_projection: bool = True,
    ) -> dict[str, Any]:
        """Answer the staged callback contract from one selected native edge."""
        requested = _requested_range(child)
        if requested is None:
            return {
                "status": "needs_dependencies",
                "dependencies": [{"kind": "child_source_range"}],
                "reason": "child_has_no_source_bound_segment_range",
                "actual_read_scope": deepcopy(self.actual_read_scope),
            }
        child_start, child_end = requested
        covering = [
            edge for edge in self.selected_edges
            if edge.get("is_walk") is True
            and int(edge["start_seg_idx"]) <= child_start
            and int(edge["end_seg_idx"]) >= child_end
        ]
        if len(covering) != 1:
            return {
                "status": "needs_dependencies",
                "dependencies": [{
                    "kind": "unambiguous_selected_direct_parent",
                    "child_start_seg_idx": child_start,
                    "child_end_seg_idx": child_end,
                }],
                "reason": "native_selected_path_does_not_have_one_covering_parent",
                "actual_read_scope": deepcopy(self.actual_read_scope),
            }
        entry = deepcopy(covering[0])
        raw_frontier = frontier
        if isinstance(raw_frontier, Mapping):
            raw_frontier = (
                raw_frontier.get("seg_idx")
                or raw_frontier.get("end_seg_idx")
                or raw_frontier.get("frontier")
            )
        confirming = _completion_available_frontier(entry)
        if raw_frontier is not None and confirming is not None and int(confirming) > int(raw_frontier):
            return {
                "status": "needs_dependencies",
                "dependencies": [{
                    "kind": "upper_source_through_confirmation_frontier",
                    "required_seg_idx": int(confirming),
                    "available_frontier": int(raw_frontier),
                }],
                "reason": "completion_confirmation_is_beyond_available_frontier",
                "actual_read_scope": deepcopy(self.actual_read_scope),
            }
        if require_projection:
            return self.query_projection(
                start_seg_idx=int(entry["start_seg_idx"]),
                end_seg_idx=int(entry["end_seg_idx"]),
            )
        return self.query_completion_cut(
            start_seg_idx=int(entry["start_seg_idx"]),
            end_seg_idx=int(entry["end_seg_idx"]),
            require_projection=False,
        )

    def query_projection(
        self, *, start_seg_idx: int, end_seg_idx: int,
    ) -> dict[str, Any]:
        """Lazily materialize/audit the requested native walk and project it."""
        native = self.query_completion_cut(
            start_seg_idx=start_seg_idx,
            end_seg_idx=end_seg_idx,
            require_projection=False,
        )
        if native.get("status") != "resolved":
            return native
        target = (int(start_seg_idx), int(end_seg_idx))
        selected_walks = [
            edge for edge in self.selected_edges if edge.get("is_walk") is True
        ]
        target_positions = [
            position for position, edge in enumerate(selected_walks)
            if (
                int(edge["start_seg_idx"]), int(edge["end_seg_idx"])
            ) == target
        ]
        if len(target_positions) != 1:
            return {
                "status": "needs_dependencies",
                "dependencies": [{"kind": "selected_walk_projection_ordinal"}],
                "reason": "requested_walk_has_no_unambiguous_selected_ordinal",
                "actual_read_scope": deepcopy(self.actual_read_scope),
            }
        result = self._projection_cache.get(target)
        if result is None:
            result = self._projection_resolver(*target)
            self._projection_cache[target] = deepcopy(result)
        else:
            result = deepcopy(result)
        if result.get("status") != "resolved":
            return result
        projected = result.get("formal_projection")
        if isinstance(projected, Mapping):
            # Every preceding selected edge is an independently confirmed
            # completed walk.  Its ordinal is a graph fact; materializing those
            # units merely to count them would defeat targeted evidence.
            formal_ordinal = target_positions[0] + 1
            row = dict(projected)
            row["idx"] = formal_ordinal
            row["name"] = (
                str(row.get("name") or "").split(".", 1)[0]
                + f".{formal_ordinal - 1}"
            )
            result["formal_projection"] = row
            result["projection"] = deepcopy(row)
        result["actual_read_scope"] = deepcopy(self.actual_read_scope)
        return result

    def native_projection_evidence(
        self,
        requests: Sequence[tuple[int, int]] | None = None,
    ) -> dict[str, Any]:
        """Return lazily audited native formal projection rows for requests."""
        selected = [
            (int(edge["start_seg_idx"]), int(edge["end_seg_idx"]))
            for edge in self.selected_edges if edge.get("is_walk") is True
        ]
        wanted = list(requests) if requests is not None else selected
        rows: list[dict[str, Any]] = []
        units: list[dict[str, Any]] = []
        unit_keys: set[tuple[str, int, int]] = set()
        receipts: list[dict[str, Any]] = []
        for start, end in wanted:
            result = self.query_projection(
                start_seg_idx=int(start), end_seg_idx=int(end),
            )
            receipts.append(result)
            if result.get("status") != "resolved":
                return {
                    "status": "needs_dependencies",
                    "dependencies": list(result.get("dependencies") or []),
                    "reason": str(result.get("reason") or "projection_unresolved"),
                    "formal_next_segments": rows,
                    "units": units,
                    "receipts": receipts,
                    "actual_read_scope": deepcopy(self.actual_read_scope),
                    "source_binding": {
                        "identity": self.identity,
                        "symbol": self.symbol,
                        "base_level": self.base_level,
                    },
                }
            row = result.get("formal_projection")
            if isinstance(row, Mapping):
                rows.append(dict(row))
            for unit in result.get("dependency_units") or [result.get("unit")]:
                if not isinstance(unit, Mapping):
                    continue
                key = (
                    str(unit.get("unit_type") or ""),
                    int(unit.get("start_seg_idx", -1)),
                    int(unit.get("end_seg_idx", -1)),
                )
                if key in unit_keys:
                    continue
                unit_keys.add(key)
                units.append(deepcopy(dict(unit)))
        return {
            "status": "resolved",
            "formal_next_segments": rows,
            "units": units,
            "receipts": receipts,
            "actual_read_scope": deepcopy(self.actual_read_scope),
            "source_binding": {
                "identity": self.identity,
                "symbol": self.symbol,
                "base_level": self.base_level,
                "actual_read_scope": deepcopy(self.actual_read_scope),
            },
            "audit_scope": "targeted_units_only_full_path_audit_deferred",
        }

    def native_entry_evidence(self) -> dict[str, Any]:
        """Return the source-bound dependency entry for the native path."""
        result = self._entry_resolver()
        result.setdefault("source_binding", {
            "identity": self.identity,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "actual_read_scope": deepcopy(self.actual_read_scope),
        })
        result.setdefault("actual_read_scope", deepcopy(self.actual_read_scope))
        return result

    def coverability_evidence(self) -> dict[str, Any]:
        """Return the native DP/head/tail coverage receipt without full units."""
        key = self._evidence_memo_binding(self._coverability_resolver)
        cached = self._coverability_cache.get(key)
        if cached is not None:
            return deepcopy(cached)
        result = self._coverability_resolver()
        result.setdefault("source_binding", {
            "identity": self.identity,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "actual_read_scope": deepcopy(self.actual_read_scope),
        })
        result.setdefault("actual_read_scope", deepcopy(self.actual_read_scope))
        result.setdefault(
            "audit_scope", "coverage_only_not_independent_full_hard_audit",
        )
        if (
            result.get("status") == "resolved"
            and result.get("coverable") is True
            and not result.get("requires_failure_closure")
            and not result.get("requires_full_failure_closure")
            and not result.get("hard_errors")
        ):
            self._coverability_cache[key] = deepcopy(result)
        return deepcopy(result)

    def query_boundary(self, *, start_seg_idx: int, end_seg_idx: int) -> dict[str, Any]:
        """Independently audit one actual selected native boundary unit."""
        start, end = int(start_seg_idx), int(end_seg_idx)
        key = (*self._evidence_memo_binding(self._boundary_resolver), start, end)
        cached = self._boundary_cache.get(key)
        if cached is not None:
            return deepcopy(cached)
        result = self._boundary_resolver(start, end)
        result.setdefault("source_binding", {
            "identity": self.identity, "symbol": self.symbol, "base_level": self.base_level,
            "actual_read_scope": deepcopy(self.actual_read_scope),
        })
        audit = result.get("audit") or {}
        if (
            result.get("status") == "resolved"
            and audit.get("status") == "pass"
            and not audit.get("blocking_issue_types")
        ):
            self._boundary_cache[key] = deepcopy(result)
        return deepcopy(result)

    def select_prefix_evidence(
        self, prefix: Sequence[tuple[int, int]],
    ) -> dict[str, Any]:
        """Resolve one legal completed prefix on the already prepared graph."""
        result = self._prefix_resolver(tuple(
            (int(start), int(end)) for start, end in prefix
        ))
        result.setdefault("source_binding", {
            "identity": self.identity,
            "symbol": self.symbol,
            "base_level": self.base_level,
            "actual_read_scope": deepcopy(self.actual_read_scope),
        })
        result.setdefault("actual_read_scope", deepcopy(self.actual_read_scope))
        return result

    def consume_continuation(self) -> FormalContinuation:
        if self._consumed:
            raise RuntimeError("upper dependency graph continuation was already consumed")
        self._consumed = True
        return self._continuation


@dataclass
class UpperDependencyGraphStore:
    products: dict[str, UpperDependencyGraphProduct] = field(default_factory=dict)

    def publish(self, product: UpperDependencyGraphProduct) -> None:
        if product.identity in self.products:
            raise RuntimeError("duplicate upper dependency graph identity in request scope")
        self.products[product.identity] = product

    def get(self, identity: str) -> UpperDependencyGraphProduct | None:
        return self.products.get(identity)

    def consume(self, identity: str) -> FormalContinuation | None:
        product = self.products.get(identity)
        if product is None or product._consumed:
            return None
        return product.consume_continuation()


_ACTIVE_STORE: ContextVar[UpperDependencyGraphStore | None] = ContextVar(
    "upper_dependency_graph_store", default=None,
)


@contextmanager
def use_upper_dependency_graph_store() -> Iterator[UpperDependencyGraphStore]:
    store = UpperDependencyGraphStore()
    token = _ACTIVE_STORE.set(store)
    try:
        yield store
    finally:
        _ACTIVE_STORE.reset(token)


def active_upper_dependency_graph_store() -> UpperDependencyGraphStore | None:
    return _ACTIVE_STORE.get()


def publish_upper_dependency_graph(product: UpperDependencyGraphProduct) -> None:
    store = active_upper_dependency_graph_store()
    if store is None:
        raise RuntimeError(
            "prepare_whole_priority_dependency_graph requires "
            "use_upper_dependency_graph_store()"
        )
    store.publish(product)


def consume_upper_dependency_graph(identity: str) -> FormalContinuation | None:
    store = active_upper_dependency_graph_store()
    return None if store is None else store.consume(identity)
