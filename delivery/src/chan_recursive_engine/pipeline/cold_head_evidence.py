"""Pure V52 cold-short head evidence without partition materialization.

This module deliberately stops after the authoritative raw candidate graph and
the original V52 cold-short fact builder.  It does not run completion DP, select
a whole/core partition, recurse to another level, or materialize formal output.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from .l0_rule_policy import resolve_endpoint_rule_profile
from .l0_third_bsp import L0ThirdBspContext
from .l0_whole_priority import (
    RULE_VERSION,
    _cold_short_pending_initialization_facts,
    _new_v28_endpoint_proof_cache,
    build_candidates,
    normalize_source,
    same_level_geometry_rows,
    selected_l0_ruleset,
)
from .v26_tail_scope import resolve_tail_scope, use_cold_full_initialization


SCHEMA_VERSION = "chan.cold_head_evidence.v1"


def _json_value(value: Any) -> Any:
    """Return a stable JSON value while retaining every source field."""
    if isinstance(value, Mapping):
        return {
            str(key): _json_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return {"__float__": repr(value)}
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return {
        "__type__": f"{type(value).__module__}.{type(value).__qualname__}",
        "__value__": str(value),
    }


def _revision(value: Any) -> str:
    encoded = json.dumps(
        _json_value(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _copy_candidates(
    candidates: Mapping[int, Sequence[Mapping[str, Any]]],
) -> dict[int, tuple[dict[str, Any], ...]]:
    return {
        int(start): tuple(dict(candidate) for candidate in options)
        for start, options in candidates.items()
    }


@dataclass(frozen=True)
class BoundRawCandidateGraph:
    """A raw graph bound to one complete source/rule/scope identity."""

    binding_key: str
    candidates: Mapping[int, Sequence[Mapping[str, Any]]]
    diagnostics: Mapping[str, Any]
    graph_revision: str
    build_receipt: Mapping[str, Any]


@dataclass(frozen=True)
class _ProbeContext:
    source_rows: tuple[dict[str, Any], ...]
    rows: tuple[dict[str, Any], ...]
    confirmed_domain: tuple[dict[str, Any], ...]
    physical_domain: tuple[dict[str, Any], ...]
    tail_scope: Mapping[str, Any] | None
    base_level: str
    endpoint_policy: str
    fixed_classification_head: bool
    cold_full_initialization: bool
    binding_key: str
    source_rows_revision: str
    rows_revision: str
    confirmed_domain_revision: str
    physical_domain_revision: str
    scope_revision: str


class ColdHeadEvidenceProbe:
    """Per-instance V52 evidence and graph caches.

    Cache identities contain the complete rows, selected rules, endpoint
    policy, fixed-head flag and resolved scope.  A graph from another instance
    may be supplied only through :class:`BoundRawCandidateGraph` and only when
    its full binding and graph revisions still match.
    """

    def __init__(self) -> None:
        self._graph_cache: dict[str, BoundRawCandidateGraph] = {}
        self._evidence_cache: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _copy_source(rows: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            raise TypeError("rows must be a sequence of source mappings")
        copied: list[dict[str, Any]] = []
        for position, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise TypeError(f"rows[{position}] must be a mapping")
            copied.append(dict(row))
        return tuple(copied)

    def _prepare_context(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        base_level: str,
        endpoint_policy: str,
        fixed_classification_head: bool,
        cold_full_initialization: bool,
    ) -> _ProbeContext:
        if not base_level:
            raise ValueError("base_level is required for cold-head evidence")
        level = str(base_level).upper()
        if level not in {"L0", "L1", "L2", "L3"}:
            raise ValueError("base_level must be one of L0, L1, L2 or L3")
        if endpoint_policy not in {"legacy_compatible", "strict"}:
            raise ValueError("endpoint_policy must be legacy_compatible or strict")
        if type(fixed_classification_head) is not bool:
            raise TypeError("fixed_classification_head must be an explicit bool")
        if type(cold_full_initialization) is not bool:
            raise TypeError("cold_full_initialization must be an explicit bool")

        # Match classify_l0_whole_priority exactly.  The caller may supply raw
        # formal_next_segments or already-normalized payload.segments; both go
        # through the same idempotent validation/envelope path.  Retain the raw
        # input separately so a graph cannot be reused across distinct source
        # receipts which happen to normalize to the same geometry.
        source_rows = self._copy_source(rows)
        normalized_rows = tuple(same_level_geometry_rows(
            normalize_source(source_rows),
            base_level=level,
            endpoint_policy=endpoint_policy,
        ))
        with use_cold_full_initialization(enabled=cold_full_initialization):
            tail_scope = resolve_tail_scope(normalized_rows, level)

        left = 0
        while (
            left < len(normalized_rows)
            and normalized_rows[left].get("is_sure") is False
        ):
            left += 1
        right = len(normalized_rows)
        while (
            right > left
            and normalized_rows[right - 1].get("is_sure") is False
        ):
            right -= 1
        confirmed_domain = normalized_rows[left:right]
        physical_domain = normalized_rows[left:]
        rules = {
            "rule_version": RULE_VERSION,
            "ruleset": selected_l0_ruleset(),
            "endpoint_policy": endpoint_policy,
            "base_level": level,
            "fixed_classification_head": fixed_classification_head,
            "cold_full_initialization": cold_full_initialization,
            "candidate_builder": "l0_whole_priority.build_candidates",
            "normalization": "normalize_source_then_same_level_geometry_rows",
            "third_bsp_gate": True,
            "reverse_origin_gate": True,
        }
        scope_copy = deepcopy(tail_scope) if tail_scope is not None else None
        binding_payload = {
            "source_rows": source_rows,
            "normalized_rows": normalized_rows,
            "rules": rules,
            "tail_scope": scope_copy,
        }
        return _ProbeContext(
            source_rows=source_rows,
            rows=normalized_rows,
            confirmed_domain=confirmed_domain,
            physical_domain=physical_domain,
            tail_scope=scope_copy,
            base_level=level,
            endpoint_policy=endpoint_policy,
            fixed_classification_head=fixed_classification_head,
            cold_full_initialization=cold_full_initialization,
            binding_key=_revision(binding_payload),
            source_rows_revision=_revision(source_rows),
            rows_revision=_revision(normalized_rows),
            confirmed_domain_revision=_revision(confirmed_domain),
            physical_domain_revision=_revision(physical_domain),
            scope_revision=_revision(scope_copy),
        )

    def _build_graph(self, context: _ProbeContext) -> BoundRawCandidateGraph:
        cached = self._graph_cache.get(context.binding_key)
        if cached is not None:
            return cached

        profile = resolve_endpoint_rule_profile(context.endpoint_policy)
        by_idx = {int(row["idx"]): row for row in context.rows}
        third_bsp_context = L0ThirdBspContext(
            context.rows,
            protect_origin_prefix=profile.protect_origin_prefix,
        )
        proof_cache = _new_v28_endpoint_proof_cache(
            context.rows,
            third_bsp_context=third_bsp_context,
            segment_by_idx=by_idx,
        )
        raw_candidates, diagnostics = build_candidates(
            context.confirmed_domain,
            endpoint_policy=context.endpoint_policy,
            third_bsp_context=third_bsp_context,
            apply_third_bsp_gate=True,
            _apply_reverse_origin_gate=True,
            _segment_by_idx=by_idx,
            _v28_proof_cache=proof_cache,
        )
        candidates = _copy_candidates(raw_candidates)
        graph_revision = _revision(candidates)
        receipt = {
            "builder": "chan_recursive_engine.pipeline.l0_whole_priority.build_candidates",
            "normalization": "normalize_source_then_same_level_geometry_rows",
            "source_rows_revision": context.source_rows_revision,
            "rows_revision": context.rows_revision,
            "confirmed_domain_revision": context.confirmed_domain_revision,
            "binding_key": context.binding_key,
            "full_source_third_bsp_context": True,
            "apply_third_bsp_gate": True,
            "apply_reverse_origin_gate": True,
            "candidate_start_offsets": sorted(candidates),
            "candidate_count": sum(len(options) for options in candidates.values()),
            "completion_dp_run": False,
            "formal_upper_materialized": False,
        }
        graph = BoundRawCandidateGraph(
            binding_key=context.binding_key,
            candidates=candidates,
            diagnostics=deepcopy(diagnostics),
            graph_revision=graph_revision,
            build_receipt=receipt,
        )
        self._graph_cache[context.binding_key] = graph
        return graph

    def build_raw_candidate_graph(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        base_level: str,
        endpoint_policy: str,
        fixed_classification_head: bool,
        cold_full_initialization: bool,
    ) -> BoundRawCandidateGraph:
        """Build or reuse the fully gated graph, without evaluating a partition."""
        context = self._prepare_context(
            rows,
            base_level=base_level,
            endpoint_policy=endpoint_policy,
            fixed_classification_head=fixed_classification_head,
            cold_full_initialization=cold_full_initialization,
        )
        return self._build_graph(context)

    def evaluate(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        base_level: str,
        endpoint_policy: str,
        fixed_classification_head: bool,
        cold_full_initialization: bool,
        raw_candidate_graph: BoundRawCandidateGraph | None = None,
    ) -> dict[str, Any]:
        """Return exact V52 activation facts plus a source-bound receipt."""
        context = self._prepare_context(
            rows,
            base_level=base_level,
            endpoint_policy=endpoint_policy,
            fixed_classification_head=fixed_classification_head,
            cold_full_initialization=cold_full_initialization,
        )
        graph_origin = "provided_bound_graph"
        graph = raw_candidate_graph
        if graph is None:
            graph_origin = (
                "instance_graph_cache"
                if context.binding_key in self._graph_cache
                else "built_for_probe"
            )
            graph = self._build_graph(context)
        if not isinstance(graph, BoundRawCandidateGraph):
            raise TypeError("raw_candidate_graph must be a BoundRawCandidateGraph")
        if graph.binding_key != context.binding_key:
            raise ValueError("raw candidate graph is bound to different rows, rules or scope")
        if graph.graph_revision != _revision(graph.candidates):
            raise ValueError("raw candidate graph changed after it was bound")

        evidence_cache_key = _revision({
            "source_rule_scope_binding": context.binding_key,
            "raw_candidate_graph_revision": graph.graph_revision,
        })
        cached = self._evidence_cache.get(evidence_cache_key)
        if cached is not None:
            result = deepcopy(cached)
            result["source_binding_receipt"]["evidence_cache_hit"] = True
            result["source_binding_receipt"]["raw_candidate_graph_origin"] = graph_origin
            return result

        facts = _cold_short_pending_initialization_facts(
            context.confirmed_domain,
            context.physical_domain,
            graph.candidates,
            tail_scope=context.tail_scope,
            fixed_classification_head=context.fixed_classification_head,
            endpoint_policy=context.endpoint_policy,
        )
        candidate_starts = sorted(int(start) for start in graph.candidates)
        result = {
            "schema_version": SCHEMA_VERSION,
            "activated": facts.get("activated") is True,
            "cold_short_pending_initialization": deepcopy(facts),
            "source_binding_receipt": {
                "binding_key": context.binding_key,
                "evidence_cache_key": evidence_cache_key,
                "source_rows_revision": context.source_rows_revision,
                "rows_revision": context.rows_revision,
                "confirmed_domain_revision": context.confirmed_domain_revision,
                "physical_domain_revision": context.physical_domain_revision,
                "tail_scope_revision": context.scope_revision,
                "raw_candidate_graph_revision": graph.graph_revision,
                "raw_candidate_graph_origin": graph_origin,
                "evidence_cache_hit": False,
                "rule_version": RULE_VERSION,
                "ruleset": selected_l0_ruleset(),
                "base_level": context.base_level,
                "endpoint_policy": context.endpoint_policy,
                "fixed_classification_head": context.fixed_classification_head,
                "cold_full_initialization": context.cold_full_initialization,
                "normalization": "normalize_source_then_same_level_geometry_rows",
                "input_source_count": len(context.source_rows),
                "complete_source_segment_indices": [
                    int(row["idx"]) for row in context.rows
                ],
                "confirmed_domain_segment_indices": [
                    int(row["idx"]) for row in context.confirmed_domain
                ],
                "complete_physical_domain_segment_indices": [
                    int(row["idx"]) for row in context.physical_domain
                ],
                "candidate_head_offsets_inspected": candidate_starts,
                "candidate_head_scan_basis": "all_fully_gated_raw_candidate_starts",
                "candidate_count": sum(
                    len(options) for options in graph.candidates.values()
                ),
                "full_source_third_bsp_context": True,
                "apply_third_bsp_gate": True,
                "apply_reverse_origin_gate": True,
                "completion_dp_run": False,
                "whole_core_recursive_classifier_run": False,
                "formal_upper_materialized": False,
            },
        }
        self._evidence_cache[evidence_cache_key] = deepcopy(result)
        return result


def evaluate_cold_head_evidence(
    rows: Sequence[Mapping[str, Any]],
    *,
    base_level: str,
    endpoint_policy: str,
    fixed_classification_head: bool,
    cold_full_initialization: bool,
    raw_candidate_graph: BoundRawCandidateGraph | None = None,
) -> dict[str, Any]:
    """One-shot convenience wrapper; use a probe instance for cache reuse."""
    return ColdHeadEvidenceProbe().evaluate(
        rows,
        base_level=base_level,
        endpoint_policy=endpoint_policy,
        fixed_classification_head=fixed_classification_head,
        cold_full_initialization=cold_full_initialization,
        raw_candidate_graph=raw_candidate_graph,
    )


__all__ = [
    "BoundRawCandidateGraph",
    "ColdHeadEvidenceProbe",
    "evaluate_cold_head_evidence",
]
