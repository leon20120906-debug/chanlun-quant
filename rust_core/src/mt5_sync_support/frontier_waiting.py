"""Source-bound operational waiting states for the unchanged legacy classifier.

The rule engine still rejects the same partition.  This adapter accepts only
its verified right-edge rejection, preserves the successful publication, and
stores immutable evidence separately from that publication.  Legacy RuntimeError
has no structured payload, so its exact trusted function frame is read here;
an unsupported frame/layout fails closed as an ordinary execution failure.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping, Sequence

SCHEMA = "mt5_source_bound_frontier_wait_v1"
_PATTERN = re.compile(r"^pending_only_stitch_validation_failed:L[0-3]:no_internal_residual:")
_KNOWN_BLOCKS = {
    "forming_no_legal_role_frontier",
    "forming_walk_origin_not_directional_p1_p2_extreme",
    "no_hard_clean_structural_completion_path_in_source_closure",
    "no_legal_rightmost_forming_partition",
    "third_bsp_reverse_boundary_overrun",
}
_KNOWN_REBASELINE_BLOCKS = _KNOWN_BLOCKS | {
    "confirmed_reverse_walk_breaks_origin",
    "unknown_forming_kind",
    "unresolved_atoms_are_not_a_forming_walk",
    "historical_prefix_outside_classification_domain",
}
_REBASELINE_TAIL_ERROR_RE = re.compile(
    r"^L[0-3]: V26 tail window unresolved: scope_unresolved: no_hard_clean_structural_completion_path_in_source_closure$"
)
_REBASELINE_ALLOWED_SUMMARY_ERRORS = frozenset({
    "quality gate structural validation failed",
    "quality gate contains severe anomalies",
})
_REQUIRED = (
    "boundary_pending_only_at_edges", "no_internal_pending_gap",
    "confirmed_plus_pending_exactly_covers_input", "no_same_direction_adjacent_walk",
    "no_even_confirmed_unit", "l1_projection_sequence_valid",
    "only_edge_nonprojectable_walks", "projected_count_matches_final_walks",
    "projected_direction_matches_source_walk",
)


def _revision(value: Any) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(data.encode("utf-8")).hexdigest()


def _write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".wait-{os.getpid()}-{time.time_ns():x}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _file_bindings(paths: Sequence[Path]) -> list[dict[str, Any]]:
    bindings = []
    for path in paths:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        bindings.append({"path": str(path.resolve()), "sha256": digest, "size": path.stat().st_size})
    return bindings


def _eligible(binding: Mapping[str, Any], previous_state: Mapping[str, Any], verified: bool) -> bool:
    return bool(
        verified and not binding.get("force_full") and not binding.get("rule_change_rebaseline")
        and binding.get("previous_state_revision") == previous_state.get("revision")
        and binding.get("algorithm_revision") == previous_state.get("algorithm_revision")
        and binding.get("physical_l0_revision")
    )


def _rebaseline_eligible(binding: Mapping[str, Any], previous_state: Mapping[str, Any], verified: bool) -> bool:
    return bool(
        verified
        and bool(binding.get("rule_change_rebaseline"))
        and binding.get("previous_state_revision") == previous_state.get("revision")
        and bool(binding.get("algorithm_revision"))
        and bool(binding.get("physical_l0_revision"))
    )


def _rebaseline_tail_evidence(
    outcome: Mapping[str, Any],
    validation: Mapping[str, Any],
    previous_state: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Verify a full rule-change rebaseline failed ONLY on a temporary right-edge tail."""
    if bool(validation.get("passed")):
        return None
    errors = [str(item) for item in (validation.get("errors") or []) if str(item).strip()]
    if not errors:
        return None
    tail_error_levels: list[str] = []
    for err in errors:
        if _REBASELINE_TAIL_ERROR_RE.match(err):
            tail_error_levels.append(err.split(":", 1)[0])
        elif err in _REBASELINE_ALLOWED_SUMMARY_ERRORS:
            continue
        else:
            return None
    if len(tail_error_levels) != 1:
        return None
    target_level = tail_error_levels[0]
    report = outcome.get("report") if isinstance(outcome, Mapping) else None
    levels = report.get("levels") if isinstance(report, Mapping) else None
    if not isinstance(levels, Sequence):
        return None
    target_entry = None
    for entry in levels:
        if not isinstance(entry, Mapping):
            continue
        lvl_name = str(entry.get("level_name") or f"L{entry.get('level', '')}")
        payload = entry.get("payload") if isinstance(entry.get("payload"), Mapping) else {}
        audit = (payload.get("fallback_repair") or {}).get("after_audit") or {}
        fail_count = int(audit.get("fail_count") or 0)
        if lvl_name == target_level:
            if fail_count != 1:
                return None
            target_entry = entry
        elif fail_count != 0:
            return None
    if target_entry is None:
        return None
    payload = target_entry.get("payload") or {}
    units = payload.get("final_units") or []
    source = payload.get("segments") or []
    if not units or not source:
        return None
    unit = units[-1]
    if not isinstance(unit, Mapping):
        return None
    tail_opt = (payload.get("whole_priority_diagnostics") or {}).get("tail_window_optimization") or {}
    if str(tail_opt.get("status") or "") != "scope_unresolved":
        return None
    if str(tail_opt.get("reason") or "") != "no_hard_clean_structural_completion_path_in_source_closure":
        return None
    audit = (payload.get("fallback_repair") or {}).get("after_audit") or {}
    contract_checks = audit.get("contract_checks")
    if isinstance(contract_checks, Mapping) and contract_checks:
        if not all(bool(value) for value in contract_checks.values()):
            return None
        if contract_checks.get("window_reaches_physical_tail") is False:
            return None
        if contract_checks.get("window_unresolved_independently_rechecked") is False:
            return None
    violations = list(unit.get("hard_structure_violations") or [])
    if not violations:
        issue_counts = audit.get("issue_counts") or {}
        violations = [str(k) for k, v in issue_counts.items() if int(v or 0) > 0]
    indices = [int(value) for value in unit.get("segment_indices") or []]
    if not indices:
        return None
    unit_end_idx = int(unit["end_seg_idx"]) if unit.get("end_seg_idx") is not None else indices[-1]
    is_blocked_suffix = (
        unit.get("forming_kind") == "blocked_suffix"
        and unit.get("completion_state") == "blocked"
        and set(violations) <= _KNOWN_REBASELINE_BLOCKS
    )
    is_confirmed_tail_unresolved = (
        unit.get("unresolved_reason") == "confirmed_tail_hard_failure_not_pending"
    )
    if not (
        unit.get("unit_type") == "residual"
        and unit.get("recursive_projection_blocked") is True
        and (is_blocked_suffix or is_confirmed_tail_unresolved)
        and "no_hard_clean_structural_completion_path_in_source_closure" in violations
        and unit_end_idx == int(source[-1].get("idx", -2))
    ):
        return None
    # Verify no other unit is blocked or failed.
    for earlier_unit in units[:-1]:
        if isinstance(earlier_unit, Mapping) and (
            earlier_unit.get("completion_state") == "blocked"
            or earlier_unit.get("forming_kind") == "blocked_suffix"
            or earlier_unit.get("unresolved_reason") == "confirmed_tail_hard_failure_not_pending"
        ):
            return None
    wanted_indices = set(indices)
    rows = [row for row in source if isinstance(row, Mapping) and int(row.get("idx", -1)) in wanted_indices]
    if indices != [int(row["idx"]) for row in rows] or indices != list(range(indices[0], indices[-1] + 1)):
        return None
    fields = ("idx", "t1", "t2", "p1", "p2", "low", "high", "direction", "is_sure", "source_root_l0_segment_indices", "source_level_local_indices")
    unit_fields = ("final_unit_id", "unit_type", "start_seg_idx", "end_seg_idx", "direction", "start_price", "end_price", "forming_kind", "completion_state", "unresolved_reason", "recursive_projection_blocked", "hard_structure_violations", "forming_tail_third_bsp_audit")
    blocked_unit = {key: deepcopy(unit[key]) for key in unit_fields if key in unit}
    blocked_unit.setdefault("start_seg_idx", indices[0])
    blocked_unit.setdefault("end_seg_idx", indices[-1])
    blocked_unit["segment_index_range"] = [indices[0], indices[-1]]
    blocked_unit["segment_count"] = len(indices)
    if len(indices) <= 64:
        blocked_unit["segment_indices"] = list(indices)
    blocked_unit.setdefault("hard_structure_violations", list(violations))
    evidence_rows = rows if len(rows) <= 32 else rows[-16:]
    return {
        "symbol": previous_state.get("symbol"),
        "base_level": previous_state.get("base_level"),
        "level": target_level,
        "rebaseline_tail_wait": True,
        "validation_errors": errors,
        "level_input_revision": _revision(source),
        "blocked_segment_range": [indices[0], indices[-1]],
        "blocked_segment_count": len(indices),
        "blocked_unit": blocked_unit,
        "blocked_sources": [{key: deepcopy(row[key]) for key in fields if key in row} for row in evidence_rows],
        "affected_root_l0_sources": [{key: deepcopy(row[key]) for key in fields if key in row} for row in evidence_rows],
    }


