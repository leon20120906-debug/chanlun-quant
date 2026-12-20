"""Production V53 R2-incumbent plus bounded R3-scoped composition.

The selector keeps the accepted search order: build one global R2 incumbent,
run at most two independently ranked R3 repairs against that same incumbent,
then compare the legal candidates with the original objective.  It never feeds
old cuts, archived states, target coordinates, or external quality floors into
either search stage.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Mapping, Sequence

from . import joint_endpoint_incumbent as r2_module
from . import joint_endpoint_selection as c_selector_module
from .l0_whole_priority import RULE_VERSION
from .real_endpoint_selection import use_endpoint_proof_index
from .search_runtime import runtime_cached, runtime_check, use_search_scope, _digest

DRIVER_SCHEMA_VERSION = "ver9_v53_joint_full_history_selection_v1"
SCOPE_POLICY_VERSION = "v53_native_bad_unit_rank_l2_l3_l1_bounded_max2_v1"
FINAL_GATE_POLICY_VERSION = "v53_legal_native_global_no_transfer_v1"
SCHEMA_VERSION = DRIVER_SCHEMA_VERSION
MAX_SCOPES = 2
_LEVEL_PRIORITY = {2: 0, 3: 1, 1: 2}


class CombinedSelectorError(RuntimeError):
    """Base exception carrying a JSON-safe fail-closed report."""

    def __init__(self, message: str, report: Mapping[str, Any]) -> None:
        super().__init__(message)
        self.report = dict(report)


class CombinedSelectorContractError(CombinedSelectorError):
    """Raised when a selector stage violates the approved composition contract."""


class CombinedSelectorGateError(CombinedSelectorError):
    """Raised when every pool candidate fails the unchanged legal gates."""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json_revision(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        ordered = sorted(int(item) for item in value)
        return {
            "count": len(ordered),
            "revision": _json_revision(ordered),
            "minimum": ordered[0] if ordered else None,
            "maximum": ordered[-1] if ordered else None,
        }
    if isinstance(value, Counter):
        return {
            str(key): int(count)
            for key, count in sorted(value.items(), key=lambda item: int(item[0]))
        }
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def _module_source_sha256(module: ModuleType) -> str:
    source = inspect.getsourcefile(module)
    if not source:
        raise ValueError(f"module_has_no_source_file:{module.__name__}")
    return _sha256(Path(source).resolve())


def driver_fingerprint() -> dict[str, str]:
    """Return hashes that bind the installed production selector modules."""

    driver_path = Path(__file__).resolve()
    r2_path = driver_path.with_name("joint_endpoint_incumbent.py")
    r3_path = driver_path.with_name("joint_endpoint_selection.py")
    return {
        "driver_path": str(driver_path),
        "driver_sha256": _sha256(driver_path),
        "r2_selector_path": str(r2_path),
        "r2_selector_sha256": _sha256(r2_path),
        "r3_selector_path": str(r3_path),
        "r3_selector_sha256": _sha256(r3_path),
        "driver_schema_version": DRIVER_SCHEMA_VERSION,
        "scope_policy_version": SCOPE_POLICY_VERSION,
        "final_gate_policy_version": FINAL_GATE_POLICY_VERSION,
    }


def _state(
    c_module: ModuleType,
    levels: Sequence[Mapping[str, Any]],
    frontiers: Mapping[str, Mapping[str, Any]],
    *,
    lineage: Sequence[Mapping[str, Any]] = (),
    is_baseline: bool = False,
) -> Any:
    level_list = [deepcopy(dict(entry)) for entry in levels]
    return c_module._State(
        state_id=c_module._chain_signature(level_list),
        levels=level_list,
        frontiers={str(key): deepcopy(dict(value)) for key, value in frontiers.items()},
        overrides={},
        metrics=c_module._chain_metrics(level_list),
        lineage=[deepcopy(dict(item)) for item in lineage],
        is_baseline=bool(is_baseline),
    )


def _emit(observer: Callable[[dict[str, Any]], None] | None, event: dict[str, Any]) -> None:
    if observer is not None:
        observer(deepcopy(event))


def _emit_materialization_events(
    observer: Callable[[dict[str, Any]], None] | None,
    *,
    stage: str,
    symbol: str,
    attempts: Sequence[Mapping[str, Any]],
    scope_id: str | None,
    contract_summary: Mapping[str, Any] | None = None,
    locality_summary: Mapping[str, Any] | None = None,
) -> None:
    """Expose the selector's recorded materialization linkage to the runner."""

    for ordinal, attempt in enumerate(attempts, start=1):
        _emit(
            observer,
            {
                "stage": "materialization_complete",
                "selector_stage": stage,
                "symbol": symbol,
                "scope_id": scope_id,
                "ordinal": ordinal,
                "source_state_id": attempt.get("source_state_id"),
                "returned_state_id": attempt.get("state_id"),
                "changed_level": attempt.get("changed_level"),
                "replacement_prefix": deepcopy(attempt.get("selection_prefix")),
                "attempt_status": attempt.get("status"),
                "attempt_reason": attempt.get("reason"),
                "contract_summary": deepcopy(dict(contract_summary or {})),
                "locality_summary": deepcopy(dict(locality_summary or {})),
                "posthoc_from_selector_attempt_report": True,
            },
        )


