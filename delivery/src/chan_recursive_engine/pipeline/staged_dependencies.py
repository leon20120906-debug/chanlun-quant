"""Source-bound dependency checks performed before a level is committed."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from typing import Any, Iterator, Mapping, Sequence

from .cold_head_evidence import ColdHeadEvidenceProbe
from .deferred_completion_selection import capture_completion_frontier
from .l0_whole_priority import prepare_whole_priority_dependency_graph
from .l1_window_dependencies import use_l1_role_lane
from .local_quality_selection import _revision
from .postfilter_recursive import (
    _completed_prefix, _entry_assessment, _frontier_selected_prefix,
    _quality_frontier_revision, _repair_level,
    _terminal_structural_residual_scope,
    _try_direct_lower_completed_block_refinement,
)
from .staged_window_evidence import UpperEvidence
from .v26_tail_scope import tail_scope_memo_binding


_ACTIVE: ContextVar[StagedDependencies | None] = ContextVar(
    "staged_dependency_checks", default=None,
)


class DependencyClosureRequired(RuntimeError):
    def __init__(self, reason: str, evidence: Mapping[str, Any]) -> None:
        super().__init__(f"staged_dependency_not_closed:{reason}")
        self.evidence = dict(evidence)
        self.failure_context = {
            "dependency_closure_reason": str(reason),
            "dependency_evidence": deepcopy(self.evidence),
        }


class StagedDependencies(UpperEvidence):
    def __init__(self, *, symbol: str, emit, max_level: int) -> None:
        super().__init__(symbol=symbol, emit=emit)
        self.max_level = max_level
        self.head_probe = ColdHeadEvidenceProbe()
        self.current_products: dict[str, Any] = {}
        self.product_rows: dict[str, list[dict[str, Any]]] = {}
        self.current_rows: dict[str, list[dict[str, Any]]] = {}
        self.coverage: dict[tuple[str, str], dict[str, Any]] = {}
        self.hard_recoveries: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.native_cold_certificate: dict[str, Any] | None = None
        self.candidate_cold_checks: dict[tuple[int, str], dict[str, Any]] = {}
        self.read_receipts: list[dict[str, Any]] = []
        self.finalized: set[str] = set()
        self._graph_comparison = None

    def _exact_upper(self):
        if self._graph_comparison is None:
            from .staged_upper_comparison import StagedUpperComparison
            self._graph_comparison = StagedUpperComparison(
                symbol=self.symbol, emit=self.emit, prepare_graph=self._prepare,
                max_level=self.max_level,
            )
        return self._graph_comparison

    def trace_owner(self, number, lower, first, last):
        if number + 1 >= self.max_level:
            return {"status": "absent", "reason": "no_requested_upper_execution_level"}
        cold, _, _ = tail_scope_memo_binding()
        if not cold and self.max_level == 4:
            local = super().trace_owner(number, lower, first, last)
            if local.get("status") in {"bound", "absent"}:
                return local
        return self._exact_upper().trace_owner(number, lower, first, last)

    def compare(self, level_number, before_entry, after_entry, edit_roots, read_roots):
        if level_number + 1 >= self.max_level:
            return {"status": "proved", "eligible": True, "improvements": [], "rejection_reasons": []}
        cold, _, _ = tail_scope_memo_binding()
        if not cold and self.max_level == 4:
            local = super().compare(level_number, before_entry, after_entry, edit_roots, read_roots)
            if local.get("status") in {"proved", "veto"}:
                return local
        return self._exact_upper().compare(level_number, before_entry, after_entry, edit_roots, read_roots)

    def _prepare(self, rows, level: str, question: str):
        from .staged_finalization import active_staged_phase, staged_phase

        phase = active_staged_phase()
        owner = str((phase or {}).get("level") or level)
        with staged_phase("dependency", owner, bounded_input_count=len(rows)):
            product = prepare_whole_priority_dependency_graph(
                rows, symbol=self.symbol, base_level=level,
            )
        self.product_rows[product.identity] = [dict(row) for row in rows]
        receipt = {
            "question": question, "level": level, "identity": product.identity,
            "actual_read_scope": deepcopy(product.actual_read_scope),
            "formal_classifier_called": False,
        }
        self.read_receipts.append(receipt)
        self.emit({"event": "dependency_graph_read", **receipt})
        return product

    def prepare_current(self, rows, level: str) -> None:
        if level in self.finalized:
            raise RuntimeError(f"staged_finalized_level_reentered:{level}")
        product = self._prepare(rows, level, "current_level_graph")
        self.current_products[level] = product
        self.current_rows[level] = [dict(row) for row in rows]

    def _frontier(self, product, entry, captured=None):
        rows = self.product_rows[product.identity]
        if captured:
            frontier = dict(captured)
        elif entry.get("_completion_frontier"):
            frontier = deepcopy(entry["_completion_frontier"])
        elif product.native_frontier:
            frontier = deepcopy(product.native_frontier)
            if _frontier_selected_prefix(frontier) != _completed_prefix(entry):
                raise DependencyClosureRequired("selected_frontier_requires_bound_path", {"level": product.base_level})
        else:
            raise DependencyClosureRequired("native_frontier_missing", {"level": product.base_level})
        prefix = _completed_prefix(entry)
        if _frontier_selected_prefix(frontier) != prefix:
            raise DependencyClosureRequired("frontier_selected_path_mismatch", {
                "level": product.base_level, "expected_prefix": prefix,
            })
        return {
            "status": "bound", "level": product.base_level,
            "input_revision": _quality_frontier_revision(rows),
            "selected_prefix": [list(edge) for edge in prefix],
            "frontier": frontier,
        }

    def _entry_evidence(self, product, *, prefix=None, reason: str):
        captured = {}
        with capture_completion_frontier(product.base_level, captured):
            evidence = (
                product.native_entry_evidence()
                if prefix is None else product.select_prefix_evidence(prefix)
            )
        entry = evidence.get("entry")
        if not isinstance(entry, Mapping):
            if prefix is not None and str(evidence.get("reason") or "").startswith("deferred_completion_selection_rejected:"):
                return {**evidence, "status": "rejected"}
            raise DependencyClosureRequired(reason, evidence)
        result = dict(evidence)
        result["entry"] = entry
        try:
            result["bound_frontier"] = self._frontier(
                product, entry, captured or entry.get("_completion_frontier")
            )
            result["frontier"] = result["bound_frontier"]["frontier"]
        except DependencyClosureRequired as frontier_exc:
            if evidence.get("status") == "failed" and reason in {
                "V51_parent_comparison",
                "precommit_direct_lower_refinement",
                "same_level_hard_failure_alternative",
                "upper_same_level_hard_repair",
            }:
                return {
                    **evidence,
                    "status": "rejected",
                    "reason": f"{evidence.get('reason') or 'failed_entry'}:{frontier_exc}",
                }
            raise
        self.read_receipts.append({
            "question": reason, "level": product.base_level,
            "identity": product.identity,
            "materialization_scope": "full_failure_closure",
            "actual_read_scope": deepcopy(product.actual_read_scope),
            "formal_classifier_called": False,
        })
        return result

    def repair_callbacks(self, rows, level: str, native_entry, frontier=None):
        product = self.current_products.get(level)
        if product is None or self.current_rows.get(level) != list(rows):
            return {}
        bound = self._frontier(product, native_entry, frontier)

        def materialize(**request):
            if request["phase"] in {"source_rebuild", "frontier_capture"}:
                return {"status": "resolved", "entry": native_entry,
                        "bound_frontier": bound, "frontier": bound["frontier"]}
            return self._entry_evidence(
                product, prefix=request["selection_prefix"],
                reason="same_level_hard_failure_alternative",
            )

        return {"bound_native_frontier": bound, "materialize_candidate": materialize}

    def bind_selected_frontier(self, rows, level, entry, captured=None):
        product = self.current_products.get(level)
        if product is None:
            raise DependencyClosureRequired("current_graph_missing", {"level": level})
        if captured and _frontier_selected_prefix(captured) != _completed_prefix(entry):
            captured = None
        return self._frontier(product, entry, captured)

    def _transient_reselection_evidence(self, rows, level, *, prefix=None, product=None):
        """Keep only one new-phase trial's graphs/receipts alive at a time.

        The selected result carries its real read receipts back to the owner.
        Rejected trial graph products are not published into the full request
        store.  No qualification, source scope or evidence resolver changes.
        """
        from .upper_dependency_graph import use_upper_dependency_graph_store

        with use_upper_dependency_graph_store():
            trial = StagedDependencies(symbol=self.symbol, emit=lambda event: None, max_level=self.max_level)
            if product is None:
                product = trial._prepare(rows, level, "V51_parent_comparison")
            else:
                trial.product_rows[product.identity] = [dict(row) for row in rows]
            evidence = trial._entry_evidence(
                product, prefix=prefix,
                reason="precommit_direct_lower_refinement" if prefix is not None else "V51_parent_comparison",
            )
            evidence["transient_read_receipts"] = deepcopy(trial.read_receipts)
            return evidence

    def _close_failure(self, child, child_product, parent_product):
        parent_evidence = self._entry_evidence(
            parent_product, reason="upper_hard_failure_diagnostics",
        )
        parent = parent_evidence["entry"]
        assessment = _entry_assessment(parent)
        if assessment["hard_clean"]:
            return child, child_product, {"status": "clean", "entry": parent}
        parent_rows = self.product_rows[parent_product.identity]

        def parent_materialize(**request):
            if request["phase"] in {"source_rebuild", "frontier_capture"}:
                return {"status": "resolved", "entry": parent,
                        "bound_frontier": parent_evidence["bound_frontier"],
                        "frontier": parent_evidence["frontier"]}
            return self._entry_evidence(
                parent_product, prefix=request["selection_prefix"],
                reason="upper_same_level_hard_repair",
            )

        repaired, repair = _repair_level(
            parent_rows, native_entry=parent, native_assessment=assessment,
            symbol=self.symbol, level_name=parent_product.base_level,
            bound_native_frontier=parent_evidence["bound_frontier"],
            materialize_candidate=parent_materialize,
        )
        if repaired is not None:
            return child, child_product, {"status": "clean", "entry": repaired, "repair": repair}
        if repair.get("status") == "needs_dependencies":
            raise DependencyClosureRequired("upper_same_level_repair", repair)
        residual_scope = repair.get("rebuilt_terminal_structural_residual_scope") or {}
        normal_allowed = bool(
            repair.get("reason") == "no_current_graph_local_alternative_repairs_hard_failure"
            and (repair.get("rebuilt_scope_plan") or {}).get("all_failures_searchable") is True
        )
        residual_allowed = bool(
            repair.get("reason") == "unsupported_scope_blocked"
            and residual_scope.get("eligible") is True
        )
        if not (normal_allowed or residual_allowed):
            raise DependencyClosureRequired("original_V51_trigger_not_authorized", repair)

        child_rows = self.product_rows[child_product.identity]
        child_bound = self._frontier(child_product, child)

        def materialize_child(**request):
            from .recursive_residual_reselection import residual_reselection_probe_active
            if residual_reselection_probe_active():
                return self._transient_reselection_evidence(
                    request["rows"], request["level_name"], prefix=request["selection_prefix"], product=child_product,
                )
            return self._entry_evidence(
                child_product, prefix=request["selection_prefix"],
                reason="precommit_direct_lower_refinement",
            )

        def query_parent(**request):
            from .recursive_residual_reselection import residual_reselection_probe_active
            if residual_reselection_probe_active():
                return self._transient_reselection_evidence(request["rows"], request["level_name"])
            product = self._prepare(
                request["rows"], request["level_name"], "V51_parent_comparison",
            )
            return self._entry_evidence(product, reason="V51_parent_comparison")

        recovery, evidence = _try_direct_lower_completed_block_refinement(
            child_rows, child=child, parent=parent, symbol=self.symbol,
            parent_residual_scope=residual_scope if residual_allowed else None,
            bound_child_frontier=child_bound,
            materialize_child=materialize_child, query_parent=query_parent,
        )
        if recovery is None:
            raise DependencyClosureRequired("V51_parent_not_repaired", evidence)
        closure = {
            "status": "repaired", "entry": recovery["parent"],
            "child_frontier": recovery["child_frontier"], "repair": evidence,
        }
        if (evidence.get("region_reselection") or {}).get("selected") is True:
            # Only the chosen new-phase trial enters the durable request's
            # dependency ledger.  Its actual projection must be rebound if
            # this closure is used to inspect still higher execution levels.
            self.read_receipts.extend(deepcopy(recovery.get("dependency_read_receipts") or []))
            closure["parent_source_rebind_required"] = True
        return recovery["child"], child_product, closure

    @staticmethod
    def _replace_current(result, entry, bound, repair):
        number = len(result["levels"]) - 1
        result["levels"][number] = entry
        assessment = _entry_assessment(entry)
        result["level_reports"][number]["postfilter"] = assessment
        result["level_reports"][number]["direct_lower_completed_block_refinement"] = repair
        formal = [dict(row) for row in entry.get("formal_next_segments") or []]
        result["formal_outputs"][number].update(
            eligible=assessment["hard_clean"], segments=formal, segment_count=len(formal),
        )
        result["pending_diagnostics"][number]["units"] = [
            deepcopy(unit) for unit in entry["payload"]["final_units"]
            if unit.get("unit_type") == "boundary_pending"
        ]
        result.setdefault("_quality_frontiers", {})[entry["level"]] = bound
        return result

    def close_direct_parent(self, result, number: int):
        if number + 1 >= self.max_level:
            return result
        child = result["levels"][number]
        rows = list(child.get("formal_next_segments") or [])
        if not rows:
            return result
        level = f"L{number + 1}"
        key = level, _revision(rows)
        if self.coverage.get(key, {}).get("coverable") is True:
            return result
        parent_product = self._prepare(rows, level, "direct_parent_coverability")
        cover = parent_product.coverability_evidence()
        self.coverage[key] = cover
        self.emit({"event": "parent_coverability", "level": level,
                   "coverable": cover.get("coverable"),
                   "actual_read_scope": cover.get("actual_read_scope")})
        if cover.get("requires_failure_closure") is not True:
            return result
        child_product = self.current_products[child["level"]]
        corrected, _, repair = self._close_failure(child, child_product, parent_product)
        if corrected == child:
            return result
        bound = self._frontier(child_product, corrected, repair.get("child_frontier"))
        return self._replace_current(result, corrected, bound, repair)

    def _projection_geometry(self, product):
        from .native_cold_projection import build_native_cold_projection_from_product

        projection = build_native_cold_projection_from_product(
            product, source_rows=self.product_rows[product.identity],
        )
        if projection.get("status") != "resolved":
            raise DependencyClosureRequired("native_projection_geometry", projection)
        self.read_receipts.append({
            "question": "native_projection_geometry", "level": product.base_level,
            "identity": product.identity,
            "actual_read_scope": deepcopy(product.actual_read_scope),
            "materialization_scope": projection.get("materialization_scope"),
            "formal_classifier_called": False,
        })
        return list(projection["projection_rows"])

    def _future_cold_short(self, result, number: int):
        cold, _, _ = tail_scope_memo_binding()
        if not cold:
            return {"status": "proved", "cold_short": False, "reason": "not_cold_initialization"}
        current = result["levels"][number]
        own_short = ((current.get("payload") or {}).get("whole_priority_diagnostics") or {}).get("cold_short_pending_initialization") or {}
        if own_short.get("activated") is True:
            return {"status": "proved", "cold_short": True, "cold_short_levels": [current["level"]], "checks": []}
        rows = list(result["levels"][number].get("formal_next_segments") or [])
        checks = []
        child_product = self.current_products[current["level"]]
        child = current
        for upper_number in range(number + 1, self.max_level):
            if not rows:
                break
            level = f"L{upper_number}"
            with use_l1_role_lane(level, "classifier"):
                facts = self.head_probe.evaluate(
                    rows, base_level=level, endpoint_policy="legacy_compatible",
                    fixed_classification_head=False, cold_full_initialization=True,
                )
            checks.append(facts)
            if facts.get("activated") is True:
                return {
                    "status": "proved", "cold_short": True,
                    "cold_short_levels": [level], "checks": checks,
                }
            product = self._prepare(rows, level, "native_projection_closure_for_cold_veto")
            cover = product.coverability_evidence()
            self.coverage[(level, _revision(rows))] = cover
            if cover.get("requires_failure_closure") is True:
                if child is None:
                    child = self._entry_evidence(child_product, reason="cold_hard_failure_child_closure")["entry"]
                actual_parent_rows = list(child.get("formal_next_segments") or [])
                if actual_parent_rows != rows:
                    # V51 requires the actual projection identities. Geometry
                    # previews are never allowed to authorize a source repair.
                    rows = actual_parent_rows
                    product = self._prepare(rows, level, "cold_hard_failure_actual_projection_binding")
                corrected, _, closure = self._close_failure(child, child_product, product)
                if closure.get("parent_source_rebind_required") is True:
                    product = self._prepare(
                        list(corrected.get("formal_next_segments") or []), level,
                        "V51_selected_completed_region_parent_binding",
                    )
                if corrected != child:
                    lower = child_product.base_level
                    lower_rows = self.product_rows[child_product.identity]
                    self.hard_recoveries[(lower, _revision(lower_rows), "native")] = {
                        "entry": corrected, "frontier": closure.get("child_frontier"), "repair": closure,
                    }
                    if lower == current["level"]:
                        bound = self._frontier(child_product, corrected, closure.get("child_frontier"))
                        self._replace_current(result, corrected, bound, closure)
                child = closure["entry"]
                rows = list(child.get("formal_next_segments") or [])
            else:
                rows = self._projection_geometry(product)
                child = None
            child_product = product
        return {"status": "proved", "cold_short": False, "checks": checks}

    def prove_native_cold_short(self, result, number: int):
        if self.native_cold_certificate is not None:
            return self.native_cold_certificate
        self.native_cold_certificate = self._future_cold_short(result, number)
        return self.native_cold_certificate

    def candidate_cold_short(self, result, number: int):
        key = number, _revision(result["levels"][number].get("formal_next_segments") or [])
        if key not in self.candidate_cold_checks:
            self.candidate_cold_checks[key] = self._future_cold_short(result, number)
        return deepcopy(self.candidate_cold_checks[key])

    def apply_anticipated_repair(self, result, number: int):
        level = f"L{number}"
        rows = self.current_rows[level]
        recovery = self.hard_recoveries.get((level, _revision(rows), "native"))
        if recovery is None:
            return result
        entry = recovery["entry"]
        bound = self._frontier(self.current_products[level], entry, recovery.get("frontier"))
        return self._replace_current(result, entry, bound, recovery["repair"])

    def record_accepted_upper(self, number: int, before, after, evidence):
        if evidence.get("eligible") is not True or evidence.get("status") != "proved":
            return
        level = f"L{number + 1}"
        before_key = level, _revision(list(before.get("formal_next_segments") or []))
        if self.coverage.get(before_key, {}).get("coverable") is True:
            after_key = level, _revision(list(after.get("formal_next_segments") or []))
            self.coverage[after_key] = {
                "coverable": True, "source": "passing_affected_upper_evidence",
                "source_before": before_key[1], "source_after": after_key[1],
                "dependency_evidence": deepcopy(evidence),
            }

    def snapshot(self):
        return {
            **super().snapshot(),
            "dependency_reads": deepcopy(self.read_receipts),
            "native_cold_certificate": deepcopy(self.native_cold_certificate),
            "exact_upper_comparison": self._graph_comparison.snapshot() if self._graph_comparison is not None else {},
            "finalized_levels": sorted(self.finalized),
        }


def active_staged_dependencies() -> StagedDependencies | None:
    return _ACTIVE.get()


@contextmanager
def use_staged_dependencies(*, symbol: str, emit, max_level: int) -> Iterator[StagedDependencies]:
    owner = StagedDependencies(symbol=symbol, emit=emit, max_level=max_level)
    token = _ACTIVE.set(owner)
    try:
        yield owner
    finally:
        _ACTIVE.reset(token)