def _validated_migration_matches(error: RuntimeError, classifier_state: Mapping[str, Any],
                                 previous_state: Mapping[str, Any]) -> bool:
    """Rebuild only the migration performed by the trusted authoritative call.

    Publication remains bound to the persisted state. The classifier may have
    consumed its verified in-memory pending-only migration instead.
    """
    from chan_recursive_engine.pipeline import same_level_delivery as delivery
    from chan_recursive_engine.pipeline.frozen_pending_incremental import (
        PENDING_ONLY_POLICY, migrate_successful_bundle_state,
    )

    tb = error.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code is delivery.build_authoritative_l0_to_l4_outcome.__code__:
            local = tb.tb_frame.f_locals
            if not (
                local.get("previous_state") is previous_state
                and local.get("effective_previous_state") is classifier_state
                and local.get("pending_mode") is True
                and local.get("force_full") is False
                and local.get("rebaseline_mode") is False
                and local.get("scope_plan") is None
                and local.get("unpublished_baseline_proof") is None
                and previous_state.get("processing_policy") != PENDING_ONLY_POLICY
                and all(local.get(key) == previous_state.get(key)
                        for key in ("symbol", "base_level", "algorithm_revision"))
            ):
                return False
            baseline = local.get("tail_scope_baseline")
            proof = local.get("frozen_baseline_proof")
            if not isinstance(baseline, Mapping) or not isinstance(proof, Mapping):
                return False
            manifest_revision = str((baseline.get("manifest") or {}).get("revision") or "")
            if not (
                proof.get("valid") is True
                and proof.get("state_revision") == previous_state.get("revision")
                and manifest_revision
                and manifest_revision == previous_state.get("current_manifest_revision")
                == proof.get("baseline_manifest_revision")
                == classifier_state.get("migrated_from_manifest_revision")
                and classifier_state.get("frozen_baseline_proof") == proof
            ):
                return False
            try:
                rebuilt = migrate_successful_bundle_state(
                    baseline, symbol=previous_state["symbol"], base_level=previous_state["base_level"],
                    algorithm_revision=previous_state["algorithm_revision"], frozen_baseline_proof=proof,
                    previous_state_revision=previous_state["revision"],
                )
            except (KeyError, TypeError, ValueError):
                return False
            except RuntimeError as exc:
                if str(exc).startswith("pending_only_"):
                    return False
                raise
            return rebuilt == classifier_state
        tb = tb.tb_next
    return False