def _legal_chain(metrics: Mapping[str, Any]) -> bool:
    return bool(
        metrics.get("all_hard_clean")
        and metrics.get("all_unit_root_exact_once")
        and metrics.get("all_formal_projection_root_exact")
        and metrics.get("chain_links_exact")
        and metrics.get("chain_geometry_exact")
    )


def _scope_inventory(c_module: ModuleType, incumbent: Any) -> dict[str, Any]:
    eligible: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_revisions: set[str] = set()
    for level_number in (2, 3, 1):
        level = f"L{level_number}"
        if level_number >= len(incumbent.levels):
            continue
        entry = incumbent.levels[level_number]
        rows = list((entry.get("payload") or {}).get("segments") or [])
        proofs = list(
            (incumbent.metrics.get("levels", {}).get(level) or {}).get(
                "endpoint_proofs"
            )
            or []
        )
        for proof in proofs:
            full = proof.get("full_source") or {}
            failure_count = int(full.get("start_proved") is not True) + int(
                full.get("end_proved") is not True
            )
            if (
                proof.get("strict_same_level") is True
                and proof.get("strict_full_source") is True
            ):
                continue
            edge = dict(proof.get("edge") or {})
            roots = frozenset(c_module._edge_roots(rows, edge))
            if not roots:
                rejected.append(
                    {
                        "level": level,
                        "edge": edge,
                        "reason": "completed_bad_unit_has_no_physical_roots",
                    }
                )
                continue
            revision = c_module._set_revision(roots)
            if revision in seen_revisions:
                rejected.append(
                    {
                        "level": level,
                        "edge": edge,
                        "fault_root_revision": revision,
                        "reason": "duplicate_fault_root_revision",
                    }
                )
                continue
            seen_revisions.add(revision)
            cone = c_module._derive_repair_cone(incumbent, roots)
            cone_roots = frozenset(cone.get("repair_cone_roots") or ())
            cone_public = {key: value for key, value in cone.items() if key != "repair_cone_roots"}
            if cone.get("status") != "ok" or not cone_roots:
                rejected.append(
                    {
                        "level": level,
                        "edge": edge,
                        "fault_root_revision": revision,
                        "reason": str(cone.get("reason") or "repair_cone_rejected"),
                        "cone": _json_safe(cone_public),
                    }
                )
                continue
            if int(cone.get("faulty_level_number", -1)) != level_number:
                rejected.append(
                    {
                        "level": level,
                        "edge": edge,
                        "fault_root_revision": revision,
                        "reason": "repair_cone_faulty_level_mismatch",
                        "cone": _json_safe(cone_public),
                    }
                )
                continue
            if level_number <= 0:
                rejected.append(
                    {
                        "level": level,
                        "edge": edge,
                        "fault_root_revision": revision,
                        "reason": "fault_has_no_lower_predecessor_level",
                    }
                )
                continue
            focus, predecessor = c_module._derive_predecessor_block_focus(
                incumbent,
                level_number - 1,
                level_number,
                rows,
                proof,
            )
            if focus is None or predecessor.get("status") != "accepted":
                rejected.append(
                    {
                        "level": level,
                        "edge": edge,
                        "fault_root_revision": revision,
                        "reason": str(
                            predecessor.get("reason")
                            or "strict_predecessor_focus_rejected"
                        ),
                        "cone": _json_safe(cone_public),
                        "predecessor": _json_safe(predecessor),
                    }
                )
                continue
            eligible.append(
                {
                    "level": level,
                    "level_number": level_number,
                    "edge": edge,
                    "roots": roots,
                    "fault_root_count": len(roots),
                    "fault_root_revision": revision,
                    "minimum_physical_root": min(roots),
                    "maximum_physical_root": max(roots),
                    "full_source_endpoint_failure_count": failure_count,
                    "strict_same_level": proof.get("strict_same_level") is True,
                    "strict_full_source": proof.get("strict_full_source") is True,
                    "failed_sides": [
                        side
                        for side in ("start", "end")
                        if full.get(f"{side}_proved") is not True
                    ],
                    "cone_roots": cone_roots,
                    "cone": cone_public,
                    "predecessor": predecessor,
                    "focus": focus,
                }
            )
    eligible.sort(
        key=lambda item: (
            _LEVEL_PRIORITY[int(item["level_number"])],
            -int(item["full_source_endpoint_failure_count"]),
            -int(item["maximum_physical_root"]),
            str(item["fault_root_revision"]),
        )
    )
    selected = eligible[:MAX_SCOPES]
    omitted = [
        {
            **item,
            "reason": "eligible_but_omitted_by_fixed_max2_scope_cap",
        }
        for item in eligible[MAX_SCOPES:]
    ]
    return {
        "eligible": eligible,
        "selected": selected,
        "omitted": omitted,
        "rejected": rejected,
    }


