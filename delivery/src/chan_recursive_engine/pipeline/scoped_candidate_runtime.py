"""Request-scoped reuse for the existing bounded candidate selection flow."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from typing import Any, Iterator, Mapping, Sequence

from .classifier_candidate_graph_cache import (
    classifier_candidate_graph_cache_snapshot,
    use_classifier_candidate_graph_cache,
    use_v54_dynamic_head_graph_cache,
)
from .final_walk_audit import (
    independent_audit_cache_work,
    use_independent_audit_replay_cache,
)
from .joint_endpoint_selection import joint_cold_full_selection_allowed
from .l0_whole_priority import selected_endpoint_policy, selected_l0_ruleset
from .l1_completion_suffix import use_l1_completion_suffix
from .l1_raw_suffix import use_raw_prefix_checkpoints
from .l1_window_dependencies import use_l1_window_dependencies
from .postfilter_level_memo import use_postfilter_level_memo
from .prepared_level_replay import use_prepared_level_replay
from .seeded_candidate_rebuild import use_seeded_candidate_rebuild
from .selection_suffix import use_selection_suffix
from .upper_source_replay import use_upper_source_replay
from .v26_tail_scope import tail_scope_memo_binding
from .upper_dependency_graph import use_upper_dependency_graph_store


@contextmanager
def use_scoped_candidate_runtime(
    rows: Sequence[Mapping[str, Any]],
    *,
    symbol: str,
    max_level: int,
    explicit_input: bool,
) -> Iterator[dict[str, Any]]:
    """Share audited computations without changing proposal order or budgets."""
    enabled = bool(
        explicit_input
        and selected_l0_ruleset() == "ver9"
        and selected_endpoint_policy() == "legacy_compatible"
        and joint_cold_full_selection_allowed(rows, "L0")
    )
    receipt: dict[str, Any] = {
        "policy": "problem_window_candidate_rebuild_v1",
        "active": enabled,
        "symbol": str(symbol),
        "selection_order": "finalize_current_level_before_next_native_level" if enabled else "native_compatibility",
        "budget_scope": "single_symbol_request",
    }
    if not enabled:
        yield receipt
        return

    levels = tuple(f"L{number}" for number in range(max_level))
    _, _, plan = tail_scope_memo_binding()
    authorization = None
    if plan is not None and plan.get("rule_change_rebaseline") is True:
        authorization = (
            str(plan["scope_revision"]),
            str(plan["baseline_manifest_revision"]),
            str(plan["baseline_algorithm_revision"]),
        )

    with ExitStack() as stack:
        stack.enter_context(use_upper_dependency_graph_store())
        binding = f"{symbol}:{(plan or {}).get('scope_revision', 'cold')}"
        if classifier_candidate_graph_cache_snapshot().get("active") is not True:
            stack.enter_context(use_classifier_candidate_graph_cache(
                binding=binding,
                metadata={"symbol": str(symbol), "scope_revision": (plan or {}).get("scope_revision")},
                verified_full_rebaseline=authorization is not None,
            ))
        if not independent_audit_cache_work():
            stack.enter_context(use_independent_audit_replay_cache(
                binding=binding,
                verified_full_rebaseline=authorization,
                share_level_preparation=True,
            ))
        prepared = stack.enter_context(use_prepared_level_replay(levels=levels))
        stack.enter_context(use_l1_completion_suffix())
        stack.enter_context(use_selection_suffix())
        stack.enter_context(use_raw_prefix_checkpoints())
        dependencies = stack.enter_context(use_l1_window_dependencies(
            upper_levels=tuple(level for level in levels if level in {"L2", "L3"}),
        ))
        stack.enter_context(use_upper_source_replay())
        seeded = stack.enter_context(use_seeded_candidate_rebuild())
        memo = stack.enter_context(use_postfilter_level_memo())
        stack.enter_context(use_v54_dynamic_head_graph_cache())
        try:
            yield receipt
        finally:
            receipt.update(
                prepared_levels=prepared.snapshot(),
                dependency_reuse=dependencies.snapshot(),
                seeded_rebuild=seeded.snapshot(),
                exact_input_reuse=memo.snapshot(),
                independent_audit_work=independent_audit_cache_work(),
            )