def _native_evidence(error: RuntimeError, previous_state: Mapping[str, Any]) -> dict[str, Any] | None:
    if type(error) is not RuntimeError or not _PATTERN.match(str(error)):
        return None
    from chan_recursive_engine.pipeline.frozen_pending_incremental import classify_frozen_pending_only

    tb = error.__traceback__
    local = None
    while tb is not None:
        if tb.tb_frame.f_code is classify_frozen_pending_only.__code__:
            local = tb.tb_frame.f_locals
            break
        tb = tb.tb_next
    if local is None:
        return None
    classifier_state = local.get("previous_state") or {}
    migrated = classifier_state.get("revision") != previous_state.get("revision")
    if migrated and not _validated_migration_matches(error, classifier_state, previous_state):
        return None
    validation = local.get("validation") or {}
    if local.get("failed") != ["no_internal_residual"] or validation.get("no_internal_residual") is not False:
        return None
    if any(validation.get(key) is not True for key in _REQUIRED):
        return None
    if validation.get("recursive_projection_hard_gap_count") != 0:
        return None
    if any(validation.get(key) for key in ("missing_input_segment_indices", "duplicate_input_segment_indices", "unknown_input_segment_indices")):
        return None
    units = local.get("units") or []
    source = local.get("current_input") or []
    if not units or not source or validation.get("final_residual_count") != 1:
        return None
    unit = units[-1]
    violations = unit.get("hard_structure_violations") or []
    if not (
        unit.get("unit_type") == "residual"
        and unit.get("forming_kind") == "blocked_suffix"
        and unit.get("completion_state") == "blocked"
        and unit.get("recursive_projection_blocked") is True
        and unit.get("unresolved_reason") == "confirmed_tail_hard_failure_not_pending"
        and violations and set(violations) <= _KNOWN_BLOCKS
        and "no_hard_clean_structural_completion_path_in_source_closure" in violations
        and int(unit.get("start_seg_idx", -1)) >= int(local.get("pending_start") or 1)
        and int(unit.get("end_seg_idx", -1)) == int(source[-1].get("idx", -2))
    ):
        return None
    indices = [int(value) for value in unit.get("segment_indices") or []]
    wanted_indices = set(indices)
    rows = [row for row in source if int(row.get("idx", -1)) in wanted_indices]
    if not indices or indices != [int(row["idx"]) for row in rows] or indices != list(range(indices[0], indices[-1] + 1)):
        return None
    for row in rows:
        if not row.get("t1") or not row.get("t2") or not isinstance(row.get("is_sure"), bool):
            return None
        if any(not isinstance(row.get(key), (int, float)) or not math.isfinite(row[key]) for key in ("p1", "p2", "low", "high")):
            return None
    fields = ("idx", "t1", "t2", "p1", "p2", "low", "high", "direction", "is_sure", "source_root_l0_segment_indices", "source_level_local_indices")
    roots = {int(value) for row in rows for value in row.get("source_root_l0_segment_indices") or []}
    root_input = local.get("merged_l0") or []
    affected_roots = [row for row in root_input if int(row.get("idx", -1)) in roots]
    if not roots or roots != {int(row["idx"]) for row in affected_roots}:
        return None
    unit_fields = ("final_unit_id", "unit_type", "start_seg_idx", "end_seg_idx", "segment_indices", "direction", "start_price", "end_price", "forming_kind", "completion_state", "unresolved_reason", "recursive_projection_blocked", "hard_structure_violations", "forming_tail_third_bsp_audit")
    evidence = {
        "symbol": previous_state.get("symbol"), "base_level": previous_state.get("base_level"),
        "level": local["level_name"], "validation": deepcopy(validation),
        "level_input_revision": _revision(source),
        "root_input_revision": _revision(root_input),
        "frozen_unit_count": len(local.get("frozen_units") or []),
        "frozen_units_revision": _revision(local.get("frozen_units") or []),
        "blocked_unit": {key: deepcopy(unit[key]) for key in unit_fields if key in unit},
        "blocked_sources": [{key: deepcopy(row[key]) for key in fields if key in row} for row in rows],
        "affected_root_l0_sources": [{key: deepcopy(row[key]) for key in fields if key in row} for row in affected_roots],
    }
    if migrated:
        evidence["verified_state_migration"] = {
            "persisted_state_revision": previous_state["revision"],
            "classifier_state_revision": classifier_state["revision"],
            "baseline_manifest_revision": classifier_state["migrated_from_manifest_revision"],
        }
    return evidence