def _public_scope(item: Mapping[str, Any]) -> dict[str, Any]:
    return _json_safe(
        {
            key: value
            for key, value in item.items()
            if key not in {"roots", "cone_roots"}
        }
    )


def _candidate_evidence(
    c_module: ModuleType,
    candidate: Any,
    native: Any,
    incumbent: Any,
    *,
    target_level: int,
) -> dict[str, Any]:
    native_gate = c_module._final_gate(candidate, native, target_level)
    incumbent_gate = c_module._final_gate(candidate, incumbent, target_level)
    legal = _legal_chain(candidate.metrics)
    eligible = bool(
        legal
        and native_gate.get("no_transfer_passed") is True
        and incumbent_gate.get("no_transfer_passed") is True
    )
    return {
        "state_id": candidate.state_id,
        "legal_complete_chain": legal,
        "gate_vs_original_native": native_gate,
        "gate_vs_global_incumbent": incumbent_gate,
        "eligible": eligible,
        "objective_vector": list(c_module._objective_vector(candidate, target_level)),
    }


def _run_checkpointed_selector(selector, canonical_l0, levels, frontiers, *, runtime_scope, **kwargs):
    """Resume a complete stage or its exact pure work, keeping R3 independent."""
    runtime_check(runtime_scope + ':prepare')
    identity = {'source': canonical_l0, 'levels': levels, 'frontiers': frontiers,
                'arguments': {k:v for k,v in kwargs.items() if not callable(v)}}
    with use_search_scope(runtime_scope), use_endpoint_proof_index(
        input_revision=_json_revision(canonical_l0),
        frontier_revision=_digest(frontiers),
        rule_version=RULE_VERSION,
        endpoint_policy='legacy_compatible',
        scope_revision=runtime_scope,
    ):
        return runtime_cached('complete_selector', identity,
                              lambda:selector(canonical_l0, levels, frontiers, **kwargs))


