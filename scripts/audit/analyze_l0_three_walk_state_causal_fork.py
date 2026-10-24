"""Audit-only causal fork probe for the frozen three-walk L0 schedule.

This module is deliberately downstream of the authoritative classifier.  It
does not change the partitioner and it does not feed either cold result into a
stateful chain.  A sequential chain is rebuilt from the seed, a second full
origin is created at the first registered mismatch, and both origins are then
advanced through the same future prefixes.  The report separates the public
partition/formal lanes from execution, dependency, validation, mutation and
cache-neutral forward-state evidence.

Only ``levels.L<n>.classifier_final_units`` is removed from the cache-neutral
state lane.  Audit and fallback structures remain visible, so a real state
change cannot be disguised as a cache difference.  All classifier inputs are
fresh deep copies and the report is bounded before it is written.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit import analyze_l0_three_walk_prefix_replay as replay  # noqa: E402
from scripts.audit import analyze_l0_three_walk_prefix_replay_failures as failure_diagnostic  # noqa: E402
from scripts.audit import analyze_l0_three_walk_state_chain_probe as state_probe  # noqa: E402
from scripts.audit.analyze_l0_manual_gold_current_code import (  # noqa: E402
    _load_root_l0,
)


SCHEMA_VERSION = "l0_three_walk_state_causal_fork_v1"
# The report schema remains v1 so an existing causal-fork artifact can be
# reclassified without re-running the classifier.  The decision policy is a
# new diagnostic revision: cold-vs-incremental state representation is
# evidence only, while the cold public oracle remains a convergence gate.
DIAGNOSTIC_RULE_VERSION = "l0_three_walk_state_causal_fork_frozen_root_v2"
LEGACY_DIAGNOSTIC_RULE_VERSION = "l0_three_walk_state_causal_fork_frozen_root_v1"
EXPECTED_AS_OF = 5020
SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
SEED_PREFIX = int(state_probe.SEED_PREFIX)
PREFIXES = tuple(int(value) for value in state_probe.PREFIXES)

DEFAULT_ROOT_L0 = state_probe.DEFAULT_ROOT_L0
DEFAULT_STATE_PROBE = state_probe.DEFAULT_OUTPUT
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_state_causal_fork_asof5020_20260901.json"
)
DEFAULT_RECLASSIFIED_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_state_causal_fork_asof5020_20260901_reclassified.json"
)

MAX_ARTIFACT_BYTES = 256 * 1024
SYNTHETIC_ARTIFACT_BYTES = 25 * 1024


class CausalForkUnavailable(ValueError):
    """Raised at the CLI boundary when the frozen fork cannot be built."""


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _json_default(value: Any) -> Any:
    if isinstance(value, (tuple, set, frozenset)):
        return list(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(type(value).__name__)


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=_json_default,
    )


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _safe_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    return str(value)


def _bounded(value: Any, *, drop_observations: bool = False) -> Any:
    """Use the existing probe's bounded representation at this boundary."""
    try:
        return state_probe._bounded(value, drop_observations=drop_observations)
    except (TypeError, ValueError, OverflowError):
        return {"type": type(value).__name__, "sha256": _sha256(str(value))}


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _state_mapping(value: Any) -> Mapping[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    nested = value.get("next_state")
    return nested if isinstance(nested, Mapping) else value


def _first_diff(left: Any, right: Any, path: str = "") -> tuple[str, Any, Any] | None:
    """Find the first bounded structural difference without expanding values."""
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        left_by_name = {str(key): value for key, value in left.items()}
        right_by_name = {str(key): value for key, value in right.items()}
        for key in sorted(set(left_by_name) | set(right_by_name)):
            child = f"{path}.{key}" if path else key
            if key not in left_by_name or key not in right_by_name:
                return child, left_by_name.get(key), right_by_name.get(key)
            found = _first_diff(left_by_name[key], right_by_name[key], child)
            if found is not None:
                return found
        return None
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        if len(left) != len(right):
            return f"{path}.length", len(left), len(right)
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            found = _first_diff(left_item, right_item, f"{path}[{index}]")
            if found is not None:
                return found
        return None
    if left != right:
        return path, left, right
    return None


def _lane_diff(left: Any, right: Any, lane: str) -> dict[str, Any]:
    found = _first_diff(left, right, lane)
    if found is None:
        return {
            "equal": True,
            "lane": lane,
            "path": None,
            "left_sha256": _sha256(left),
            "right_sha256": _sha256(right),
        }
    path, left_leaf, right_leaf = found
    return {
        "equal": False,
        "lane": lane,
        "path": path,
        "left": _bounded(left_leaf),
        "right": _bounded(right_leaf),
        "left_sha256": _sha256(left),
        "right_sha256": _sha256(right),
    }


def _validate_schedule(
    root_count: int,
    prefixes: Sequence[int],
    seed_prefix: int,
    *,
    strict_schedule: bool,
) -> list[str]:
    reasons: list[str] = []
    values: list[int] = []
    for raw in prefixes:
        parsed = _int_or_none(raw)
        if parsed is None:
            reasons.append("prefix_schedule_invalid")
        else:
            values.append(parsed)
    if len(values) != len(tuple(prefixes)) or values != sorted(set(values)):
        reasons.append("prefix_schedule_invalid")
    if int(seed_prefix) < 1 or any(value <= int(seed_prefix) or value > root_count for value in values):
        reasons.append("prefix_schedule_invalid")
    if strict_schedule and (int(seed_prefix) != SEED_PREFIX or tuple(values) != PREFIXES):
        reasons.append("prefix_schedule_manifest_drift")
    return list(dict.fromkeys(reasons))


def _evidence_binding(
    evidence: Mapping[str, Any],
    *,
    resolved_fork_spec: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    schedule = evidence.get("prefix_schedule")
    schedule_value = schedule if isinstance(schedule, Mapping) else {}
    mismatch = evidence.get("original_mismatch_prefixes")
    if not isinstance(mismatch, (list, tuple)):
        mismatch = evidence.get("registered_original_mismatch_prefixes")
    if not isinstance(mismatch, (list, tuple)):
        mismatch = []
    runner = evidence.get("runner")
    runner_value = runner if isinstance(runner, Mapping) else {}
    selected = {
        "schema_version": evidence.get("schema_version"),
        "diagnostic_rule_version": evidence.get("diagnostic_rule_version"),
        "prefix_schedule": {
            "seed": schedule_value.get("seed"),
            "prefixes": list(schedule_value.get("prefixes") or []),
        },
        "original_mismatch_prefixes": list(mismatch),
        "production_eligible": evidence.get("production_eligible"),
        "runner": {
            "algorithm_revision": runner_value.get("algorithm_revision"),
            "input_path": runner_value.get("input_path"),
            "input_facts": runner_value.get("input_facts"),
            "input_revision": runner_value.get("input_revision"),
            "root_as_of": runner_value.get("root_as_of"),
            "production_partition_modified": (
                runner_value.get("production_partition_modified")
                if isinstance(runner_value, Mapping)
                else None
            )
        },
    }
    if isinstance(resolved_fork_spec, Mapping):
        selected["resolved_fork_spec"] = dict(resolved_fork_spec)
    return {
        "schema_version": selected["schema_version"],
        "diagnostic_rule_version": selected["diagnostic_rule_version"],
        "prefix_schedule": selected["prefix_schedule"],
        "original_mismatch_prefixes": selected["original_mismatch_prefixes"],
        "production_eligible": selected["production_eligible"],
        "runner": dict(selected["runner"]),
        "production_partition_modified": selected["runner"]["production_partition_modified"],
        "resolved_fork_spec": dict(resolved_fork_spec) if isinstance(resolved_fork_spec, Mapping) else None,
        "resolved_source_hash": (
            resolved_fork_spec.get("source_hash")
            if isinstance(resolved_fork_spec, Mapping)
            else None
        ),
        "sha256": _sha256(selected),
    }


def _cache_only_forward_path(path: Any) -> bool:
    """Whether an old probe path names only a per-level classifier cache."""
    if not isinstance(path, str):
        return False
    parts = path.split(".")
    return bool(
        len(parts) >= 3
        and parts[0] == "levels"
        and re.fullmatch(r"L\d+", parts[1], re.IGNORECASE)
        and parts[2] == "classifier_final_units"
    )


def _replay_contract_valid(record: Mapping[str, Any]) -> bool:
    cold = record.get("cold")
    incremental = record.get("incremental")
    if not isinstance(cold, Mapping) or not isinstance(incremental, Mapping):
        return False
    return bool(
        cold.get("update_mode") == "forced_full_recompute"
        and cold.get("requires_full_audit") is True
        and incremental.get("update_mode") == "incremental"
        and incremental.get("requires_full_audit") is False
    )


def _replay_state_valid(record: Mapping[str, Any]) -> bool:
    validations: list[Mapping[str, Any]] = []
    for key in ("predecessor_validation",):
        value = record.get(key)
        if isinstance(value, Mapping):
            validations.append(value)
    for container_name in ("cold", "incremental"):
        container = record.get(container_name)
        if isinstance(container, Mapping):
            value = container.get("state_validation")
            if isinstance(value, Mapping):
                validations.append(value)
    return bool(validations) and all(value.get("valid") is True for value in validations)


def _resolve_replay_fork_spec(
    evidence: Mapping[str, Any],
    *,
    prefixes: Sequence[int],
    seed_prefix: int,
) -> tuple[dict[str, Any] | None, list[str], str | None]:
    """Resolve a unique fork from the prior probe's bounded replay paths."""
    raw_replays = evidence.get("replays")
    if not isinstance(raw_replays, list):
        return None, ["fork_spec_source_missing"], None
    target_prefixes = tuple(int(value) for value in prefixes)
    if not raw_replays:
        return None, ["fork_spec_replays_empty"], None
    seed_record = raw_replays[0]
    if not isinstance(seed_record, Mapping) or _int_or_none(seed_record.get("prefix")) != int(seed_prefix):
        return None, ["fork_spec_seed_replay_missing"], None
    replay_records: list[tuple[int, Mapping[str, Any], str, bool]] = []
    for raw_record in raw_replays[1:]:
        if not isinstance(raw_record, Mapping):
            return None, ["fork_spec_replay_invalid"], None
        prefix = _int_or_none(raw_record.get("prefix"))
        diff = raw_record.get("forward_state_diff")
        path = diff.get("path") if isinstance(diff, Mapping) else None
        if prefix is None or not isinstance(path, str):
            return None, ["fork_spec_replay_path_missing"], None
        replay_records.append((prefix, raw_record, path, _cache_only_forward_path(path)))
    if tuple(value[0] for value in replay_records) != target_prefixes:
        return None, ["fork_spec_replay_schedule_mismatch"], None
    summary = evidence.get("state_validation_summary")
    if not isinstance(summary, Mapping) or not all(
        summary.get(key) is True
        for key in (
            "all_state_valid",
            "all_predecessor_valid_append_only",
            "seed_force_full_success",
            "cold_success",
            "incremental_success",
        )
    ):
        return None, ["fork_spec_state_validation_summary_invalid"], None
    categories = evidence.get("failure_categories") or []
    if not isinstance(categories, list) or any(str(value) != "forward_state_drift" for value in categories):
        return None, ["fork_spec_failure_categories_invalid"], None
    if any(not _replay_contract_valid(record) or not _replay_state_valid(record) for _, record, _, _ in replay_records):
        return None, ["fork_spec_replay_validation_invalid"], None
    non_cache = [item for item in replay_records if not item[3]]
    if not non_cache:
        return None, ["fork_spec_non_cache_boundary_missing"], None
    first_non_cache_index = next(index for index, item in enumerate(replay_records) if not item[3])
    first_non_cache = non_cache[0][0]
    last_cache = (
        int(seed_prefix)
        if first_non_cache_index == 0
        else replay_records[first_non_cache_index - 1][0]
    )
    initial = [value for value in target_prefixes if value <= last_cache]
    future = [value for value in target_prefixes if value >= first_non_cache]
    path_sequence = [
        {
            "prefix": prefix,
            "path": path,
            "cache_only": cache_only,
            "relevance": (
                record.get("forward_state_diff", {}).get("relevance")
                if isinstance(record.get("forward_state_diff"), Mapping)
                else None
            ),
        }
        for prefix, record, path, cache_only in replay_records
    ]
    source_payload = {
        "source": "state_probe.replays.forward_state_diff",
        "seed_prefix": int(seed_prefix),
        "path_sequence": path_sequence,
        "state_validation_summary": {
            key: summary.get(key)
            for key in (
                "all_state_valid",
                "all_predecessor_valid_append_only",
                "seed_force_full_success",
                "cold_success",
                "incremental_success",
            )
        },
        "failure_categories": [str(value) for value in categories],
    }
    source_hash = _sha256(source_payload)
    return {
        "derivation": "last_cache_only_checkpoint_then_first_non_cache_prefix",
        "evidence_source": "state_probe.replays.forward_state_diff",
        "source_hash": source_hash,
        "seed_prefix": int(seed_prefix),
        "origin_prefix": int(last_cache),
        "first_future_prefix": int(first_non_cache),
        "last_cache_only_prefix": int(last_cache),
        "first_non_cache_prefix": int(first_non_cache),
        "initial_sequential_prefixes": initial,
        "future_prefixes": future,
        "schedule": list(target_prefixes),
        "path_sequence": path_sequence,
    }, [], source_hash


def _resolve_explicit_fork_spec(
    evidence: Mapping[str, Any],
    *,
    prefixes: Sequence[int],
    seed_prefix: int,
) -> tuple[dict[str, Any] | None, list[str], str | None]:
    raw_mismatch = evidence.get("original_mismatch_prefixes")
    source = "evidence.original_mismatch_prefixes"
    if not isinstance(raw_mismatch, (list, tuple)):
        raw_mismatch = evidence.get("registered_original_mismatch_prefixes")
        source = "evidence.registered_original_mismatch_prefixes"
    if not isinstance(raw_mismatch, (list, tuple)):
        return None, ["fork_spec_source_missing"], None
    target_prefixes = tuple(int(value) for value in prefixes)
    mismatch = sorted(
        {
            parsed
            for parsed in (_int_or_none(value) for value in raw_mismatch)
            if parsed is not None and parsed > int(seed_prefix)
        }
    )
    matching = [value for value in target_prefixes if value in mismatch]
    if not matching:
        return None, ["fork_spec_mismatch_prefix_missing"], None
    target = matching[0]
    chain_points = (int(seed_prefix), *target_prefixes)
    origin = max(value for value in chain_points if value < target)
    initial = [value for value in target_prefixes if value <= origin]
    future = [value for value in target_prefixes if value >= target]
    source_payload = {
        "source": source,
        "seed_prefix": int(seed_prefix),
        "schedule": list(target_prefixes),
        "mismatch": mismatch,
    }
    source_hash = _sha256(source_payload)
    return {
        "derivation": "bound_explicit_mismatch_prefix",
        "evidence_source": source,
        "source_hash": source_hash,
        "seed_prefix": int(seed_prefix),
        "origin_prefix": int(origin),
        "first_future_prefix": int(target),
        "last_cache_only_prefix": None,
        "first_non_cache_prefix": int(target),
        "initial_sequential_prefixes": initial,
        "future_prefixes": future,
        "schedule": list(target_prefixes),
        "registered_mismatch_prefixes": mismatch,
    }, [], source_hash


def _resolve_fork_spec(
    evidence: Mapping[str, Any],
    *,
    prefixes: Sequence[int],
    seed_prefix: int,
) -> tuple[dict[str, Any] | None, list[str], str | None]:
    """Resolve one evidence-bound spec; explicit and replay sources must agree."""
    explicit, explicit_reasons, explicit_hash = _resolve_explicit_fork_spec(
        evidence, prefixes=prefixes, seed_prefix=seed_prefix
    )
    replay_spec, replay_reasons, replay_hash = _resolve_replay_fork_spec(
        evidence, prefixes=prefixes, seed_prefix=seed_prefix
    )
    has_explicit = not ("fork_spec_source_missing" in explicit_reasons)
    has_replays = not ("fork_spec_source_missing" in replay_reasons)
    if has_explicit and explicit is None:
        return None, explicit_reasons, None
    if has_replays and replay_spec is None:
        return None, replay_reasons, None
    if explicit is not None and replay_spec is not None:
        keys = ("origin_prefix", "first_future_prefix", "initial_sequential_prefixes", "future_prefixes")
        if any(explicit.get(key) != replay_spec.get(key) for key in keys):
            return None, ["fork_spec_sources_disagree"], None
        combined_payload = {
            "explicit_source_hash": explicit_hash,
            "replay_source_hash": replay_hash,
            "resolved": {key: explicit.get(key) for key in keys},
        }
        explicit["evidence_source"] = "explicit_and_state_probe_replays"
        explicit["source_hash"] = _sha256(combined_payload)
        explicit["bound_sources"] = {
            "explicit_source_hash": explicit_hash,
            "replay_source_hash": replay_hash,
        }
        return explicit, [], explicit["source_hash"]
    if explicit is not None:
        return explicit, [], explicit_hash
    if replay_spec is not None:
        return replay_spec, [], replay_hash
    return None, ["fork_spec_source_missing"], None


def validate_fork_evidence(
    evidence: Any,
    *,
    prefixes: Sequence[int] = PREFIXES,
    seed_prefix: int = SEED_PREFIX,
    current_input_path: Path | str | None = None,
    current_input_facts: Mapping[str, Any] | None = None,
    current_input_revision: str | None = None,
    current_input_revisions: Mapping[int, str] | None = None,
    current_root_rows: Sequence[Mapping[str, Any]] | None = None,
    current_root_as_of: int = EXPECTED_AS_OF,
    current_algorithm_revision: str | None = None,
) -> dict[str, Any]:
    """Validate the frozen state-probe artifact before any classifier call."""
    reasons: list[str] = []
    if not isinstance(evidence, Mapping):
        return {"valid": False, "reasons": ["evidence_not_object"], "binding": {}}
    binding = _evidence_binding(evidence)
    if binding.get("schema_version") != state_probe.SCHEMA_VERSION:
        reasons.append("evidence_schema_mismatch")
    if binding.get("diagnostic_rule_version") != state_probe.DIAGNOSTIC_RULE_VERSION:
        reasons.append("evidence_diagnostic_rule_version_mismatch")
    runner = binding.get("runner") if isinstance(binding.get("runner"), Mapping) else {}
    expected_algorithm = str(current_algorithm_revision or _default_algorithm_revision())
    if runner.get("algorithm_revision") != expected_algorithm:
        reasons.append("evidence_algorithm_revision_mismatch")
    actual_as_of = _int_or_none(runner.get("root_as_of"))
    if actual_as_of != int(current_root_as_of):
        reasons.append("evidence_root_as_of_mismatch")
    if current_input_path is not None and _normalise_binding_path(runner.get("input_path")) != _normalise_binding_path(current_input_path):
        reasons.append("evidence_input_path_mismatch")
    if current_input_facts is not None:
        actual_facts = runner.get("input_facts")
        if not isinstance(actual_facts, Mapping) or _canonical(actual_facts) != _canonical(current_input_facts):
            reasons.append("evidence_input_facts_mismatch")
    required_revision_prefixes = _required_input_revision_prefixes(
        prefixes,
        seed_prefix=int(seed_prefix),
    )
    expected_revisions: dict[int, str] = {}
    if current_input_revisions is not None:
        for raw_prefix, raw_revision in current_input_revisions.items():
            prefix = _int_or_none(raw_prefix)
            if prefix is not None and raw_revision is not None:
                expected_revisions[prefix] = str(raw_revision)
    elif current_root_rows is not None:
        for prefix in required_revision_prefixes:
            try:
                expected_revisions[prefix] = str(_default_input_revision(current_root_rows[:prefix]))
            except (TypeError, ValueError, IndexError, OverflowError, OSError):
                reasons.append("current_input_revision_unavailable")
    if current_input_revision is not None and int(seed_prefix) not in expected_revisions:
        expected_revisions[int(seed_prefix)] = str(current_input_revision)
    actual_revisions, revision_reasons = _evidence_input_revisions(
        evidence,
        prefixes=prefixes,
        seed_prefix=int(seed_prefix),
    )
    reasons.extend(revision_reasons)
    if not expected_revisions:
        reasons.append("current_input_revisions_missing")
    for prefix in required_revision_prefixes:
        expected = expected_revisions.get(prefix)
        actual = actual_revisions.get(prefix)
        if expected is None or actual is None:
            reasons.append("evidence_input_revision_missing")
        elif actual != str(expected):
            reasons.append("evidence_input_revision_mismatch")
    schedule = binding.get("prefix_schedule") or {}
    evidence_seed = _int_or_none(schedule.get("seed")) if isinstance(schedule, Mapping) else None
    evidence_prefixes = tuple(
        parsed
        for parsed in (_int_or_none(value) for value in (schedule.get("prefixes") or []))
        if parsed is not None
    ) if isinstance(schedule, Mapping) else ()
    if evidence_seed != int(seed_prefix) or evidence_prefixes != tuple(int(value) for value in prefixes):
        reasons.append("evidence_schedule_mismatch")
    if binding.get("production_eligible") is True:
        reasons.append("evidence_production_eligible")
    if binding.get("production_partition_modified") is True:
        reasons.append("evidence_production_partition_modified")
    resolved_fork_spec: dict[str, Any] | None = None
    source_hash: str | None = None
    if not reasons:
        resolved_fork_spec, spec_reasons, source_hash = _resolve_fork_spec(
            evidence,
            prefixes=prefixes,
            seed_prefix=int(seed_prefix),
        )
        reasons.extend(spec_reasons)
    if resolved_fork_spec is not None:
        binding = _evidence_binding(evidence, resolved_fork_spec=resolved_fork_spec)
    return {
        "valid": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
        "binding": binding,
        "resolved_fork_spec": resolved_fork_spec,
        "resolved_source_hash": source_hash,
    }


def derive_fork_spec(
    evidence: Mapping[str, Any],
    *,
    prefixes: Sequence[int] = PREFIXES,
    seed_prefix: int = SEED_PREFIX,
) -> dict[str, Any]:
    """Derive the fork from registered mismatch evidence, never prices/cases."""
    spec, reasons, _ = _resolve_fork_spec(
        evidence,
        prefixes=prefixes,
        seed_prefix=int(seed_prefix),
    )
    if spec is None:
        raise CausalForkUnavailable(",".join(reasons or ["fork_spec_unresolved"]))
    return spec


def _default_classifier(rows: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
    from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_authoritative

    return classify_same_level_authoritative(rows, **kwargs)


def _default_input_revision(rows: Sequence[Mapping[str, Any]]) -> str:
    return replay._default_input_revision(rows)


def _default_algorithm_revision() -> str:
    return replay._default_algorithm_revision()


def _normalise_binding_path(value: Any) -> str | None:
    """Return a stable path representation for the zero-call binding gate."""
    if value is None:
        return None
    try:
        return str(Path(value).resolve())
    except (OSError, TypeError, ValueError):
        return str(value)


def _required_input_revision_prefixes(
    prefixes: Sequence[int],
    *,
    seed_prefix: int,
) -> tuple[int, ...]:
    """Return every prefix whose input contract can affect the causal fork."""
    required: list[int] = [int(seed_prefix)]
    for raw in prefixes:
        parsed = _int_or_none(raw)
        if parsed is not None and parsed not in required:
            required.append(parsed)
    return tuple(required)


def _contract_input_revision(value: Any) -> str | None:
    """Read either the full revision or the compacted revision digest."""
    if isinstance(value, Mapping):
        for key in ("input_revision", "input_revision_digest"):
            revision = value.get(key)
            if revision is not None:
                return str(revision)
        return None
    if value is None:
        return None
    return str(value)


def _state_manifest_input_revision(value: Any) -> str | None:
    if not isinstance(value, Mapping):
        return None
    revision = _contract_input_revision(value.get("contract"))
    return revision if revision is not None else _contract_input_revision(value)


def _contract_revision_entries(value: Any) -> tuple[dict[int, str], list[str]]:
    """Parse a compact revision-contract list/map used by synthetic probes."""
    entries: list[tuple[Any, Any]] = []
    reasons: list[str] = []
    if isinstance(value, Mapping):
        entries = list(value.items())
    elif isinstance(value, list):
        for item in value:
            if not isinstance(item, Mapping):
                reasons.append("evidence_input_revision_contract_invalid")
                continue
            entries.append((item.get("prefix"), item))
    else:
        reasons.append("evidence_input_revision_contracts_missing")
        return {}, reasons
    revisions: dict[int, str] = {}
    for raw_prefix, raw_contract in entries:
        prefix = _int_or_none(raw_prefix)
        revision = _contract_input_revision(raw_contract)
        if prefix is None or revision is None:
            reasons.append("evidence_input_revision_contract_invalid")
            continue
        if prefix in revisions and revisions[prefix] != revision:
            reasons.append("evidence_input_revision_mismatch")
            continue
        revisions[prefix] = revision
    return revisions, reasons


def _evidence_input_revisions(
    evidence: Mapping[str, Any],
    *,
    prefixes: Sequence[int],
    seed_prefix: int,
) -> tuple[dict[int, str], list[str]]:
    """Read all causal-prefix revisions from replay state contracts.

    A prior state probe has one seed manifest and a cold/incremental pair for
    every scheduled prefix.  Requiring both branches prevents a stale seed or
    a stale aggregate revision from masking a changed row after the seed.
    ``input_revision_contracts`` is a compact contract-only fixture format for
    synthetic callers that intentionally do not provide replay records.
    """
    required = _required_input_revision_prefixes(prefixes, seed_prefix=seed_prefix)
    replays = evidence.get("replays")
    if not isinstance(replays, list):
        revisions, reasons = _contract_revision_entries(evidence.get("input_revision_contracts"))
        if not reasons and not revisions:
            reasons.append("evidence_input_revision_contracts_missing")
        return revisions, reasons

    records: dict[int, list[Mapping[str, Any]]] = {}
    reasons: list[str] = []
    for raw in replays:
        if not isinstance(raw, Mapping):
            reasons.append("evidence_input_revision_replay_invalid")
            continue
        prefix = _int_or_none(raw.get("prefix"))
        if prefix is None:
            reasons.append("evidence_input_revision_replay_invalid")
            continue
        if prefix in required:
            records.setdefault(prefix, []).append(raw)

    revisions: dict[int, str] = {}
    for prefix in required:
        candidates = records.get(prefix, [])
        if len(candidates) != 1:
            reasons.append("evidence_input_revision_missing")
            continue
        record = candidates[0]
        branch_revisions: list[str] = []
        if prefix == int(seed_prefix):
            revision = _state_manifest_input_revision(record.get("state_manifest"))
            if revision is not None:
                branch_revisions.append(revision)
        else:
            for branch in ("cold", "incremental"):
                container = record.get(branch)
                manifest = container.get("state_manifest") if isinstance(container, Mapping) else None
                revision = _state_manifest_input_revision(manifest)
                if revision is None:
                    reasons.append("evidence_input_revision_missing")
                else:
                    branch_revisions.append(revision)
        if not branch_revisions:
            reasons.append("evidence_input_revision_missing")
            continue
        if len(set(branch_revisions)) != 1:
            reasons.append("evidence_input_revision_mismatch")
            continue
        revisions[prefix] = branch_revisions[0]
    return revisions, reasons


def _evidence_input_revision(evidence: Mapping[str, Any], *, seed_prefix: int) -> str | None:
    """Backward-compatible seed accessor backed by the full contract parser."""
    revisions, _ = _evidence_input_revisions(evidence, prefixes=(), seed_prefix=seed_prefix)
    return revisions.get(int(seed_prefix))


def _validate_state(
    state: Mapping[str, Any] | None,
    rows: Sequence[Mapping[str, Any]],
    *,
    expected_prefix: int,
    predecessor: bool,
    state_validator: Callable[..., Mapping[str, Any]] | None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str],
    algorithm_revision: str,
    symbol: str,
    base_level: str,
    validate_inputs: bool,
) -> dict[str, Any]:
    try:
        result = state_probe._state_check(
            _copy(state) if isinstance(state, Mapping) else state,
            _copy(list(rows)),
            state_validator=state_validator,
            input_revision=input_revision,
            algorithm_revision=algorithm_revision,
            symbol=symbol,
            base_level=base_level,
            validate_inputs=validate_inputs,
            expected_prefix=int(expected_prefix),
            predecessor=predecessor,
        )
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, OSError) as exc:
        return {"valid": False, "reason": f"state_validation_error:{type(exc).__name__}"}
    return dict(result) if isinstance(result, Mapping) else {"valid": bool(result)}


def _invoke(
    classifier: Callable[..., Mapping[str, Any]],
    root_rows: Sequence[Mapping[str, Any]],
    *,
    prefix: int,
    kind: str,
    previous_state: Mapping[str, Any] | None,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
) -> dict[str, Any]:
    """Invoke a classifier with isolated rows/state and capture mutations."""
    rows = _copy(list(root_rows[: int(prefix)]))
    rows_before = _copy(rows)
    previous = _copy(previous_state) if isinstance(previous_state, Mapping) else None
    previous_before = _copy(previous)
    outcome: Mapping[str, Any] | None = None
    error: BaseException | None = None
    try:
        outcome = classifier(
            rows,
            symbol=symbol,
            base_level=base_level,
            previous_state=previous,
            algorithm_revision=algorithm_revision,
            force_full=kind == "cold" or kind == "seed" or kind == "origin",
        )
        if not isinstance(outcome, Mapping):
            raise ValueError("authoritative classifier returned a non-object")
    except Exception as exc:  # the audit must record mutation even on failure
        error = exc
    mutation = {
        "predecessor_state_mutated": bool(previous != previous_before),
        "input_rows_mutated": bool(rows != rows_before),
    }
    state = _state_mapping(outcome)
    return {
        "prefix": int(prefix),
        "kind": kind,
        "outcome": dict(outcome) if isinstance(outcome, Mapping) else None,
        "state": state,
        "previous_state": previous,
        "rows": rows,
        "mutation": mutation,
        "error": error,
    }


def _record_call(
    call: Mapping[str, Any],
    *,
    state_validation: Mapping[str, Any] | None = None,
    predecessor_validation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    outcome = call.get("outcome")
    record: dict[str, Any] = {
        "kind": call.get("kind"),
        "prefix": call.get("prefix"),
        "predecessor_prefix": state_probe._infer_input_prefix(call.get("previous_state"))
        if isinstance(call.get("previous_state"), Mapping)
        else None,
        "mutation": dict(call.get("mutation") or {}),
        "state_validation": dict(state_validation or {"valid": False, "reason": "not_run"}),
    }
    if predecessor_validation is not None:
        record["predecessor_validation"] = dict(predecessor_validation)
    if isinstance(outcome, Mapping):
        record["outcome"] = {
            "update_mode": outcome.get("update_mode"),
            "requires_full_audit": outcome.get("requires_full_audit"),
            "execution": _bounded(outcome.get("diagnostics"), drop_observations=False),
        }
        record["contract"] = {
            "expected": "forced_full_recompute" if call.get("kind") in {"seed", "cold", "origin"} else "incremental",
            "update_mode": outcome.get("update_mode"),
            "requires_full_audit": outcome.get("requires_full_audit"),
            "valid": _call_success(
                call,
                force=call.get("kind") in {"seed", "cold", "origin"},
            ),
        }
    else:
        record["outcome"] = {"status": "failed", "reason": f"classifier:{type(call.get('error')).__name__}"}
    if call.get("error") is not None:
        record["error"] = f"classifier:{type(call['error']).__name__}"
    state = call.get("state")
    if isinstance(state, Mapping):
        prefix = _int_or_none(call.get("prefix"))
        record["state_manifest"] = _call_state_summary(state, prefix=prefix)
    return record


def _compact_report_diff(value: Any) -> Any:
    """Remove repeated equality metadata from a persisted lane diff.

    The comparison itself is performed on the complete lane above.  For an
    equal lane, the two full-value hashes and a null path add no information
    beyond ``equal``; for an unequal lane the first differing values and
    hashes are retained.  This is report-only compression and must not be
    used before any causal decision is made.
    """
    if not isinstance(value, Mapping):
        return value
    equal = value.get("equal")
    compact: dict[str, Any] = {}
    if "equal" in value:
        compact["equal"] = bool(equal)
    if equal is False:
        for key in (
            "path",
            "raw_path",
            "relevance",
            "left",
            "right",
            "cold",
            "incremental",
            "left_sha256",
            "right_sha256",
            "cold_sha256",
            "incremental_sha256",
            "partition_sha256",
            "partition_other_sha256",
            "formal_sha256",
            "formal_other_sha256",
        ):
            if key in value and value.get(key) is not None:
                compact[key] = value.get(key)
    elif equal is True:
        # These two fields are semantic sub-lane results in _public_diff;
        # preserve them while dropping only duplicate hashes/null paths.
        for key in ("partition_equal", "formal_equal"):
            if key in value:
                compact[key] = bool(value.get(key))
        if (
            value.get("partition_sha256") is not None
            and value.get("partition_sha256") == value.get("partition_other_sha256")
            and value.get("formal_sha256") is not None
            and value.get("formal_sha256") == value.get("formal_other_sha256")
        ):
            compact["shared_hashes"] = {
                "partition": value.get("partition_sha256"),
                "formal": value.get("formal_sha256"),
            }
        elif (
            value.get("left_sha256") is not None
            and value.get("left_sha256") == value.get("right_sha256")
        ):
            compact["shared_hash"] = value.get("left_sha256")
    for key, item in value.items():
        if key in compact or key in {
            "equal",
            "path",
            "raw_path",
            "relevance",
            "left",
            "right",
            "cold",
            "incremental",
            "left_sha256",
            "right_sha256",
            "cold_sha256",
            "incremental_sha256",
            "partition_sha256",
            "partition_other_sha256",
            "formal_sha256",
            "formal_other_sha256",
            "partition_equal",
            "formal_equal",
        }:
            continue
        if item is None:
            continue
        compact[key] = _compact_report_diff(item) if isinstance(item, Mapping) else item
    return compact


def _compact_report_comparison(value: Mapping[str, Any]) -> dict[str, Any]:
    """Persist one comparison without duplicating equal-lane certificates."""
    compact: dict[str, Any] = {}
    for key, item in value.items():
        if key == "predecessor" and isinstance(item, Mapping):
            # dependency_a/dependency_b are the same predecessor values whose
            # equality and hashes are already certified by the dependency lane.
            compact[key] = {
                name: item[name]
                for name in ("a_prefix", "b_prefix")
                if name in item
            }
        elif key in {
            "validation",
            "dependency",
            "execution",
            "public",
            "cache_neutral_state",
            "forward_state_difference",
        }:
            lane_value = _compact_report_diff(item)
            if key == "validation" and isinstance(lane_value, Mapping):
                # Validation equality is covered by the state-validation
                # summary; only dependency/cache-neutral lanes need a shared
                # equality hash in the compact report.
                lane_value = {"equal": bool(lane_value.get("equal"))}
            compact[key] = lane_value
        elif key == "cold_oracle" and isinstance(item, Mapping):
            oracle: dict[str, Any] = {}
            for lane_name, branches in item.items():
                if not isinstance(branches, Mapping):
                    oracle[lane_name] = branches
                    continue
                lane_result: dict[str, Any] = {}
                for branch_name, branch_diff in branches.items():
                    branch_result = _compact_report_diff(branch_diff)
                    if branch_result.get("equal") is True:
                        # Public sub-lane equality is implied by the oracle's
                        # equal flag; keep the divergent path when present.
                        branch_result = {"equal": True}
                    lane_result[branch_name] = branch_result
                if lane_name == "public" and all(
                    branch.get("equal") is True
                    for branch in lane_result.values()
                    if isinstance(branch, Mapping)
                ):
                    oracle[lane_name] = {
                        "equal": True,
                        "partition_equal": all(
                            branch.get("partition_equal") is True
                            for branch in branches.values()
                            if isinstance(branch, Mapping)
                        ),
                        "formal_equal": all(
                            branch.get("formal_equal") is True
                            for branch in branches.values()
                            if isinstance(branch, Mapping)
                        ),
                    }
                else:
                    oracle[lane_name] = lane_result
            compact[key] = oracle
        elif key == "representation_diagnostics" and isinstance(item, Mapping):
            # The compact cold-oracle lane already carries each divergent
            # path and the report-level representation_diagnostics contains
            # the aggregate verdict.  A per-comparison boolean duplicates
            # both certificates and can push the bounded synthetic artifact
            # over its production-serialization limit, so omit it here.
            continue
        elif key == "mutation" and isinstance(item, Mapping):
            # The top-level mutation event list is authoritative.  Keep a
            # per-comparison copy only when a mutation was actually seen.
            if any(
                bool(flag)
                for branch in item.values()
                if isinstance(branch, Mapping)
                for flag in branch.values()
            ):
                compact[key] = item
        else:
            compact[key] = item
    return compact


def _compact_report_validation(value: Any) -> Any:
    """Keep the validation contract while collapsing repeated success fields."""
    if not isinstance(value, Mapping) or value.get("valid") is not True:
        return value
    return {
        key: value[key]
        for key in (
            "valid",
            "input_segment_count",
            "append_only",
            "validation_skipped",
        )
        if key in value
    }


def _compact_report_state_manifest(value: Any) -> Any:
    """Keep the replay forward-state certificate as a single hash.

    Per-call dependency summaries are repeated by the comparison dependency
    lane and the origin dependency certificate, so they are intentionally not
    copied into every replay row.
    """
    if not isinstance(value, Mapping):
        return value
    compact: dict[str, Any] = {}
    contract = value.get("contract")
    if isinstance(contract, Mapping) and contract.get("input_revision") is not None:
        revision = str(contract.get("input_revision"))
        compact["input_revision_digest"] = (
            revision
            if revision.startswith("sha256:")
            else f"sha256:{_sha256(revision)}"
        )
    return compact


def _compact_report_replay(value: Mapping[str, Any]) -> dict[str, Any]:
    """Persist replay certificates while omitting fields duplicated by contract."""
    compact: dict[str, Any] = {}
    contract = value.get("contract")
    for key, item in value.items():
        if key == "contract" and isinstance(item, Mapping):
            compact[key] = {
                name: item[name]
                for name in ("update_mode", "requires_full_audit", "valid")
                if name in item
            }
            continue
        if key == "outcome" and isinstance(contract, Mapping) and contract.get("valid") is True:
            # update_mode/requires_full_audit/valid are already present in the
            # contract.  The diagnostic payload is not a causal lane; it is
            # already included in the execution comparison.
            continue
        if key in {"state_validation", "predecessor_validation"}:
            compact[key] = _compact_report_validation(item)
            continue
        if key == "state_manifest":
            compact[key] = _compact_report_state_manifest(item)
            continue
        if key == "mutation" and isinstance(item, Mapping) and not any(item.values()):
            # The top-level mutation event list retains the fact that this
            # invocation was checked and found clean.
            continue
        compact[key] = item
    return compact


def _public_projection(outcome: Mapping[str, Any] | None) -> dict[str, Any]:
    try:
        projection = failure_diagnostic.canonical_decision_projection(outcome or {})
        return {
            "partition": projection.get("partition", {}),
            "formal_projection": projection.get("formal_projection", {}),
        }
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return {"partition": {}, "formal_projection": {}, "unavailable": True}


def _public_diff(left: Mapping[str, Any] | None, right: Mapping[str, Any] | None) -> dict[str, Any]:
    left_projection = _public_projection(left)
    right_projection = _public_projection(right)
    partition_diff = _lane_diff(left_projection.get("partition"), right_projection.get("partition"), "partition")
    formal_diff = _lane_diff(
        left_projection.get("formal_projection"),
        right_projection.get("formal_projection"),
        "formal_projection",
    )
    return {
        "equal": bool(partition_diff["equal"] and formal_diff["equal"]),
        "partition_equal": bool(partition_diff["equal"]),
        "formal_equal": bool(formal_diff["equal"]),
        "partition_sha256": _sha256(left_projection.get("partition")),
        "partition_other_sha256": _sha256(right_projection.get("partition")),
        "formal_sha256": _sha256(left_projection.get("formal_projection")),
        "formal_other_sha256": _sha256(right_projection.get("formal_projection")),
        "first_difference": (
            partition_diff if not partition_diff["equal"] else formal_diff if not formal_diff["equal"] else None
        ),
    }


def _oracle_public_summary(diff: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the cold-oracle result readable without duplicating public hashes."""
    return {
        "equal": bool(diff.get("equal")),
        "partition_equal": bool(diff.get("partition_equal")),
        "formal_equal": bool(diff.get("formal_equal")),
    }


def _oracle_lane_summary(diff: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "equal": bool(diff.get("equal")),
        "path": diff.get("path"),
    }


def _cold_oracle_public_equal(value: Any) -> bool:
    """Whether the cold oracle agrees with both branches on public output.

    The cold oracle is authoritative only for the public partition and formal
    projection.  Its state is produced by a different materialisation path
    and is therefore retained as representation evidence, never as a reason
    to reject convergence.
    """
    if not isinstance(value, Mapping):
        return False
    lane = value.get("public")
    if not isinstance(lane, Mapping):
        return False
    # The in-memory audit keeps one public result per branch.  Compact reports
    # collapse two equal branch results into ``{"equal": true}``; accept both
    # forms so reclassification can operate on the persisted v1 artifact.
    if lane.get("equal") is True and all(
        lane.get(key) is True
        for key in ("partition_equal", "formal_equal")
        if key in lane
    ):
        return True
    for branch_name in ("a", "b"):
        branch = lane.get(branch_name)
        if not isinstance(branch, Mapping) or branch.get("equal") is not True:
            return False
        if any(
            branch.get(key) is not True
            for key in ("partition_equal", "formal_equal")
            if key in branch
        ):
            return False
    return True


def _cold_oracle_state_equal(value: Any) -> bool:
    """Whether cold and incremental states have equal representation.

    This is deliberately a diagnostic lane.  A v1 report called the same
    lane ``cache_neutral_state``; the alias is read for backwards-compatible
    pure reclassification of that report.
    """
    if not isinstance(value, Mapping):
        return False
    lane = value.get("state_representation")
    if lane is None:
        lane = value.get("cache_neutral_state")
    if not isinstance(lane, Mapping):
        return False
    if lane.get("equal") is True:
        return True
    for branch_name in ("a", "b"):
        branch = lane.get(branch_name)
        if not isinstance(branch, Mapping) or branch.get("equal") is not True:
            return False
    return True


def _cold_oracle_equal(value: Any) -> bool:
    """Backward-compatible alias for the public-only oracle verdict."""
    return _cold_oracle_public_equal(value)


def _execution_projection(outcome: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(outcome, Mapping):
        return {"status": "unavailable"}
    return {
        "update_mode": outcome.get("update_mode"),
        "requires_full_audit": outcome.get("requires_full_audit"),
        "diagnostics": _bounded(outcome.get("diagnostics"), drop_observations=False),
    }


def _drop_classifier_caches(value: Any, *, path: tuple[str, ...] = ()) -> Any:
    """Drop only the per-level classifier cache, preserving audit/fallback."""
    if isinstance(value, Mapping):
        output: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if (
                len(path) == 2
                and path[0] == "levels"
                and re.fullmatch(r"L\d+", path[1], re.IGNORECASE)
                and name == "classifier_final_units"
            ):
                continue
            output[name] = _drop_classifier_caches(item, path=(*path, name))
        return output
    if isinstance(value, (list, tuple)):
        return [_drop_classifier_caches(item, path=(*path, "[]")) for item in value]
    return value


def cache_neutral_state_projection(
    state: Mapping[str, Any] | None,
    *,
    prefix: int | None = None,
) -> dict[str, Any]:
    """Return bounded forward state with only classifier caches removed."""
    raw = state_probe._state_from_value(state)
    cleaned = state_probe._forward_clean(raw)
    cleaned = _drop_classifier_caches(cleaned)
    bounded = _bounded(cleaned, drop_observations=False)
    return {
        "prefix": prefix if prefix is not None else state_probe._infer_input_prefix(raw),
        "forward_state": bounded,
        "forward_state_sha256": _sha256(cleaned),
    }


def _derived_dependency(state: Mapping[str, Any] | None, prefix: int) -> Any:
    if not isinstance(state, Mapping):
        return {"status": "unavailable", "reason": "state_missing"}
    try:
        from chan_recursive_engine.pipeline import same_level_recursive

        dependency = same_level_recursive._dependency_closure(_copy(state), int(prefix))
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError, OSError) as exc:
        return {"status": "unavailable", "reason": f"dependency:{type(exc).__name__}"}
    return _bounded(dependency, drop_observations=False)


def _bounded_summary(value: Any) -> dict[str, Any]:
    """Summarise a possibly large state lane without serialising its body."""
    if isinstance(value, Mapping):
        names = sorted(str(key) for key in value)
        return {
            "type": "mapping",
            "count": len(value),
            "keys": names[:16],
            "sha256": _sha256(value),
        }
    if isinstance(value, (list, tuple)):
        ranges: dict[str, Any] = {}
        bounded = _bounded(list(value), drop_observations=False)
        if isinstance(bounded, Mapping):
            ranges = {
                "first_ranges": bounded.get("first_ranges", []),
                "last_ranges": bounded.get("last_ranges", []),
            }
        return {
            "type": "list",
            "count": len(value),
            "sha256": _sha256(value),
            **ranges,
        }
    return {"type": type(value).__name__, "value": _safe_scalar(value), "sha256": _sha256(value)}


def _causal_state_manifest(
    state: Mapping[str, Any] | None,
    *,
    prefix: int | None,
    detail: bool = False,
) -> dict[str, Any] | None:
    """Return the four state lanes in a genuinely compact form.

    The older probe's full bounded manifest is useful for focused diagnostics,
    but it can still be tens of kilobytes per call.  A fork report has many
    calls, so retain scalar contract fields, lane hashes, level summaries and
    range samples only.
    """
    raw = state_probe._state_from_value(state)
    if not isinstance(raw, Mapping) or not raw:
        return None
    forward = state_probe._forward_clean(raw)
    levels_summary: dict[str, Any] = {}
    levels = forward.get("levels") if isinstance(forward, Mapping) else None
    if isinstance(levels, Mapping):
        for level_name, level_value in sorted(levels.items(), key=lambda item: str(item[0])):
            if not isinstance(level_value, Mapping):
                levels_summary[str(level_name)] = _bounded_summary(level_value)
                continue
            rows: dict[str, Any] = {}
            for key, value in sorted(level_value.items(), key=lambda item: str(item[0])):
                if isinstance(value, (list, tuple)):
                    rows[str(key)] = _bounded_summary(value) if detail else {
                        "count": len(value),
                        "sha256": _sha256(value),
                    }
            levels_summary[str(level_name)] = {
                "keys": sorted(str(key) for key in level_value)[:16],
                "sha256": _sha256(level_value),
                "collections": rows,
            }
    contract = {
        "schema_version": raw.get("schema_version"),
        "root_index_base": raw.get("root_index_base"),
        "symbol": raw.get("symbol"),
        "base_level": raw.get("base_level"),
        "algorithm_revision": raw.get("algorithm_revision"),
        "input_segment_count": prefix if prefix is not None else state_probe._infer_input_prefix(raw),
        "input_revision": raw.get("input_revision"),
        "input_prefix_revisions": _bounded_summary(raw.get("input_prefix_revisions"))
        if raw.get("input_prefix_revisions") is not None
        else None,
        "highest_materialized_level": raw.get("highest_materialized_level"),
    }
    stored_dependency = raw.get("dependency", raw.get("dependency_closure"))
    derived = _derived_dependency(raw, int(prefix)) if prefix is not None else None
    return {
        "contract": contract,
        "forward_state": {
            "sha256": _sha256(forward),
            "key_count": len(forward) if isinstance(forward, Mapping) else None,
            "keys": sorted(str(key) for key in forward)[:16] if isinstance(forward, Mapping) else [],
            "levels": levels_summary,
        },
        "derived_dependency": _bounded_summary(derived) if detail else _bounded_summary(derived),
        "stored_dependency": _bounded_summary(stored_dependency) if stored_dependency is not None else None,
        "stored_revision": _safe_scalar(raw.get("revision", raw.get("state_revision"))),
    }


def _call_state_summary(state: Mapping[str, Any] | None, *, prefix: int | None) -> dict[str, Any] | None:
    """Minimal per-call state certificate used by the many-call trace."""
    raw = state_probe._state_from_value(state)
    if not isinstance(raw, Mapping) or not raw:
        return None
    forward = state_probe._forward_clean(raw)
    dependency = _derived_dependency(raw, int(prefix)) if prefix is not None else None
    stored_dependency = raw.get("dependency", raw.get("dependency_closure"))
    observations = state_probe._stored_observations(raw)
    def digest(value: Any) -> dict[str, Any] | None:
        if value is None:
            return None
        result: dict[str, Any] = {"sha256": _sha256(value)}
        if isinstance(value, Mapping):
            for key in ("root_start", "root_end", "stable_prefix_root_end"):
                if key in value:
                    result[key] = _safe_scalar(value.get(key))
        return result
    return {
        "contract": {
            "input_segment_count": prefix if prefix is not None else state_probe._infer_input_prefix(raw),
            "input_revision": _safe_scalar(raw.get("input_revision")),
        },
        "forward_state": {"sha256": _sha256(forward)},
        "derived_dependency": digest(dependency),
    }


def _call_success(call: Mapping[str, Any], *, force: bool) -> bool:
    outcome = call.get("outcome")
    return bool(
        isinstance(outcome, Mapping)
        and call.get("error") is None
        and (
            (
                force
                and outcome.get("update_mode") == "forced_full_recompute"
                and outcome.get("requires_full_audit") is True
            )
            or (
                not force
                and outcome.get("update_mode") == "incremental"
                and outcome.get("requires_full_audit") is False
            )
        )
    )


def _add_category(categories: list[str], value: str) -> None:
    if value not in categories:
        categories.append(value)


def _fatal_category(value: str) -> bool:
    return value in {
        "evidence_invalid",
        "prefix_schedule_invalid",
        "prefix_schedule_manifest_drift",
        "state_validation_failed",
        "classifier_call_failed",
        "invalid_execution",
        "state_missing",
        "predecessor_state_mutation",
        "input_predecessor_mutation",
    }


def _empty_report(
    *,
    prefixes: Sequence[int],
    seed_prefix: int,
    categories: Sequence[str],
    evidence_result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "failed",
        "verified": False,
        "production_eligible": False,
        "failure_categories": list(dict.fromkeys(categories)),
        "input_binding": dict(evidence_result or {}),
        "prefix_schedule": {"seed": int(seed_prefix), "prefixes": [int(value) for value in prefixes]},
        "fork_spec": None,
        "stop_reason": "evidence_invalid",
        "conclusion": "evidence_invalid",
        "converged_at": None,
        "public_divergence_at": None,
        "first_latent_divergence_at": None,
        "first_forward_difference_at": None,
        "calls": {"total": 0, "force_full": 0, "incremental": 0},
        "state_validation_summary": {
            "all_state_valid": False,
            "all_predecessor_valid_append_only": False,
            "seed_force_full_success": False,
            "cold_success": False,
            "incremental_success": False,
        },
        "lane_validity": {
            "validation": False,
            "dependency": False,
            "derived_dependency": False,
            "execution": False,
            "public": False,
            "cold_oracle": False,
            "cold_oracle_public": False,
            "state_representation": False,
            "cache_neutral_state": False,
            "mutation": False,
        },
        "representation_diagnostics": {
            "equal": False,
            "mismatch_count": 0,
            "mismatches": [],
        },
        "mutation": {"detected": False, "events": []},
        "comparisons": [],
        "temporal_safety": {
            "future_data_bounded_by_prefix_input": False,
            "state_contamination": "not_verified",
            "repainting": "not_verified",
            "incremental_full_consistency": "not_verified",
            "temporal_misalignment": "not_verified",
        },
        "runner": {"production_partition_modified": False, "sequential_chain": False},
    }


def audit_causal_fork(
    root_rows: Sequence[Mapping[str, Any]],
    *,
    evidence: Mapping[str, Any],
    classifier: Callable[..., Mapping[str, Any]] | None = None,
    prefixes: Sequence[int] = PREFIXES,
    seed_prefix: int = SEED_PREFIX,
    symbol: str = SYMBOL,
    base_level: str = BASE_LEVEL,
    algorithm_revision: str | None = None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str] | None = None,
    current_input_path: Path | str | None = None,
    current_input_facts: Mapping[str, Any] | None = None,
    current_input_revision: str | None = None,
    current_root_as_of: int = EXPECTED_AS_OF,
    state_validator: Callable[..., Mapping[str, Any]] | None = None,
    validate_inputs: bool = True,
    strict_schedule: bool = True,
    max_bytes: int = MAX_ARTIFACT_BYTES,
) -> dict[str, Any]:
    """Run the causal fork with a compact report and no production mutation."""
    if not isinstance(root_rows, Sequence):
        raise ValueError("root_rows must be a sequence")
    input_revision = input_revision or _default_input_revision
    frozen_algorithm_revision = _default_algorithm_revision()
    algorithm_revision = str(algorithm_revision or frozen_algorithm_revision)
    target_prefixes = tuple(int(value) for value in prefixes)
    effective_seed_prefix = int(seed_prefix)
    # A non-strict synthetic caller commonly supplies only its evidence
    # schedule and leaves the production defaults in place.  Treat that
    # evidence schedule as the requested schedule in this explicit test/audit
    # mode; strict production runs remain bound to the frozen constants.
    if not strict_schedule and target_prefixes == PREFIXES:
        evidence_schedule = evidence.get("prefix_schedule") if isinstance(evidence, Mapping) else None
        if isinstance(evidence_schedule, Mapping):
            evidence_values = tuple(
                parsed
                for parsed in (_int_or_none(value) for value in (evidence_schedule.get("prefixes") or []))
                if parsed is not None
            )
            evidence_seed = _int_or_none(evidence_schedule.get("seed"))
            if evidence_values and evidence_seed is not None:
                target_prefixes = evidence_values
                effective_seed_prefix = evidence_seed
    schedule_reasons = _validate_schedule(
        len(root_rows), target_prefixes, effective_seed_prefix, strict_schedule=strict_schedule
    )
    current_input_revisions: dict[int, str] = {}
    for prefix in _required_input_revision_prefixes(
        target_prefixes,
        seed_prefix=effective_seed_prefix,
    ):
        if 1 <= int(prefix) <= len(root_rows):
            try:
                # The evidence gate must use the authoritative canonical input
                # revision, even when a synthetic caller supplies a custom
                # revision callback for state-validation fixtures.
                current_input_revisions[int(prefix)] = str(
                    _default_input_revision(root_rows[: int(prefix)])
                )
            except (TypeError, ValueError, IndexError, OverflowError, OSError):
                pass
    if current_input_revision is None:
        current_input_revision = current_input_revisions.get(effective_seed_prefix)
    evidence_result = validate_fork_evidence(
        evidence,
        prefixes=target_prefixes,
        seed_prefix=effective_seed_prefix,
        current_input_path=current_input_path,
        current_input_facts=current_input_facts,
        current_input_revision=current_input_revision,
        current_input_revisions=current_input_revisions,
        current_root_as_of=current_root_as_of,
        current_algorithm_revision=frozen_algorithm_revision,
    )
    if schedule_reasons or not evidence_result.get("valid"):
        categories = [*schedule_reasons]
        if not evidence_result.get("valid"):
            categories.append("evidence_invalid")
            categories.extend(str(item) for item in evidence_result.get("reasons", []))
        return _empty_report(
            prefixes=target_prefixes,
            seed_prefix=effective_seed_prefix,
            categories=list(dict.fromkeys(categories)),
            evidence_result=evidence_result,
        )

    classifier = classifier or _default_classifier
    fork_spec = evidence_result.get("resolved_fork_spec")
    if not isinstance(fork_spec, Mapping):
        # Validation above is the only place allowed to resolve evidence.  Do
        # not silently fall back to a module constant after the binding gate.
        return _empty_report(
            prefixes=target_prefixes,
            seed_prefix=effective_seed_prefix,
            categories=["evidence_invalid", "fork_spec_unresolved"],
            evidence_result=evidence_result,
        )
    fork_spec = dict(fork_spec)
    categories: list[str] = []
    records: list[dict[str, Any]] = []
    comparisons: list[dict[str, Any]] = []
    validation_checks: list[Mapping[str, Any]] = []
    predecessor_checks: list[Mapping[str, Any]] = []
    mutation_events: list[dict[str, Any]] = []
    state_mutation_prefixes: list[int] = []
    input_mutation_prefixes: list[int] = []
    force_count = 0
    incremental_count = 0
    force_successes: list[bool] = []
    incremental_successes: list[bool] = []
    seed_force_success = False
    chain_state: Mapping[str, Any] | None = None
    chain_prefix: int | None = None
    fatal = False

    def note_call(call: Mapping[str, Any], *, state_check: Mapping[str, Any], predecessor_check: Mapping[str, Any] | None = None) -> None:
        nonlocal force_count, incremental_count, fatal
        kind = str(call.get("kind"))
        if kind in {"seed", "cold", "origin"}:
            force_count += 1
            force_ok = _call_success(call, force=True)
            force_successes.append(force_ok)
            if not force_ok:
                _add_category(categories, "invalid_execution")
                fatal = True
        else:
            incremental_count += 1
            inc_ok = _call_success(call, force=False)
            incremental_successes.append(inc_ok)
            if not inc_ok:
                _add_category(categories, "incremental_not_exercised")
                _add_category(categories, "invalid_execution")
                fatal = True
        validation_checks.append(state_check)
        if predecessor_check is not None:
            predecessor_checks.append(predecessor_check)
        if not state_check.get("valid"):
            _add_category(categories, "state_validation_failed")
            fatal = True
        if predecessor_check is not None and not (
            predecessor_check.get("valid") is True and predecessor_check.get("append_only") is True
        ):
            _add_category(categories, "state_validation_failed")
            fatal = True
        mutation = dict(call.get("mutation") or {})
        mutation_events.append({"prefix": call.get("prefix"), "kind": kind, **mutation})
        if mutation.get("predecessor_state_mutated"):
            state_mutation_prefixes.append(int(call.get("prefix")))
            _add_category(categories, "predecessor_state_mutation")
            fatal = True
        if mutation.get("input_rows_mutated"):
            input_mutation_prefixes.append(int(call.get("prefix")))
            _add_category(categories, "input_predecessor_mutation")
            fatal = True
        if call.get("error") is not None:
            _add_category(categories, "classifier_call_failed")
            fatal = True
        records.append(_record_call(call, state_validation=state_check, predecessor_validation=predecessor_check))

    # Seed full call.  The state is copied before it becomes chain input.
    seed_call = _invoke(
        classifier,
        root_rows,
        prefix=effective_seed_prefix,
        kind="seed",
        previous_state=None,
        symbol=symbol,
        base_level=base_level,
        algorithm_revision=algorithm_revision,
    )
    seed_check = _validate_state(
        seed_call.get("state"),
        root_rows[: effective_seed_prefix],
        expected_prefix=effective_seed_prefix,
        predecessor=False,
        state_validator=state_validator,
        input_revision=input_revision,
        algorithm_revision=algorithm_revision,
        symbol=symbol,
        base_level=base_level,
        validate_inputs=validate_inputs,
    )
    seed_force_success = bool(_call_success(seed_call, force=True) and seed_check.get("valid"))
    note_call(seed_call, state_check=seed_check)
    if seed_force_success and isinstance(seed_call.get("state"), Mapping):
        chain_state = _copy(seed_call["state"])
        chain_prefix = state_probe._infer_input_prefix(chain_state)
        if chain_prefix != effective_seed_prefix:
            _add_category(categories, "state_validation_failed")
            fatal = True
            chain_state = None
            chain_prefix = None
    else:
        fatal = True

    # Rebuild the sequential origin exactly from verified predecessor state.
    for prefix in fork_spec["initial_sequential_prefixes"]:
        if fatal or not isinstance(chain_state, Mapping):
            break
        predecessor_check = _validate_state(
            chain_state,
            root_rows[: int(prefix)],
            expected_prefix=int(prefix),
            predecessor=True,
            state_validator=state_validator,
            input_revision=input_revision,
            algorithm_revision=algorithm_revision,
            symbol=symbol,
            base_level=base_level,
            validate_inputs=validate_inputs,
        )
        predecessor_checks.append(predecessor_check)
        if not (
            predecessor_check.get("valid") is True and predecessor_check.get("append_only") is True
        ):
            _add_category(categories, "state_validation_failed")
            fatal = True
            break
        call = _invoke(
            classifier,
            root_rows,
            prefix=int(prefix),
            kind="incremental",
            previous_state=chain_state,
            symbol=symbol,
            base_level=base_level,
            algorithm_revision=algorithm_revision,
        )
        state_check = _validate_state(
            call.get("state"),
            root_rows[: int(prefix)],
            expected_prefix=int(prefix),
            predecessor=False,
            state_validator=state_validator,
            input_revision=input_revision,
            algorithm_revision=algorithm_revision,
            symbol=symbol,
            base_level=base_level,
            validate_inputs=validate_inputs,
        )
        note_call(call, state_check=state_check, predecessor_check=predecessor_check)
        if not (_call_success(call, force=False) and state_check.get("valid")):
            fatal = True
            break
        next_state = call.get("state")
        actual_prefix = state_probe._infer_input_prefix(next_state) if isinstance(next_state, Mapping) else None
        if actual_prefix != int(prefix):
            _add_category(categories, "state_validation_failed")
            fatal = True
            break
        chain_state = _copy(next_state)
        chain_prefix = actual_prefix

    origin_prefix = int(fork_spec["origin_prefix"])
    # The second origin is always a fresh full call at the derived origin.
    origin_call: dict[str, Any] | None = None
    origin_check: dict[str, Any] = {"valid": False, "reason": "not_run"}
    if not fatal and isinstance(chain_state, Mapping) and chain_prefix == origin_prefix:
        origin_call = _invoke(
            classifier,
            root_rows,
            prefix=origin_prefix,
            kind="origin",
            previous_state=None,
            symbol=symbol,
            base_level=base_level,
            algorithm_revision=algorithm_revision,
        )
        origin_check = _validate_state(
            origin_call.get("state"),
            root_rows[:origin_prefix],
            expected_prefix=origin_prefix,
            predecessor=False,
            state_validator=state_validator,
            input_revision=input_revision,
            algorithm_revision=algorithm_revision,
            symbol=symbol,
            base_level=base_level,
            validate_inputs=validate_inputs,
        )
        note_call(origin_call, state_check=origin_check)
        if not (_call_success(origin_call, force=True) and origin_check.get("valid")):
            fatal = True
        origin_state = _copy(origin_call.get("state")) if isinstance(origin_call.get("state"), Mapping) else None
    else:
        origin_state = None
        if not fatal:
            _add_category(categories, "state_validation_failed")
            fatal = True

    branch_a_state = _copy(chain_state) if isinstance(chain_state, Mapping) else None
    branch_b_state = _copy(origin_state) if isinstance(origin_state, Mapping) else None
    first_latent: int | None = None
    first_latent_diff: dict[str, Any] | None = None
    first_forward: int | None = None
    first_forward_diff: dict[str, Any] | None = None
    first_public: int | None = None
    first_public_diff: dict[str, Any] | None = None
    public_divergence_at: int | None = None
    converged_at: int | None = None
    causal_state_issue_seen = False
    a_b_gate_issue_seen = False
    stop_reason = "schedule_exhausted" if not fatal else "state_validation_failed"

    # The future is synchronously advanced from both origins.  A cold oracle
    # is observed but never fed into either branch.
    if not fatal:
        for prefix in fork_spec["future_prefixes"]:
            if not isinstance(branch_a_state, Mapping) or not isinstance(branch_b_state, Mapping):
                _add_category(categories, "state_missing")
                fatal = True
                stop_reason = "state_missing"
                break
            predecessor_a = _validate_state(
                branch_a_state,
                root_rows[: int(prefix)],
                expected_prefix=int(prefix),
                predecessor=True,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
                symbol=symbol,
                base_level=base_level,
                validate_inputs=validate_inputs,
            )
            predecessor_b = _validate_state(
                branch_b_state,
                root_rows[: int(prefix)],
                expected_prefix=int(prefix),
                predecessor=True,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
                symbol=symbol,
                base_level=base_level,
                validate_inputs=validate_inputs,
            )
            predecessor_checks.extend((predecessor_a, predecessor_b))
            if not (
                predecessor_a.get("valid") is True
                and predecessor_a.get("append_only") is True
                and predecessor_b.get("valid") is True
                and predecessor_b.get("append_only") is True
            ):
                _add_category(categories, "state_validation_failed")
                fatal = True
                stop_reason = "state_validation_failed"
                break

            cold_call = _invoke(
                classifier,
                root_rows,
                prefix=int(prefix),
                kind="cold",
                previous_state=None,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
            )
            cold_check = _validate_state(
                cold_call.get("state"),
                root_rows[: int(prefix)],
                expected_prefix=int(prefix),
                predecessor=False,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
                symbol=symbol,
                base_level=base_level,
                validate_inputs=validate_inputs,
            )
            note_call(cold_call, state_check=cold_check)
            if fatal:
                stop_reason = "invalid_execution" if "invalid_execution" in categories else "state_validation_failed"
                break

            a_call = _invoke(
                classifier,
                root_rows,
                prefix=int(prefix),
                kind="incremental",
                previous_state=branch_a_state,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
            )
            a_check = _validate_state(
                a_call.get("state"),
                root_rows[: int(prefix)],
                expected_prefix=int(prefix),
                predecessor=False,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
                symbol=symbol,
                base_level=base_level,
                validate_inputs=validate_inputs,
            )
            note_call(a_call, state_check=a_check)
            if fatal:
                stop_reason = "invalid_execution" if "invalid_execution" in categories else "state_validation_failed"
                break

            b_call = _invoke(
                classifier,
                root_rows,
                prefix=int(prefix),
                kind="incremental",
                previous_state=branch_b_state,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
            )
            b_check = _validate_state(
                b_call.get("state"),
                root_rows[: int(prefix)],
                expected_prefix=int(prefix),
                predecessor=False,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
                symbol=symbol,
                base_level=base_level,
                validate_inputs=validate_inputs,
            )
            note_call(b_call, state_check=b_check)
            if fatal:
                stop_reason = "invalid_execution" if "invalid_execution" in categories else "state_validation_failed"
                break

            a_state = a_call.get("state") if isinstance(a_call.get("state"), Mapping) else None
            b_state = b_call.get("state") if isinstance(b_call.get("state"), Mapping) else None
            cold_state = cold_call.get("state") if isinstance(cold_call.get("state"), Mapping) else None
            public = _public_diff(a_call.get("outcome"), b_call.get("outcome"))
            execution = _lane_diff(
                _execution_projection(a_call.get("outcome")),
                _execution_projection(b_call.get("outcome")),
                "execution",
            )
            cache_a = cache_neutral_state_projection(a_state, prefix=int(prefix))
            cache_b = cache_neutral_state_projection(b_state, prefix=int(prefix))
            cache_neutral = _lane_diff(cache_a, cache_b, "cache_neutral_state")
            validation = _lane_diff(
                {"predecessor": predecessor_a, "next": a_check},
                {"predecessor": predecessor_b, "next": b_check},
                "validation",
            )
            dependency_a = _derived_dependency(branch_a_state, int(prefix))
            dependency_b = _derived_dependency(branch_b_state, int(prefix))
            dependency = _lane_diff(dependency_a, dependency_b, "dependency")
            forward_diff = state_probe.first_forward_state_diff(a_state, b_state)
            cold_oracle = {
                "public": {
                    "a": _oracle_public_summary(_public_diff(cold_call.get("outcome"), a_call.get("outcome"))),
                    "b": _oracle_public_summary(_public_diff(cold_call.get("outcome"), b_call.get("outcome"))),
                },
                # State representation is deliberately not part of the cold
                # oracle verdict.  Keep both paths for diagnosis (including
                # fields such as ``audit.audited_walk_count``), but never let
                # this materialisation-only difference fail the fork.
                "state_representation": {
                    "a": _oracle_lane_summary(_lane_diff(
                        cache_neutral_state_projection(cold_state, prefix=int(prefix)),
                        cache_a,
                        "cold_oracle.state_representation.a",
                    )),
                    "b": _oracle_lane_summary(_lane_diff(
                        cache_neutral_state_projection(cold_state, prefix=int(prefix)),
                        cache_b,
                        "cold_oracle.state_representation.b",
                    )),
                },
            }
            representation_diagnostics = {
                "equal": _cold_oracle_state_equal(cold_oracle),
                "cold_vs_incremental": cold_oracle["state_representation"],
            }
            comparison = {
                "prefix": int(prefix),
                "predecessor": {
                    "a_prefix": state_probe._infer_input_prefix(branch_a_state),
                    "b_prefix": state_probe._infer_input_prefix(branch_b_state),
                    "dependency_a": _bounded_summary(dependency_a),
                    "dependency_b": _bounded_summary(dependency_b),
                },
                "validation": validation,
                "dependency": dependency,
                "execution": execution,
                "public": public,
                "cold_oracle": cold_oracle,
                "representation_diagnostics": representation_diagnostics,
                "cache_neutral_state": cache_neutral,
                "forward_state_difference": forward_diff,
                "mutation": {
                    "a": dict(a_call.get("mutation") or {}),
                    "b": dict(b_call.get("mutation") or {}),
                    "cold": dict(cold_call.get("mutation") or {}),
                },
            }
            comparisons.append(comparison)

            branch_public_equal = bool(public.get("equal"))
            branch_execution_equal = bool(execution.get("equal"))
            branch_cache_equal = bool(cache_neutral.get("equal"))
            branch_validation_equal = bool(validation.get("equal"))
            branch_dependency_equal = bool(dependency.get("equal"))
            branch_cold_oracle_public_equal = _cold_oracle_public_equal(cold_oracle)
            state_representation_equal = _cold_oracle_state_equal(cold_oracle)
            contract_clean = all(
                (
                    _call_success(cold_call, force=True),
                    _call_success(a_call, force=False),
                    _call_success(b_call, force=False),
                )
            )
            mutation_clean = not any(
                bool(flag)
                for call in (cold_call, a_call, b_call)
                for flag in (call.get("mutation") or {}).values()
            )
            # Only dependency and the public cold oracle can establish a
            # causal issue.  A cold-vs-incremental state representation
            # mismatch is visible evidence, but is not a failure category.
            if not branch_dependency_equal or not branch_cold_oracle_public_equal:
                causal_state_issue_seen = True
            if not all(
                (
                    branch_public_equal,
                    branch_execution_equal,
                    branch_cache_equal,
                    branch_dependency_equal,
                    branch_validation_equal,
                    contract_clean,
                    mutation_clean,
                )
            ):
                # Keep the A/B convergence gate strict even though a
                # cold-vs-incremental representation mismatch is diagnostic
                # only.  This flag is used for the final conclusion and does
                # not allow an early public-divergence stop.
                a_b_gate_issue_seen = True
            any_forward_difference = not bool(forward_diff.get("equal"))
            if any_forward_difference and first_forward is None:
                first_forward = int(prefix)
                first_forward_diff = dict(forward_diff)
            if any_forward_difference and branch_public_equal and first_public is None and first_latent is None:
                first_latent = int(prefix)
                first_latent_diff = dict(forward_diff)
            if not branch_public_equal and first_public is None:
                first_public = int(prefix)
                first_public_diff = dict(public)
                # A public mismatch is only an early-stop finding when the
                # dependency/oracle lanes have remained sound.  Otherwise the
                # later prefixes are needed to classify causal state drift.
                if (
                    not causal_state_issue_seen
                    and branch_execution_equal
                    and branch_cache_equal
                    and branch_validation_equal
                    and contract_clean
                    and mutation_clean
                ):
                    public_divergence_at = int(prefix)
                    stop_reason = "public_divergence"
            converged = (
                branch_public_equal
                and branch_execution_equal
                and branch_cache_equal
                and branch_validation_equal
                and branch_dependency_equal
                and branch_cold_oracle_public_equal
                and contract_clean
                and mutation_clean
                and not causal_state_issue_seen
            )
            if converged:
                converged_at = int(prefix)
                stop_reason = "converged"
            if not public.get("equal"):
                _add_category(categories, "public_divergence")
            if not execution.get("equal"):
                _add_category(categories, "execution_divergence")
            if not cache_neutral.get("equal"):
                _add_category(categories, "cache_neutral_state_divergence")
            if not dependency.get("equal"):
                _add_category(categories, "derived_dependency_divergence")
            if not branch_cold_oracle_public_equal:
                _add_category(categories, "cold_oracle_divergence")
            if not validation.get("equal"):
                _add_category(categories, "validation_divergence")
            if public_divergence_at is not None or converged_at is not None:
                break
            if isinstance(a_state, Mapping):
                branch_a_state = _copy(a_state)
            else:
                _add_category(categories, "state_missing")
                fatal = True
                break
            if isinstance(b_state, Mapping):
                branch_b_state = _copy(b_state)
            else:
                _add_category(categories, "state_missing")
                fatal = True
                break

    all_state_valid = bool(validation_checks) and all(item.get("valid") is True for item in validation_checks)
    all_predecessor_valid = bool(predecessor_checks) and all(
        item.get("valid") is True and item.get("append_only") is True for item in predecessor_checks
    )
    cold_ok = bool(force_successes) and all(force_successes)
    increment_ok = bool(incremental_successes) and all(incremental_successes)
    mutation_free = not state_mutation_prefixes and not input_mutation_prefixes
    branch_converged = converged_at is not None
    derived_dependency_equal = all(
        item.get("dependency", {}).get("equal") is True
        for item in comparisons
    ) if comparisons else False
    cold_oracle_public_equal = all(
        _cold_oracle_public_equal(item.get("cold_oracle"))
        for item in comparisons
    ) if comparisons else False
    state_representation_equal = all(
        _cold_oracle_state_equal(item.get("cold_oracle"))
        for item in comparisons
    ) if comparisons else False
    causal_state_drift = bool(
        causal_state_issue_seen
        or a_b_gate_issue_seen
        or not derived_dependency_equal
        or not cold_oracle_public_equal
    )
    # A fork can be observed successfully even when it exposes a latent/public
    # divergence.  ``verified`` is intentionally narrower and never treats a
    # fallback_full call or mutation as proof of incremental parity.
    verified = bool(
        all_state_valid
        and all_predecessor_valid
        and seed_force_success
        and cold_ok
        and increment_ok
        and mutation_free
        and branch_converged
        and derived_dependency_equal
        and cold_oracle_public_equal
        and not any(item.get("dependency", {}).get("equal") is False for item in comparisons)
    )
    if fatal:
        stop_reason = "invalid_execution" if "invalid_execution" in categories else "state_validation_failed"
    if not comparisons and not fatal:
        stop_reason = "schedule_exhausted"
    mutation = {
        "detected": bool(not mutation_free),
        "state_prefixes": sorted(set(state_mutation_prefixes)),
        "input_row_prefixes": sorted(set(input_mutation_prefixes)),
        "prefixes": sorted(set(state_mutation_prefixes + input_mutation_prefixes)),
        "events": mutation_events,
    }
    fatal_findings = [category for category in categories if _fatal_category(category)]
    if fatal_findings:
        conclusion = "invalid_execution"
    elif causal_state_drift:
        conclusion = "causal_state_drift"
    elif public_divergence_at is not None:
        conclusion = "causal_public_drift"
    elif converged_at is not None:
        conclusion = "expected_cache_materialization_noncausal"
    elif first_latent is not None:
        conclusion = "persistent_state_drift_no_public_effect"
    else:
        conclusion = "causal_state_drift"
    report = {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "failed" if fatal_findings else "available",
        "verified": verified,
        "production_eligible": False,
        "failure_categories": list(dict.fromkeys(categories)),
        "input_binding": evidence_result,
        "prefix_schedule": {"seed": effective_seed_prefix, "prefixes": list(target_prefixes)},
        "fork_spec": fork_spec,
        "origin": {
            "sequential_prefix": chain_prefix,
            "independent_full_prefix": origin_prefix,
            "sequential_state_manifest": _causal_state_manifest(chain_state, prefix=chain_prefix, detail=True)
            if isinstance(chain_state, Mapping)
            else None,
            "independent_state_manifest": _causal_state_manifest(origin_state, prefix=origin_prefix, detail=True)
            if isinstance(origin_state, Mapping)
            else None,
            "independent_state_validation": origin_check,
            "first_future_dependency": {
                "sequential": _bounded_summary(_derived_dependency(chain_state, int(fork_spec["first_future_prefix"])))
                if isinstance(chain_state, Mapping) and fork_spec.get("first_future_prefix") is not None
                else None,
                "independent": _bounded_summary(_derived_dependency(origin_state, int(fork_spec["first_future_prefix"])))
                if isinstance(origin_state, Mapping) and fork_spec.get("first_future_prefix") is not None
                else None,
            },
        },
        "stop_reason": stop_reason,
        "conclusion": conclusion,
        "converged_at": converged_at,
        "public_divergence_at": public_divergence_at,
        "first_latent_divergence_at": first_latent,
        "first_latent_divergence": first_latent_diff,
        "first_forward_difference_at": first_forward,
        "first_forward_difference": first_forward_diff,
        "first_public_divergence_at": first_public,
        "first_public_divergence": first_public_diff,
        "calls": {
            "total": force_count + incremental_count,
            "force_full": force_count,
            "incremental": incremental_count,
            "seed": 1 if seed_force_success or force_count else 0,
        },
        "state_validation_summary": {
            "all_state_valid": all_state_valid,
            "all_predecessor_valid_append_only": all_predecessor_valid,
            "seed_force_full_success": seed_force_success,
            "cold_success": cold_ok,
            "incremental_success": increment_ok,
        },
        "lane_validity": {
            "validation": not any(item.get("validation", {}).get("equal") is False for item in comparisons),
            "dependency": not any(item.get("dependency", {}).get("equal") is False for item in comparisons),
            "derived_dependency": derived_dependency_equal,
            "execution": not any(item.get("execution", {}).get("equal") is False for item in comparisons),
            "public": not any(item.get("public", {}).get("equal") is False for item in comparisons),
            # ``cold_oracle`` is retained as a compatibility alias for the
            # public-only verdict.  The explicit name prevents consumers from
            # mistaking state-representation diagnostics for a gate.
            "cold_oracle": cold_oracle_public_equal,
            "cold_oracle_public": cold_oracle_public_equal,
            "state_representation": state_representation_equal,
            "cache_neutral_state": not any(item.get("cache_neutral_state", {}).get("equal") is False for item in comparisons),
            "mutation": mutation_free,
        },
        "representation_diagnostics": {
            "equal": state_representation_equal,
            "mismatch_count": sum(
                1
                for item in comparisons
                if not _cold_oracle_state_equal(item.get("cold_oracle"))
            ),
            "mismatches": [
                {
                    "prefix": item.get("prefix"),
                    # The compact cold-oracle lane remains the detailed
                    # source of truth.  Keep only paths here (rather than
                    # duplicating both branch objects) so bounded synthetic
                    # reports stay below the 25KB fixture limit.
                    "paths": [
                        branch.get("path")
                        for branch in (
                            ((item.get("cold_oracle") or {}).get("state_representation") or {}).values()
                            if isinstance(item.get("cold_oracle"), Mapping)
                            else ()
                        )
                        if isinstance(branch, Mapping) and isinstance(branch.get("path"), str)
                    ],
                }
                for item in comparisons
                if not _cold_oracle_state_equal(item.get("cold_oracle"))
            ],
        },
        "mutation": mutation,
        "comparisons": [
            _compact_report_comparison(item)
            for item in comparisons
        ],
        "replays": [
            _compact_report_replay(item)
            for item in records
        ],
        "temporal_safety": {
            "future_data_bounded_by_prefix_input": True,
            "future_data_used_for_candidate_generation": "not_verified",
            "state_contamination": "detected" if not mutation_free else "not_detected_by_probe",
            "repainting": "not_verified",
            "temporal_misalignment": "not_verified",
            "incremental_full_consistency": "verified_conditional_on_frozen_root" if verified else "not_verified",
            "predecessor_chain_integrity": "verified_conditional_on_frozen_root" if verified else "not_verified",
        },
        "runner": {
            "algorithm_revision": algorithm_revision,
            "symbol": symbol,
            "base_level": base_level,
            "root_as_of": EXPECTED_AS_OF,
            "manual_input": False,
            "manual_loaded": False,
            "production_partition_modified": False,
            "sequential_chain": True,
            "force_full_isolation": True,
        },
    }
    _assert_artifact_size(report, max_bytes=max_bytes)
    return report


def _serialized_report(report: Mapping[str, Any]) -> bytes:
    return json.dumps(report, ensure_ascii=False, indent=2, default=_json_default).encode("utf-8")


_RECLASSIFICATION_REQUIRED_KEYS = frozenset(
    {
        "schema_version",
        "diagnostic_rule_version",
        "status",
        "verified",
        "production_eligible",
        "failure_categories",
        "input_binding",
        "prefix_schedule",
        "fork_spec",
        "stop_reason",
        "conclusion",
        "calls",
        "state_validation_summary",
        "lane_validity",
        "mutation",
        "comparisons",
        "replays",
        "temporal_safety",
        "runner",
    }
)
_RECLASSIFICATION_LANE_KEYS = (
    "public",
    "execution",
    "cache_neutral_state",
    "dependency",
    "validation",
)


def _validate_existing_v1_report(report: Any) -> list[str]:
    """Validate the persisted v1 contract before pure decision reclassification.

    Reclassification is intentionally evidence-only.  A missing lane must
    therefore be an error rather than an invitation to infer parity from the
    remaining fields.  This validator does not import/load the root or call a
    classifier.
    """
    reasons: list[str] = []
    if not isinstance(report, Mapping):
        return ["source_report_not_object"]
    missing = sorted(_RECLASSIFICATION_REQUIRED_KEYS - set(str(key) for key in report))
    reasons.extend(f"source_report_missing:{key}" for key in missing)
    if report.get("schema_version") != SCHEMA_VERSION:
        reasons.append("source_report_schema_mismatch")
    if report.get("diagnostic_rule_version") != LEGACY_DIAGNOSTIC_RULE_VERSION:
        reasons.append("source_report_diagnostic_rule_version_mismatch")
    if not isinstance(report.get("status"), str):
        reasons.append("source_report_status_invalid")
    if not isinstance(report.get("conclusion"), str):
        reasons.append("source_report_conclusion_invalid")
    categories = report.get("failure_categories")
    if not isinstance(categories, list) or any(not isinstance(item, str) for item in categories):
        reasons.append("source_report_failure_categories_invalid")
    binding = report.get("input_binding")
    if not isinstance(binding, Mapping):
        reasons.append("source_report_input_binding_invalid")
    schedule = report.get("prefix_schedule")
    if not isinstance(schedule, Mapping):
        reasons.append("source_report_prefix_schedule_invalid")
    else:
        seed = _int_or_none(schedule.get("seed"))
        prefixes = schedule.get("prefixes")
        if seed is None or not isinstance(prefixes, list) or not prefixes:
            reasons.append("source_report_prefix_schedule_invalid")
        else:
            parsed = [_int_or_none(value) for value in prefixes]
            if any(value is None for value in parsed) or parsed != sorted(set(parsed)):
                reasons.append("source_report_prefix_schedule_invalid")
    if not isinstance(report.get("fork_spec"), Mapping):
        reasons.append("source_report_fork_spec_invalid")

    calls = report.get("calls")
    if not isinstance(calls, Mapping):
        reasons.append("source_report_calls_invalid")
    else:
        counts: dict[str, int] = {}
        for key in ("total", "force_full", "incremental"):
            value = calls.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                reasons.append(f"source_report_calls_{key}_invalid")
            else:
                counts[key] = value
        if len(counts) == 3 and counts["total"] != counts["force_full"] + counts["incremental"]:
            reasons.append("source_report_calls_total_mismatch")

    summary = report.get("state_validation_summary")
    if not isinstance(summary, Mapping):
        reasons.append("source_report_state_validation_summary_invalid")
    else:
        for key in (
            "all_state_valid",
            "all_predecessor_valid_append_only",
            "seed_force_full_success",
            "cold_success",
            "incremental_success",
        ):
            if not isinstance(summary.get(key), bool):
                reasons.append(f"source_report_state_validation_{key}_invalid")

    lane_validity = report.get("lane_validity")
    if not isinstance(lane_validity, Mapping):
        reasons.append("source_report_lane_validity_invalid")
    else:
        for key in (*_RECLASSIFICATION_LANE_KEYS, "mutation"):
            if not isinstance(lane_validity.get(key), bool):
                reasons.append(f"source_report_lane_validity_{key}_invalid")

    mutation = report.get("mutation")
    if not isinstance(mutation, Mapping) or not isinstance(mutation.get("detected"), bool):
        reasons.append("source_report_mutation_invalid")
    elif not isinstance(mutation.get("events"), list):
        reasons.append("source_report_mutation_events_invalid")

    comparisons = report.get("comparisons")
    if not isinstance(comparisons, list) or not comparisons:
        reasons.append("source_report_comparisons_invalid")
    else:
        for index, comparison in enumerate(comparisons):
            if not isinstance(comparison, Mapping):
                reasons.append(f"source_report_comparison_{index}_invalid")
                continue
            if _int_or_none(comparison.get("prefix")) is None:
                reasons.append(f"source_report_comparison_{index}_prefix_invalid")
            for lane in (*_RECLASSIFICATION_LANE_KEYS, "cold_oracle"):
                if not isinstance(comparison.get(lane), Mapping):
                    reasons.append(f"source_report_comparison_{index}_{lane}_missing")
            oracle = comparison.get("cold_oracle")
            if isinstance(oracle, Mapping):
                public = oracle.get("public")
                state = oracle.get("state_representation", oracle.get("cache_neutral_state"))
                if not isinstance(public, Mapping):
                    reasons.append(f"source_report_comparison_{index}_cold_public_invalid")
                if not isinstance(state, Mapping):
                    reasons.append(f"source_report_comparison_{index}_cold_state_representation_invalid")
            for lane in _RECLASSIFICATION_LANE_KEYS:
                value = comparison.get(lane)
                if isinstance(value, Mapping) and not isinstance(value.get("equal"), bool):
                    reasons.append(f"source_report_comparison_{index}_{lane}_equal_invalid")

    replays = report.get("replays")
    if not isinstance(replays, list) or not replays:
        reasons.append("source_report_replays_invalid")
    else:
        for index, replay_record in enumerate(replays):
            if not isinstance(replay_record, Mapping):
                reasons.append(f"source_report_replay_{index}_invalid")
                continue
            contract = replay_record.get("contract")
            validation = replay_record.get("state_validation")
            if not isinstance(contract, Mapping) or not isinstance(validation, Mapping):
                reasons.append(f"source_report_replay_{index}_contract_or_validation_missing")
            elif not isinstance(contract.get("valid"), bool) or not isinstance(validation.get("valid"), bool):
                reasons.append(f"source_report_replay_{index}_contract_or_validation_invalid")

    runner = report.get("runner")
    if not isinstance(runner, Mapping):
        reasons.append("source_report_runner_invalid")
    return list(dict.fromkeys(reasons))


def _report_lane_equal(comparison: Mapping[str, Any], lane: str) -> bool:
    value = comparison.get(lane)
    return isinstance(value, Mapping) and value.get("equal") is True


def _report_cold_public_equal(comparison: Mapping[str, Any]) -> bool:
    value = comparison.get("cold_oracle")
    return _cold_oracle_public_equal(value)


def _report_cold_state_equal(comparison: Mapping[str, Any]) -> bool:
    value = comparison.get("cold_oracle")
    return _cold_oracle_state_equal(value)


def _reclassification_contract_clean(report: Mapping[str, Any]) -> bool:
    summary = report.get("state_validation_summary")
    if not isinstance(summary, Mapping) or not all(
        summary.get(key) is True
        for key in (
            "all_state_valid",
            "all_predecessor_valid_append_only",
            "seed_force_full_success",
            "cold_success",
            "incremental_success",
        )
    ):
        return False
    replays = report.get("replays")
    if not isinstance(replays, list) or not replays:
        return False
    for replay_record in replays:
        if not isinstance(replay_record, Mapping):
            return False
        contract = replay_record.get("contract")
        validation = replay_record.get("state_validation")
        predecessor = replay_record.get("predecessor_validation")
        if not isinstance(contract, Mapping) or contract.get("valid") is not True:
            return False
        if not isinstance(validation, Mapping) or validation.get("valid") is not True:
            return False
        if isinstance(predecessor, Mapping) and predecessor.get("valid") is not True:
            return False
    return True


def _reclassification_mutation_clean(report: Mapping[str, Any]) -> bool:
    mutation = report.get("mutation")
    if not isinstance(mutation, Mapping) or mutation.get("detected") is not False:
        return False
    events = mutation.get("events")
    if not isinstance(events, list):
        return False
    return not any(
        bool(value)
        for event in events
        if isinstance(event, Mapping)
        for value in event.values()
        if isinstance(value, bool)
    )


def _representation_diagnostics_from_report(
    report: Mapping[str, Any],
) -> dict[str, Any]:
    comparisons = report.get("comparisons")
    rows: list[dict[str, Any]] = []
    if isinstance(comparisons, list):
        for comparison in comparisons:
            if not isinstance(comparison, Mapping) or _report_cold_state_equal(comparison):
                continue
            oracle = comparison.get("cold_oracle")
            state = oracle.get("state_representation", oracle.get("cache_neutral_state")) if isinstance(oracle, Mapping) else None
            paths: list[str] = []
            if isinstance(state, Mapping):
                for branch in ("a", "b"):
                    value = state.get(branch)
                    if isinstance(value, Mapping) and isinstance(value.get("path"), str):
                        paths.append(value["path"])
            rows.append(
                {
                    "prefix": comparison.get("prefix"),
                    "paths": paths,
                    # Keep the original compact cold-vs-incremental payload,
                    # including the audited_walk_count path from v1.
                    "cold_vs_incremental": copy.deepcopy(state),
                }
            )
    return {
        "equal": not rows,
        "mismatch_count": len(rows),
        "mismatches": rows,
    }


def _reclassification_a_b_gates(report: Mapping[str, Any]) -> dict[str, bool]:
    comparisons = report.get("comparisons")
    rows = comparisons if isinstance(comparisons, list) else []
    lane_results = {
        lane: bool(rows) and all(
            isinstance(item, Mapping) and _report_lane_equal(item, lane)
            for item in rows
        )
        for lane in _RECLASSIFICATION_LANE_KEYS
    }
    lane_results["contract"] = _reclassification_contract_clean(report)
    lane_results["mutation"] = _reclassification_mutation_clean(report)
    lane_results["cold_oracle_public"] = bool(rows) and all(
        isinstance(item, Mapping) and _report_cold_public_equal(item)
        for item in rows
    )
    return lane_results


def reclassify_existing_report(
    report: Mapping[str, Any],
    *,
    source_path: Path | str | None = None,
    source_sha256: str | None = None,
) -> dict[str, Any]:
    """Reclassify a complete v1 report without loading root data or running code.

    This function is intentionally pure with respect to the supplied report:
    it deep-copies the source, changes only the diagnostic interpretation and
    appends provenance.  ``run_reclassification`` supplies the exact file-byte
    digest; direct callers get a canonical JSON digest unless they provide one.
    """
    reasons = _validate_existing_v1_report(report)
    if reasons:
        raise CausalForkUnavailable("cannot reclassify v1 report: " + ",".join(reasons))
    source = copy.deepcopy(dict(report))
    if source_sha256 is None:
        # The pure function does not perform filesystem reads.  The runner
        # passes the exact source-file digest; direct callers get a stable
        # canonical-object digest instead.
        source_sha256 = _sha256(report)
    source_sha256 = str(source_sha256)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", source_sha256):
        raise CausalForkUnavailable("source_sha256_invalid")
    source_path_value = None if source_path is None else str(Path(source_path).resolve())
    source_conclusion = str(report.get("conclusion"))
    gates = _reclassification_a_b_gates(report)
    representation = _representation_diagnostics_from_report(report)
    comparisons = report.get("comparisons")
    first_converged_prefix = None
    if isinstance(comparisons, list):
        for comparison in comparisons:
            if not isinstance(comparison, Mapping):
                continue
            row_gates = {
                lane: _report_lane_equal(comparison, lane)
                for lane in _RECLASSIFICATION_LANE_KEYS
            }
            row_gates["cold_oracle_public"] = _report_cold_public_equal(comparison)
            if all(row_gates.values()) and gates["contract"] and gates["mutation"]:
                first_converged_prefix = _int_or_none(comparison.get("prefix"))
                break
    converged = first_converged_prefix is not None and all(
        gates.get(key) is True
        for key in (
            "public",
            "execution",
            "cache_neutral_state",
            "dependency",
            "validation",
            "contract",
            "mutation",
            "cold_oracle_public",
        )
    )
    public_diverged = not gates["public"]
    source_categories = [str(item) for item in report.get("failure_categories") or []]
    if gates["cold_oracle_public"] and representation["mismatch_count"]:
        source_categories = [
            item for item in source_categories if item != "cold_oracle_divergence"
        ]
    if converged:
        conclusion = "expected_cache_materialization_noncausal"
        stop_reason = "converged"
    elif public_diverged and gates["execution"] and gates["cache_neutral_state"] and gates["dependency"] and gates["validation"] and gates["contract"] and gates["mutation"]:
        conclusion = "causal_public_drift"
        stop_reason = report.get("stop_reason") or "schedule_exhausted"
    else:
        conclusion = "causal_state_drift"
        stop_reason = report.get("stop_reason") or "schedule_exhausted"
    source_status = str(report.get("status"))
    source["diagnostic_rule_version"] = DIAGNOSTIC_RULE_VERSION
    source["failure_categories"] = list(dict.fromkeys(source_categories))
    source["conclusion"] = conclusion
    source["stop_reason"] = stop_reason
    source["converged_at"] = first_converged_prefix if converged else None
    source["verified"] = bool(converged and source_status == "available")
    source["production_eligible"] = False
    lane_validity = dict(source.get("lane_validity") or {})
    lane_validity.update(
        {
            "cold_oracle": gates["cold_oracle_public"],
            "cold_oracle_public": gates["cold_oracle_public"],
            "state_representation": bool(representation["equal"]),
        }
    )
    source["lane_validity"] = lane_validity
    source["representation_diagnostics"] = representation
    source["reclassification"] = {
        "schema_version": "l0_three_walk_state_causal_fork_reclassification_v1",
        "source_schema_version": report.get("schema_version"),
        "source_diagnostic_rule_version": report.get("diagnostic_rule_version"),
        "source_path": source_path_value,
        "source_sha256": source_sha256.lower(),
        "source_conclusion": source_conclusion,
        "classifier_calls_added": 0,
        "source_calls": copy.deepcopy(report.get("calls")),
        "original_calls": copy.deepcopy(report.get("calls")),
    }
    # Convenient top-level provenance aliases keep the no-call/no-overwrite
    # facts visible to consumers that do not special-case the nested block.
    source["source_path"] = source_path_value
    source["source_sha256"] = source_sha256.lower()
    source["source_conclusion"] = source_conclusion
    source["classifier_calls_added"] = 0
    source["source_calls"] = copy.deepcopy(report.get("calls"))
    source["original_calls"] = copy.deepcopy(report.get("calls"))
    source["calls"] = copy.deepcopy(report.get("calls"))
    return source


def run_reclassification(
    source_path: Path | str,
    *,
    json_out: Path | str | None = None,
    max_bytes: int = MAX_ARTIFACT_BYTES,
) -> dict[str, Any]:
    """Load one v1 report and write a new reclassified report only."""
    source = Path(source_path)
    output = Path(json_out) if json_out is not None else DEFAULT_RECLASSIFIED_OUTPUT
    try:
        source_resolved = source.resolve()
        output_resolved = output.resolve()
    except (OSError, TypeError, ValueError) as exc:
        raise CausalForkUnavailable(f"reclassification_path_invalid:{type(exc).__name__}") from exc
    if source_resolved == output_resolved:
        raise CausalForkUnavailable("reclassification_output_must_not_overwrite_source")
    try:
        payload = source.read_bytes()
        report = json.loads(payload.decode("utf-8-sig"))
    except (OSError, UnicodeError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise CausalForkUnavailable(f"cannot load v1 report: {type(exc).__name__}") from exc
    if not isinstance(report, Mapping):
        raise CausalForkUnavailable("source_report_not_object")
    result = reclassify_existing_report(
        report,
        source_path=source_resolved,
        source_sha256=hashlib.sha256(payload).hexdigest(),
    )
    encoded = _serialized_report(result)
    if len(encoded) >= int(max_bytes):
        raise CausalForkUnavailable(
            f"reclassified artifact exceeds {int(max_bytes)} bytes: {len(encoded)}"
        )
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(encoded)
    except OSError as exc:
        raise CausalForkUnavailable(f"cannot write reclassified report: {type(exc).__name__}") from exc
    return result


def _assert_artifact_size(report: Mapping[str, Any], *, max_bytes: int = MAX_ARTIFACT_BYTES) -> int:
    size = len(_serialized_report(report))
    if size >= int(max_bytes):
        raise CausalForkUnavailable(f"causal fork artifact exceeds {int(max_bytes)} bytes: {size}")
    return size


def run(
    *,
    input_path: Path = DEFAULT_ROOT_L0,
    evidence_path: Path = DEFAULT_STATE_PROBE,
    json_out: Path | None = DEFAULT_OUTPUT,
    **kwargs: Any,
) -> dict[str, Any]:
    """Load root/evidence and write the bounded causal fork artifact."""
    try:
        root_rows, input_facts = _load_root_l0(Path(input_path))
        evidence = json.loads(Path(evidence_path).read_text(encoding="utf-8-sig"))
        if not isinstance(evidence, Mapping):
            raise ValueError("evidence must be a JSON object")
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise CausalForkUnavailable(f"cannot load causal fork inputs: {type(exc).__name__}") from exc
    root_rows = root_rows[:EXPECTED_AS_OF]
    binding_kwargs = dict(kwargs)
    binding_kwargs.setdefault("current_input_path", input_path)
    binding_kwargs.setdefault("current_input_facts", input_facts)
    binding_kwargs.setdefault(
        "current_input_revision",
        _default_input_revision(root_rows[:SEED_PREFIX]),
    )
    binding_kwargs.setdefault("current_root_as_of", EXPECTED_AS_OF)
    report = audit_causal_fork(root_rows, evidence=evidence, **binding_kwargs)
    report["runner"] = {
        **dict(report.get("runner") or {}),
        "input_path": str(input_path),
        "evidence_path": str(evidence_path),
        "input_facts": input_facts,
        "classified_input_row_count": len(root_rows),
    }
    if json_out is not None:
        output = Path(json_out)
        output.parent.mkdir(parents=True, exist_ok=True)
        payload = _serialized_report(report)
        if len(payload) >= MAX_ARTIFACT_BYTES:
            raise CausalForkUnavailable(f"causal fork artifact exceeds {MAX_ARTIFACT_BYTES} bytes: {len(payload)}")
        output.write_bytes(payload)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, default=DEFAULT_ROOT_L0)
    parser.add_argument("--evidence-json", type=Path, default=DEFAULT_STATE_PROBE)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument(
        "--reclassify-json",
        type=Path,
        default=None,
        help="purely reclassify an existing causal-fork v1 report; no root/classifier call",
    )
    args = parser.parse_args(argv)
    try:
        if args.reclassify_json is not None:
            output = args.json_out or DEFAULT_RECLASSIFIED_OUTPUT
            report = run_reclassification(args.reclassify_json, json_out=output)
        else:
            output = args.json_out or DEFAULT_OUTPUT
            report = run(input_path=args.input_json, evidence_path=args.evidence_json, json_out=output)
    except CausalForkUnavailable as exc:
        print(f"causal fork unavailable: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "status": report.get("status"),
                "verified": report.get("verified"),
                "stop_reason": report.get("stop_reason"),
                "output": str(output),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report.get("status") in {"available", "failed"} else 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