class MarketFrontierWaiting(RuntimeError):
    """Verified observation without a newly successful analysis/publication."""

    def __init__(self, message: str, *, proof: Mapping[str, Any], evidence_path: Path, reused: bool, market_revision: str) -> None:
        super().__init__(message)
        self.failure_class = "market_frontier_blocked"
        self.waiting_evidence_path = str(evidence_path)
        self.waiting_evidence_revision = str(proof["revision"])
        self.waiting_evidence_reused = bool(reused)
        self.observed_market_input_revision = str(market_revision)
        self.retained_state_revision = str(proof["binding"]["previous_state_revision"])
        native = proof["native_evidence"]
        unit = native["blocked_unit"]
        why = "反向三买卖要求切分，当前切口不具完成资格" if "third_bsp_reverse_boundary_overrun" in unit["hard_structure_violations"] else "新行情与固定尾部起点或结构资格冲突"
        self.waiting_reason = f"{native['level']} 尾部 {unit['start_seg_idx']}–{unit['end_seg_idx']} 待定：{why}"


def _record_pointer(path: Path, proof: Mapping[str, Any], evidence_path: Path, market_revision: str) -> None:
    payload = {"schema_version": SCHEMA, "binding": proof["binding"], "proof_revision": proof["revision"], "proof_path": str(evidence_path), "observed_market_input_revision": market_revision, "observed_at": datetime.now().isoformat()}
    payload["revision"] = _revision(payload)
    _write(path, payload)