def build_combined_selector(
    *,
    max_scopes: int = MAX_SCOPES,
    observer: Callable[[dict[str, Any]], None] | None = None,
) -> Callable[..., dict[str, Any]]:
    """Build the production selector from the statically imported R2/R3 modules."""

    if int(max_scopes) != MAX_SCOPES:
        raise ValueError(f"approved_scope_cap_is_exactly_{MAX_SCOPES}")
    required = (
        "select_joint_full_history_chain",
        "_State",
        "_chain_metrics",
        "_chain_signature",
        "_final_gate",
        "_locality_gate",
        "_objective_vector",
        "_public_chain_metrics",
        "_derive_repair_cone",
        "_derive_predecessor_block_focus",
        "_edge_roots",
        "_set_revision",
    )
    missing = [name for name in required if not hasattr(c_selector_module, name)]
    if missing:
        raise ValueError(f"c_selector_missing_required_symbols:{','.join(missing)}")
    c_selector = c_selector_module.select_joint_full_history_chain
    r2_selector = r2_module.select_joint_full_history_chain

    def select_joint_full_history_chain(
        canonical_l0: Sequence[Mapping[str, Any]],
        baseline_levels: Sequence[Mapping[str, Any]],
        baseline_frontiers: Mapping[str, Mapping[str, Any]],
        *,
        symbol: str,
        target_level: int,
        classify_level: Callable[..., dict[str, Any]],
        beam_width: int = 6,
        max_materializations: int = 48,
        soft_time_budget_seconds: float = 600.0,
    ) -> dict[str, Any]:
        if not callable(classify_level):
            raise TypeError("classify_level_callback_is_not_callable")
        symbol_text = str(symbol)
        fingerprints = driver_fingerprint()
        fingerprints["c_selector_module"] = c_selector_module.__name__
        fingerprints["c_selector_sha256"] = _module_source_sha256(c_selector_module)
        fingerprints["r2_runtime_module"] = r2_module.__name__
        fingerprints["r2_runtime_sha256"] = _module_source_sha256(r2_module)
        source_before = _json_revision(canonical_l0)
        native_before = c_selector_module._chain_signature(baseline_levels)
        report: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "status": "running",
            "reason": "combined_selector_started",
            "symbol": symbol_text,
            "target_level": int(target_level),
            "fingerprints": fingerprints,
            "manual_coordinates_or_symbol_targets_used": False,
            "old_cuts_or_archived_states_injected_into_search": False,
            "qualification_or_hard_gate_changed": False,
            "max_scopes": MAX_SCOPES,
            "scope_trials_are_independent_from_one_global_incumbent": True,
            "input_binding": {
                "source_revision_before": source_before,
                "native_chain_revision_before": native_before,
            },
            "activation": {
                "r2_invoked": False,
                "explicit_r3_scope_count": 0,
                "no_scope_baseline_counted_as_r3_activation": False,
            },
            "r3_trials": [],
            "pool": [],
        }
        supports_joint_policy = bool(baseline_levels) and all(
            c_selector_module.is_uniform_whole_priority(entry["payload"])
            and (entry["payload"].get("rules") or {}).get("endpoint_policy")
            == "legacy_compatible"
            for entry in baseline_levels
        )
        cold_short_initialization = any(
            ((entry["payload"].get("whole_priority_diagnostics") or {}).get(
                "cold_short_pending_initialization"
            ) or {}).get("activated") is True
            for entry in baseline_levels
        )
        skip_reason = (
            "native_strict_or_legacy_rule_branch_preserved"
            if not supports_joint_policy
            else "v52_cold_short_pending_initialization_preserved"
            if cold_short_initialization
            else "not_verified_unpartitioned_full_history_scope"
            if not c_selector_module.joint_cold_full_selection_allowed(
                canonical_l0, "L0"
            )
            else ""
        )
        if skip_reason:
            report.update(
                status="baseline_retained",
                reason=skip_reason,
                selected={
                    "state_id": native_before,
                    "origins": ["native_baseline"],
                    "r3_scope_selected": False,
                },
            )
            report["input_binding"].update(
                source_revision_after=source_before,
                native_chain_revision_after=native_before,
                source_unchanged=True,
                native_chain_unchanged=True,
            )
            return {
                "levels": deepcopy(list(baseline_levels)),
                "frontiers": deepcopy(dict(baseline_frontiers)),
                "report": report,
            }
        _emit(
            observer,
            {
                "stage": "combined_selector_start",
                "symbol": symbol_text,
                "source_revision": source_before,
            },
        )

        native = _state(
            c_selector_module,
            baseline_levels,
            baseline_frontiers,
            is_baseline=True,
        )
        report["native_baseline"] = {
            "state_id": native.state_id,
            "legal_complete_chain": _legal_chain(native.metrics),
            "metrics": c_selector_module._public_chain_metrics(native.metrics),
        }
        r2_result = _run_checkpointed_selector(
            r2_selector,
            deepcopy(list(canonical_l0)),
            deepcopy(list(baseline_levels)),
            deepcopy(dict(baseline_frontiers)),
            runtime_scope='r2_global:' + native_before,
            symbol=symbol_text,
            target_level=int(target_level),
            classify_level=classify_level,
            beam_width=int(beam_width),
            max_materializations=int(max_materializations),
            soft_time_budget_seconds=float(soft_time_budget_seconds),
        )
        report["activation"]["r2_invoked"] = True
        if not all(key in r2_result for key in ("levels", "frontiers", "report")):
            report.update(status="failed_closed", reason="r2_result_contract_missing_keys")
            raise CombinedSelectorContractError(report["reason"], report)
        r2_report = dict(r2_result["report"])
        incumbent = _state(
            c_selector_module,
            r2_result["levels"],
            r2_result["frontiers"],
            lineage=r2_report.get("selected_lineage") or [],
        )
        incumbent_vs_native = c_selector_module._final_gate(
            incumbent, native, int(target_level)
        )
        report["r2_global_incumbent"] = {
            "state_id": incumbent.state_id,
            "selector_status": r2_report.get("status"),
            "selector_reason": r2_report.get("reason"),
            "selector_report": r2_report,
            "gate_vs_original_native": incumbent_vs_native,
            "legal_complete_chain": _legal_chain(incumbent.metrics),
        }
        if not (
            report["r2_global_incumbent"]["legal_complete_chain"]
            and incumbent_vs_native.get("no_transfer_passed") is True
        ):
            report.update(
                status="failed_closed",
                reason="r2_global_incumbent_failed_legal_or_native_no_transfer_gate",
            )
            _emit(
                observer,
                {
                    "stage": "combined_selector_fail_closed",
                    "symbol": symbol_text,
                    "reason": report["reason"],
                },
            )
            raise CombinedSelectorContractError(report["reason"], report)
        _emit_materialization_events(
            observer,
            stage="r2",
            symbol=symbol_text,
            attempts=list(r2_report.get("attempts") or []),
            scope_id=None,
            contract_summary={
                "gate_vs_original_no_transfer": incumbent_vs_native.get(
                    "no_transfer_passed"
                ),
                "legal_complete_chain": _legal_chain(incumbent.metrics),
            },
        )
        _emit(
            observer,
            {
                "stage": "r2_incumbent_complete",
                "symbol": symbol_text,
                "state_id": incumbent.state_id,
                "status": r2_report.get("status"),
            },
        )

        inventory = _scope_inventory(c_selector_module, incumbent)
        report["scope_policy"] = {
            "level_priority": ["L2", "L3", "L1"],
            "secondary_sort": "full_source_failed_side_count_desc",
            "tertiary_sort": "maximum_physical_root_desc",
            "tie_break": "fault_root_revision_asc",
            "fixed_scope_cap": MAX_SCOPES,
            "scope_union_allowed": False,
            "sequential_scope_mutation_allowed": False,
            "coverage_claim": "bounded_max2_not_all_eligible_scopes",
        }
        report["scope_inventory"] = {
            "eligible_count": len(inventory["eligible"]),
            "selected_count": len(inventory["selected"]),
            "omitted_count": len(inventory["omitted"]),
            "rejected_count": len(inventory["rejected"]),
            "eligible": [_public_scope(item) for item in inventory["eligible"]],
            "selected": [_public_scope(item) for item in inventory["selected"]],
            "omitted": [_public_scope(item) for item in inventory["omitted"]],
            "rejected": [_public_scope(item) for item in inventory["rejected"]],
        }
        _emit(
            observer,
            {
                "stage": "scope_inventory_complete",
                "symbol": symbol_text,
                "eligible_count": len(inventory["eligible"]),
                "selected_count": len(inventory["selected"]),
                "omitted_count": len(inventory["omitted"]),
                "rejected_count": len(inventory["rejected"]),
            },
        )

        candidates: dict[str, dict[str, Any]] = {
            incumbent.state_id: {
                "state": incumbent,
                "origins": ["r2_global_incumbent"],
            }
        }
        for ordinal, scope in enumerate(inventory["selected"], start=1):
            r3_result = _run_checkpointed_selector(
                c_selector,
                deepcopy(list(canonical_l0)),
                deepcopy(incumbent.levels),
                deepcopy(incumbent.frontiers),
                runtime_scope='r3:' + str(scope['fault_root_revision']),
                symbol=symbol_text,
                target_level=int(target_level),
                classify_level=classify_level,
                beam_width=int(beam_width),
                max_materializations=int(max_materializations),
                soft_time_budget_seconds=float(soft_time_budget_seconds),
                repair_scope_roots=sorted(scope["roots"]),
            )
            report["activation"]["explicit_r3_scope_count"] += 1
            if not all(key in r3_result for key in ("levels", "frontiers", "report")):
                report.update(status="failed_closed", reason="r3_result_contract_missing_keys")
                raise CombinedSelectorContractError(report["reason"], report)
            r3_report = dict(r3_result["report"])
            candidate = _state(
                c_selector_module,
                r3_result["levels"],
                r3_result["frontiers"],
                lineage=r3_report.get("selected_lineage") or [],
            )
            scope_report = dict(r3_report.get("repair_scope") or {})
            derivation = dict(scope_report.get("derivation") or {})
            independent_locality = c_selector_module._locality_gate(
                candidate, incumbent, scope["cone_roots"]
            )
            contract_checks = {
                "explicit_scope_revision_matches": (
                    str(scope_report.get("fault_root_revision") or "")
                    == str(scope["fault_root_revision"])
                ),
                "exact_selected_unit_match_count_is_one": (
                    int(derivation.get("exact_selected_unit_match_count") or 0) == 1
                ),
                "faulty_level_matches_inventory": (
                    str(derivation.get("faulty_level") or "") == str(scope["level"])
                ),
                "qualification_or_hard_gate_unchanged": (
                    r3_report.get("qualification_or_hard_gate_changed") is False
                ),
                "independent_locality_vs_global_incumbent": (
                    independent_locality.get("eligible") is True
                ),
                "input_source_revision_unchanged": (
                    _json_revision(canonical_l0) == source_before
                ),
            }
            trial = {
                "ordinal": ordinal,
                "scope": _public_scope(scope),
                "baseline_state_id": incumbent.state_id,
                "selected_state_id": candidate.state_id,
                "selector_status": r3_report.get("status"),
                "selector_reason": r3_report.get("reason"),
                "contract_checks": contract_checks,
                "independent_locality_gate": independent_locality,
                "selector_report": r3_report,
            }
            report["r3_trials"].append(trial)
            _emit_materialization_events(
                observer,
                stage="r3",
                symbol=symbol_text,
                attempts=list(r3_report.get("attempts") or []),
                scope_id=str(scope["fault_root_revision"]),
                contract_summary=contract_checks,
                locality_summary={
                    "eligible": independent_locality.get("eligible"),
                    "repair_cone_root_revision": independent_locality.get(
                        "repair_cone_root_revision"
                    ),
                    "rejection_reasons": deepcopy(
                        independent_locality.get("rejection_reasons") or []
                    ),
                },
            )
            _emit(
                observer,
                {
                    "stage": "r3_scope_complete",
                    "symbol": symbol_text,
                    "ordinal": ordinal,
                    "fault_root_revision": scope["fault_root_revision"],
                    "status": r3_report.get("status"),
                    "contract_passed": all(contract_checks.values()),
                },
            )
            if not all(contract_checks.values()):
                report.update(status="failed_closed", reason="r3_scope_contract_failed")
                _emit(
                    observer,
                    {
                        "stage": "combined_selector_fail_closed",
                        "symbol": symbol_text,
                        "reason": report["reason"],
                    },
                )
                raise CombinedSelectorContractError(report["reason"], report)
            existing = candidates.get(candidate.state_id)
            if existing is None:
                candidates[candidate.state_id] = {
                    "state": candidate,
                    "origins": [f"r3_scope_{ordinal}"],
                }
            else:
                existing["origins"].append(f"r3_scope_{ordinal}")

        report["final_gate_policy"] = {
            "legal_complete_chain_required": True,
            "original_native_no_transfer_required": True,
            "global_incumbent_no_transfer_required": True,
            "applied_only_after_r2_and_all_r3_searches": True,
            "external_floor_data_used": False,
        }
        passing: list[tuple[Any, dict[str, Any], list[str]]] = []
        for item in candidates.values():
            state = item["state"]
            evidence = _candidate_evidence(
                c_selector_module,
                state,
                native,
                incumbent,
                target_level=int(target_level),
            )
            evidence["origins"] = list(item["origins"])
            evidence["final_selection_status"] = (
                "eligible_for_final_selection"
                if evidence["eligible"]
                else "rejected_for_final_selection"
            )
            report["pool"].append(evidence)
            if evidence["eligible"]:
                passing.append((state, evidence, list(item["origins"])))

        if not passing:
            report.update(
                status="failed_closed",
                reason="no_pool_candidate_passed_legal_native_and_global_gates",
            )
            _emit(
                observer,
                {
                    "stage": "combined_selector_fail_closed",
                    "symbol": symbol_text,
                    "reason": report["reason"],
                },
            )
            raise CombinedSelectorGateError(report["reason"], report)

        passing.sort(
            key=lambda item: (
                c_selector_module._objective_vector(item[0], int(target_level)),
                -sum(
                    len(metrics["formal_roots"])
                    for metrics in item[0].metrics["levels"].values()
                ),
                item[0].state_id,
            )
        )
        chosen, chosen_evidence, chosen_origins = passing[0]
        source_after = _json_revision(canonical_l0)
        native_after = c_selector_module._chain_signature(baseline_levels)
        report["input_binding"].update(
            source_revision_after=source_after,
            native_chain_revision_after=native_after,
            source_unchanged=source_after == source_before,
            native_chain_unchanged=native_after == native_before,
        )
        if not (
            report["input_binding"]["source_unchanged"]
            and report["input_binding"]["native_chain_unchanged"]
        ):
            report.update(status="failed_closed", reason="selector_mutated_original_inputs")
            raise CombinedSelectorContractError(report["reason"], report)
        report.update(
            status="selected_combined_candidate",
            reason="best_pool_candidate_passed_legal_native_and_global_gates",
            selected={
                **chosen_evidence,
                "origins": chosen_origins,
                "r3_scope_selected": any(
                    origin.startswith("r3_scope_") for origin in chosen_origins
                ),
            },
            pool_candidate_count=len(candidates),
            passing_pool_candidate_count=len(passing),
        )
        _emit(
            observer,
            {
                "stage": "combined_selector_complete",
                "symbol": symbol_text,
                "status": report["status"],
                "selected_state_id": chosen.state_id,
                "origins": chosen_origins,
            },
        )
        return {
            "levels": chosen.levels,
            "frontiers": chosen.frontiers,
            "report": report,
        }

    select_joint_full_history_chain.__doc__ = (
        "Run fresh R2 selection, independent max-two R3 scopes, and final gates."
    )
    return select_joint_full_history_chain


select_joint_full_history_chain = build_combined_selector()


__all__ = [
    "CombinedSelectorContractError",
    "CombinedSelectorError",
    "CombinedSelectorGateError",
    "DRIVER_SCHEMA_VERSION",
    "FINAL_GATE_POLICY_VERSION",
    "MAX_SCOPES",
    "SCHEMA_VERSION",
    "SCOPE_POLICY_VERSION",
    "build_combined_selector",
    "driver_fingerprint",
    "select_joint_full_history_chain",
]