def create_waiting(error: RuntimeError, *, binding: Mapping[str, Any], previous_state: Mapping[str, Any], checkpoint_verified: bool, checkpoint_paths: Sequence[Path], checkpoint_path: Path, market_revision: str) -> MarketFrontierWaiting | None:
    if not _eligible(binding, previous_state, checkpoint_verified):
        return None
    native = _native_evidence(error, previous_state)
    if native is None:
        return None
    proof = {"schema_version": SCHEMA, "binding": dict(binding), "retained_file_bindings": _file_bindings(checkpoint_paths), "native_evidence": native, "original_error": str(error), "fresh_analysis_completed": False, "tail_completed": False, "tail_projected": False}
    proof["revision"] = _revision(proof)
    evidence_path = checkpoint_path.parent / "frontier_waiting" / (proof["revision"].split(":", 1)[1] + ".json")
    if evidence_path.exists():
        if json.loads(evidence_path.read_text(encoding="utf-8")) != proof:
            raise RuntimeError("market_frontier_wait_evidence_binding_invalid")
    else:
        _write(evidence_path, proof)
    _record_pointer(checkpoint_path, proof, evidence_path, market_revision)
    return MarketFrontierWaiting(str(error), proof=proof, evidence_path=evidence_path, reused=False, market_revision=market_revision)


def create_rebaseline_waiting(
    error: RuntimeError,
    *,
    outcome: Mapping[str, Any],
    validation: Mapping[str, Any],
    binding: Mapping[str, Any],
    previous_state: Mapping[str, Any],
    checkpoint_verified: bool,
    checkpoint_paths: Sequence[Path],
    checkpoint_path: Path,
    market_revision: str,
) -> MarketFrontierWaiting | None:
    """Turn a verified right-edge tail block during rule-change rebaseline into WAIT."""
    if not _rebaseline_eligible(binding, previous_state, checkpoint_verified):
        return None
    native = _rebaseline_tail_evidence(outcome, validation, previous_state)
    if native is None:
        return None
    proof_binding = dict(binding)
    # Bind waiting cache to physical L0 segments (not raw 1M bar clock) so
    # unchanged L0 segments do not burn 20+ min repeating the same blocked tail.
    proof_binding["market_input_revision"] = ""
    proof = {
        "schema_version": SCHEMA,
        "binding": proof_binding,
        "retained_file_bindings": _file_bindings(checkpoint_paths),
        "native_evidence": native,
        "original_error": str(error),
        "fresh_analysis_completed": False,
        "tail_completed": False,
        "tail_projected": False,
    }
    proof["revision"] = _revision(proof)
    evidence_path = checkpoint_path.parent / "frontier_waiting" / (proof["revision"].split(":", 1)[1] + ".json")
    if evidence_path.exists():
        if json.loads(evidence_path.read_text(encoding="utf-8")) != proof:
            raise RuntimeError("market_frontier_wait_evidence_binding_invalid")
    else:
        _write(evidence_path, proof)
    _record_pointer(checkpoint_path, proof, evidence_path, market_revision)
    return MarketFrontierWaiting(str(error), proof=proof, evidence_path=evidence_path, reused=False, market_revision=market_revision)


def load_waiting(*, binding: Mapping[str, Any], previous_state: Mapping[str, Any], checkpoint_verified: bool, checkpoint_paths: Sequence[Path], checkpoint_path: Path, market_revision: str) -> MarketFrontierWaiting | None:
    is_incremental = _eligible(binding, previous_state, checkpoint_verified)
    is_rebaseline = _rebaseline_eligible(binding, previous_state, checkpoint_verified)
    if (not is_incremental and not is_rebaseline) or not checkpoint_path.exists():
        return None
    expected_binding = dict(binding)
    if is_rebaseline:
        expected_binding["market_input_revision"] = ""
    pointer = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    pointer_core = {key: value for key, value in pointer.items() if key != "revision"}
    if pointer.get("schema_version") != SCHEMA or pointer.get("revision") != _revision(pointer_core):
        raise RuntimeError("market_frontier_wait_checkpoint_invalid")
    if pointer.get("binding") != expected_binding:
        return None
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(pointer.get("proof_revision") or "")):
        raise RuntimeError("market_frontier_wait_proof_revision_invalid")
    evidence_path = checkpoint_path.parent / "frontier_waiting" / (str(pointer["proof_revision"]).split(":", 1)[1] + ".json")
    if str(evidence_path) != pointer.get("proof_path"):
        raise RuntimeError("market_frontier_wait_evidence_path_invalid")
    proof = json.loads(evidence_path.read_text(encoding="utf-8"))
    core = {key: value for key, value in proof.items() if key != "revision"}
    if proof.get("revision") != pointer["proof_revision"] or proof.get("revision") != _revision(core) or proof.get("binding") != expected_binding:
        raise RuntimeError("market_frontier_wait_evidence_invalid")
    if proof.get("retained_file_bindings") != _file_bindings(checkpoint_paths):
        return None
    _record_pointer(checkpoint_path, proof, evidence_path, market_revision)
    return MarketFrontierWaiting(proof["original_error"], proof=proof, evidence_path=evidence_path, reused=True, market_revision=market_revision)


def clear_waiting(checkpoint_path: Path) -> None:
    """Remove only the live pointer; immutable evidence remains inspectable."""
    checkpoint_path.unlink(missing_ok=True)


def validate_waiting_result(row: Mapping[str, Any], *, output_root: Path) -> None:
    """A worker label alone cannot turn an execution error into a normal wait."""
    if not (row.get("status") == "waiting" and row.get("waiting") is True
            and row.get("ok") is False and row.get("fresh_analysis_completed") is False):
        raise RuntimeError("market_frontier_wait_result_invalid")
    if any(row.get(key) for key in ("broker_fatal", "broker_fatal_error", "timed_out", "configuration_failure", "timeout_phase")):
        raise RuntimeError("market_frontier_wait_contains_execution_failure")
    revision = str(row.get("waiting_evidence_revision") or "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", revision):
        raise RuntimeError("market_frontier_wait_result_revision_invalid")
    path = Path(str(row.get("waiting_evidence_path") or "")).resolve()
    path.relative_to(output_root.resolve())
    if path.parent.name != "frontier_waiting" or path.name != revision.split(":", 1)[1] + ".json":
        raise RuntimeError("market_frontier_wait_result_path_invalid")
    proof = json.loads(path.read_text(encoding="utf-8"))
    core = {key: value for key, value in proof.items() if key != "revision"}
    if not (proof.get("schema_version") == SCHEMA and proof.get("revision") == revision
            and _revision(core) == revision
            and proof.get("fresh_analysis_completed") is False
            and proof.get("tail_completed") is False and proof.get("tail_projected") is False
            and proof["native_evidence"]["symbol"] == row.get("symbol")
            and proof["native_evidence"]["base_level"] == row.get("base_level")
            and proof["binding"]["previous_state_revision"] == row.get("retained_state_revision")):
        raise RuntimeError("market_frontier_wait_result_evidence_invalid")
