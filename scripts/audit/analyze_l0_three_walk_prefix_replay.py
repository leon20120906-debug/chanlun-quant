"""Labels-free prefix replay companion for the frozen three-walk audit.

The companion is deliberately downstream of the production same-level
classifier.  It replays only prefixes of the frozen root L0 source, rebuilds
the audit candidates without manual data, and compares a cold (``force_full``)
run with the stateful append run.  It is evidence about same-level stability
conditional on the frozen root sequence; it is not a replacement partitioner
and it cannot prove historical K-line-to-L0 causality.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit import analyze_l0_three_walk_role_gate as role_gate  # noqa: E402
from scripts.audit.analyze_l0_manual_gold_current_code import (  # noqa: E402
    _analysis_payload_from_authoritative,
    _load_root_l0,
)
from scripts.audit.analyze_l0_three_walk_rephase import (  # noqa: E402
    audit_three_walk_rephase,
    candidate_summary_hash as _rephase_candidate_summary_hash,
)


SCHEMA_VERSION = "l0_three_walk_prefix_replay_v1"
DIAGNOSTIC_RULE_VERSION = "l0_three_walk_prefix_replay_frozen_root_v1"
EXPECTED_AS_OF = 5020
SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
TRAIN_END = 4524
HOLDOUT_START = 4529
SEED_PREFIX = 3753
PREFIXES = (
    3754,
    3851,
    3854,
    3951,
    4037,
    4202,
    4205,
    4282,
    4290,
    4879,
    4882,
    4906,
    4909,
)

# The IDs are kept in frozen report order for diagnostics.  The registered
# membership digest is lexicographically ordered (the same contract as the
# role-gate helper's candidate_id_manifest), so a change of report order is
# visible as an ordinal warning rather than silently becoming a new candidate.
EXPECTED_GATE_IDS = (
    "w880:7-3-3",
    "w905:5-5-9",
    "w906:5-9-3",
    "w929:3-3-9",
    "w947:7-3-3",
    "w988:7-9-3",
    "w989:9-3-3",
    "w1004:7-3-5",
    "w1006:3-3-11",
    "w1135:5-5-9",
    "w1136:5-3-9",
    "w1136:5-5-7",
    "w1136:5-9-3",
    "w1140:5-3-9",
    "w1141:3-9-7",
)
PREFIX_GATE_ID_MANIFEST_SHA256 = (
    "115b8a0745def5f47eefbb85bbb8417b9448f29f121f67fe333a95a916ed9619"
)
PREFIX_GROUP_MANIFEST_SHA256 = (
    "ff94bfabb8fcf4d5568731e41bb53e37b51d4e0690b186c98cc008e91debf0b6"
)
ROOT_PREFIX_CANONICAL_SHA256 = (
    "e1682ada4a9ec40e9fe8656b00625d3283211d2aaa280d572e9683f8226c810b"
)
CANDIDATE_SUMMARY_SHA256 = (
    "cb609b2913abe0d51c8804dd80906c2cf6c42dd796ac8166964cf7206c43425f"
)
CANDIDATE_ID_MANIFEST_SHA256 = (
    "3c5714517a57625a0adce6e263244de8cc7666ab08747847cc64980c3fd5840b"
)
WINDOW_MECHANICAL_MANIFEST_SHA256 = (
    "4f52107e85c189f2c924948db5e290c6ed29c2f59c587cb0768c4d12f0542245"
)
ROLE_RESCUE_ID_MANIFEST_SHA256 = (
    "9a8efbe812b48c714dc5358b5ac535c4c0c98d4c841ff2a61f01487f5b45de2b"
)
BASELINE_SEMANTIC_FACT_MANIFEST_SHA256 = (
    "56ccaa608e092c426b8aa71014faa40210233297b4bf4a4e3fe28078e2dc26af"
)
EXPECTED_CANDIDATE_COUNT = 1106
EXPECTED_ROLE_RESCUE_COUNT = 235
EXPECTED_WINDOW_COUNT = 391

DEFAULT_FROZEN_REPHASE = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_rephase_asof5020_20260831.json"
)
DEFAULT_ROOT_L0 = role_gate.DEFAULT_ROOT_L0
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_prefix_replay_asof5020_20260901.json"
)

_DROP_PUBLIC_KEYS = frozenset(
    {
        "generated_at",
        "generated_timestamp",
        "timing",
        "timings",
        "timings_ms",
        "elapsed_ms",
        "evaluation_elapsed_ms",
        "dependency",
        "dependency_closure",
        "diagnostics",
        "runner",
        "next_state",
        "input_revision",
        "state_revision",
    }
)
_LABEL_KEYS = frozenset(
    {
        "manual",
        "manual_label",
        "manual_labels",
        "labels",
        "truth",
        "decision",
        "prediction",
        "predictions",
        "gate_scores",
    }
)


class PrefixReplayUnavailable(ValueError):
    """Raised only by the CLI boundary when required frozen evidence is absent."""


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=lambda item: list(item) if isinstance(item, (tuple, set, frozenset)) else str(item),
    )


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer")
    return int(value)


def _pair(value: Any) -> list[int] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        result = [_int(value[0]), _int(value[1])]
    except (TypeError, ValueError):
        return None
    return result if result[1] >= result[0] else None


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _strip_labels(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _strip_labels(item)
            for key, item in value.items()
            if str(key).lower() not in _LABEL_KEYS
        }
    if isinstance(value, list):
        return [_strip_labels(item) for item in value]
    if isinstance(value, tuple):
        return [_strip_labels(item) for item in value]
    return value


def candidate_id_manifest(candidates: Sequence[Mapping[str, Any]] | Sequence[str]) -> dict[str, Any]:
    ids = [
        str(row.get("candidate_id") or "") if isinstance(row, Mapping) else str(row or "")
        for row in candidates
    ]
    ordered = sorted(ids)
    return {"count": len(ordered), "ordered_candidate_ids": ordered, "sha256": _sha256(ordered)}


def _candidate_ranges(candidate: Mapping[str, Any], field: str = "candidate_partition") -> list[list[int]]:
    partition = candidate.get(field)
    if not isinstance(partition, Mapping):
        return []
    raw = partition.get("ranges")
    if isinstance(raw, Mapping):
        raw = [raw.get("left"), raw.get("middle"), raw.get("right")]
    if not isinstance(raw, list) or len(raw) != 3:
        return []
    ranges = [_pair(item) for item in raw]
    return [item for item in ranges if item is not None] if all(item is not None for item in ranges) else []


def _partition_valid(candidate: Mapping[str, Any], field: str) -> bool:
    ranges = _candidate_ranges(candidate, field)
    window = _pair(candidate.get("window_range"))
    if len(ranges) != 3 or window is None:
        return False
    if ranges[0][0] != window[0] or ranges[-1][1] != window[1]:
        return False
    if any(left[1] + 1 != right[0] for left, right in zip(ranges, ranges[1:])):
        return False
    if any((end - start + 1) < 3 or (end - start + 1) % 2 == 0 for start, end in ranges):
        return False
    declared = candidate.get(field, {}).get("lengths") if isinstance(candidate.get(field), Mapping) else None
    return declared is None or list(declared) == [end - start + 1 for start, end in ranges]


def _candidate_id_shape(candidate: Mapping[str, Any]) -> tuple[str, tuple[int, ...]] | None:
    candidate_id = str(candidate.get("candidate_id") or "")
    if ":" not in candidate_id:
        return None
    window_id, encoded = candidate_id.split(":", 1)
    try:
        lengths = tuple(int(value) for value in encoded.split("-"))
    except (TypeError, ValueError):
        return None
    if len(lengths) != 3 or any(length < 3 or length % 2 == 0 for length in lengths):
        return None
    return window_id, lengths


def _block_length(block: Mapping[str, Any]) -> int | None:
    bounds = _pair(block.get("range"))
    return None if bounds is None else bounds[1] - bounds[0] + 1


def _blocks_match(blocks: Any, ranges: Sequence[Sequence[int]]) -> bool:
    return bool(
        isinstance(blocks, list)
        and len(blocks) == len(ranges)
        and all(
            isinstance(block, Mapping)
            and _pair(block.get("range")) == list(bounds)
            and _block_length(block) == bounds[1] - bounds[0] + 1
            for block, bounds in zip(blocks, ranges)
        )
    )


def _mean_movement_endpoint(blocks: Sequence[Mapping[str, Any]]) -> tuple[float, float] | None:
    values: list[tuple[float, float]] = []
    for block in blocks:
        if _block_length(block) is None or _block_length(block) < 5:
            continue
        movement = _numeric(block.get("movement"))
        endpoint = _numeric(block.get("strict_endpoint_extreme_score"))
        if movement is None or endpoint is None:
            return None
        values.append((movement, endpoint))
    if not values:
        return None
    return (sum(item[0] for item in values) / len(values), sum(item[1] for item in values) / len(values))


def _bd_primitives(candidate: Mapping[str, Any]) -> dict[str, Any]:
    """Compute the labels-free B and D primitives used by the frozen gate."""
    result: dict[str, Any] = {"b_pass": False, "d_pass": False, "gate_pass": False}
    try:
        current_ranges = _candidate_ranges(candidate, "current_partition")
        proposed_ranges = _candidate_ranges(candidate, "candidate_partition")
        recomputed = candidate.get("recomputed_gates")
        current_blocks = recomputed.get("current_blocks") if isinstance(recomputed, Mapping) else None
        proposed_blocks = recomputed.get("candidate_blocks") if isinstance(recomputed, Mapping) else None
        comparable = 0
        endpoint_delta = 0.0
        if not isinstance(current_blocks, list) or not isinstance(proposed_blocks, list):
            return result
        for old, new in zip(current_blocks, proposed_blocks):
            if _block_length(old) is None or _block_length(new) is None:
                return result
            if _block_length(old) >= 5 and _block_length(new) >= 5:
                old_endpoint = _numeric(old.get("strict_endpoint_extreme_score"))
                new_endpoint = _numeric(new.get("strict_endpoint_extreme_score"))
                if old_endpoint is not None and new_endpoint is not None:
                    comparable += 1
                    endpoint_delta += new_endpoint - old_endpoint
        current_means = _mean_movement_endpoint(current_blocks)
        proposed_means = _mean_movement_endpoint(proposed_blocks)
        result.update(
            {
                "current_lengths": [len(range(start, end + 1)) for start, end in current_ranges],
                "candidate_lengths": [len(range(start, end + 1)) for start, end in proposed_ranges],
                "comparable_positions": comparable,
                "endpoint_delta": endpoint_delta,
                "current_movement_endpoint_mean": current_means,
                "candidate_movement_endpoint_mean": proposed_means,
                "b_pass": comparable >= 1 and endpoint_delta >= 0.0,
                "d_pass": bool(
                    len(proposed_blocks) == 3
                    and all(block.get("formal_confirmation_status") == "pass" for block in proposed_blocks)
                    and current_means is not None
                    and proposed_means is not None
                    and proposed_means[0] >= current_means[0] - 1e-10
                    and proposed_means[1] >= current_means[1] - 1e-10
                ),
            }
        )
        result["gate_pass"] = bool(result["b_pass"] and result["d_pass"])
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return result
    return result


def _three_walk_neutral_b_and_d_gate(candidate: Mapping[str, Any]) -> bool:
    """Return the registered labels-free mechanical B∧D predicate."""
    try:
        shape = _candidate_id_shape(candidate)
        features = candidate.get("features")
        role_facts = features.get("role_facts") if isinstance(features, Mapping) else None
        production = features.get("production_gates") if isinstance(features, Mapping) else None
        partition = features.get("partition") if isinstance(features, Mapping) else None
        recomputed = candidate.get("recomputed_gates")
        if (
            shape is None
            or shape[0] != str(candidate.get("window_id") or "")
            or not isinstance(role_facts, Mapping)
            or role_facts.get("role_rescued") is not True
            or not isinstance(production, Mapping)
            or production.get("status") != "pass"
            or production.get("all_required_gates_pass") is not True
            or not isinstance(partition, Mapping)
            or tuple(_int(value) for value in partition.get("candidate_lengths") or ()) != shape[1]
            or not isinstance(recomputed, Mapping)
            or recomputed.get("status") != "pass"
        ):
            return False
        statuses = recomputed.get("gate_statuses")
        if not isinstance(statuses, Mapping) or not statuses or any(value != "pass" for value in statuses.values()):
            return False
        current_ranges = _candidate_ranges(candidate, "current_partition")
        proposed_ranges = _candidate_ranges(candidate, "candidate_partition")
        if not _partition_valid(candidate, "current_partition") or not _partition_valid(candidate, "candidate_partition"):
            return False
        if [end - start + 1 for start, end in proposed_ranges] != list(shape[1]):
            return False
        if not _blocks_match(recomputed.get("current_blocks"), current_ranges):
            return False
        if not _blocks_match(recomputed.get("candidate_blocks"), proposed_ranges):
            return False
        primitives = _bd_primitives(candidate)
        return bool(primitives.get("gate_pass"))
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return False


def mechanical_gate_candidates(
    candidates: Sequence[Mapping[str, Any]],
    *,
    gate: Callable[[Mapping[str, Any]], bool] = _three_walk_neutral_b_and_d_gate,
) -> list[Mapping[str, Any]]:
    """Apply the B∧D gate to every rebuilt candidate, preserving source order."""
    return [row for row in candidates if isinstance(row, Mapping) and gate(row)]


def semantic_candidate_key(candidate: Mapping[str, Any]) -> tuple[Any, ...]:
    """Key a candidate by ranges, never by the unstable ``w`` ordinal."""
    window = _pair(candidate.get("window_range"))
    proposed = _candidate_ranges(candidate, "candidate_partition")
    if window is None or len(proposed) != 3:
        raise ValueError("candidate has no semantic range key")
    return (tuple(window), tuple(tuple(bounds) for bounds in proposed))


# Short alias used by audit callers.
candidate_semantic_key = semantic_candidate_key


def _key_json(key: tuple[Any, ...]) -> list[Any]:
    return [list(key[0]), [list(bounds) for bounds in key[1]]]


def _canonical_prefix_group_rows(groups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for row in groups:
        if not isinstance(row, Mapping):
            continue
        value = row.get("feature_available_at", row.get("prefix"))
        try:
            prefix = _int(value)
        except (TypeError, ValueError):
            continue
        ids = row.get("candidate_ids")
        if not isinstance(ids, (list, tuple)):
            ids = []
        normalized.append({"feature_available_at": prefix, "candidate_ids": sorted(str(item) for item in ids)})
    normalized.sort(key=lambda row: row["feature_available_at"])
    return normalized


def prefix_group_manifest(groups: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Return the fixed canonical manifest for the 13 availability groups."""
    rows = _canonical_prefix_group_rows(groups)
    return {"count": len(rows), "groups": rows, "sha256": _sha256(rows)}


canonical_prefix_group_manifest = prefix_group_manifest


def semantic_fact_manifest(
    candidates: Sequence[Mapping[str, Any]],
    *,
    gate: Callable[[Mapping[str, Any]], bool] = _three_walk_neutral_b_and_d_gate,
) -> dict[str, Any]:
    """Hash the fixed mechanical facts for a candidate set.

    The candidate ID is retained only as a range-derived key.  Unstable
    ``w`` ordinals and all labels are excluded from the facts.  Sorting by the
    semantic key makes this manifest independent of report list order while
    still rejecting a same-ID mechanical fact edit.
    """
    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        key = semantic_candidate_key(candidate)
        rows.append({"key": _key_json(key), "facts": _fact_projection(candidate, gate)})
    rows.sort(key=lambda row: _canonical(row["key"]))
    return {"count": len(rows), "rows": rows, "sha256": _sha256(rows)}


def baseline_mechanical_manifests(
    rebuilt_candidates: Sequence[Mapping[str, Any]],
    *,
    gate: Callable[[Mapping[str, Any]], bool] = _three_walk_neutral_b_and_d_gate,
) -> dict[str, Any]:
    """Build immutable rescue, selected-ID, and selected-fact manifests."""
    rebuilt = [row for row in rebuilt_candidates if isinstance(row, Mapping)]
    rescue = [
        row
        for row in rebuilt
        if bool((row.get("role_rescue") or {}).get("eligible"))
        or bool(((row.get("features") or {}).get("role_facts") or {}).get("role_rescued"))
    ]
    selected = mechanical_gate_candidates(rebuilt, gate=gate)
    return {
        "role_rescue_id_manifest": candidate_id_manifest(rescue),
        "mechanical_gate_id_manifest": candidate_id_manifest(selected),
        "semantic_fact_manifest": semantic_fact_manifest(selected, gate=gate),
    }


def validate_baseline_manifests(
    manifests: Mapping[str, Any],
    *,
    strict: bool = True,
) -> dict[str, Any]:
    """Fail closed if fixed-count membership or mechanical facts drift."""
    reasons: list[str] = []
    rescue = manifests.get("role_rescue_id_manifest") if isinstance(manifests, Mapping) else None
    gate_manifest = manifests.get("mechanical_gate_id_manifest") if isinstance(manifests, Mapping) else None
    facts = manifests.get("semantic_fact_manifest") if isinstance(manifests, Mapping) else None
    if not isinstance(rescue, Mapping) or not isinstance(gate_manifest, Mapping) or not isinstance(facts, Mapping):
        return {"valid": False, "reasons": ["baseline_manifest_missing"]}
    for name, manifest in (("role_rescue", rescue), ("mechanical_gate", gate_manifest)):
        ordered = manifest.get("ordered_candidate_ids")
        declared = manifest.get("sha256")
        if not isinstance(ordered, list) or not isinstance(declared, str) or _sha256(ordered) != declared:
            reasons.append(f"{name}_id_manifest_self_hash_mismatch")
    fact_rows = facts.get("rows")
    fact_hash = facts.get("sha256")
    if not isinstance(fact_rows, list) or not isinstance(fact_hash, str) or _sha256(fact_rows) != fact_hash:
        reasons.append("baseline_semantic_fact_manifest_self_hash_mismatch")
    if strict:
        if rescue.get("count") != EXPECTED_ROLE_RESCUE_COUNT or rescue.get("sha256") != ROLE_RESCUE_ID_MANIFEST_SHA256:
            reasons.append("role_rescue_id_manifest_mismatch")
        if gate_manifest.get("count") != len(EXPECTED_GATE_IDS) or gate_manifest.get("sha256") != PREFIX_GATE_ID_MANIFEST_SHA256:
            reasons.append("mechanical_gate_id_manifest_mismatch")
        if facts.get("count") != len(EXPECTED_GATE_IDS) or facts.get("sha256") != BASELINE_SEMANTIC_FACT_MANIFEST_SHA256:
            reasons.append("baseline_semantic_fact_manifest_mismatch")
    return {"valid": not reasons, "reasons": list(dict.fromkeys(reasons))}


def _availability(candidate: Mapping[str, Any]) -> int | None:
    outer = candidate.get("outer_ranges")
    if not isinstance(outer, list) or len(outer) != 2:
        return None
    following = _pair(outer[1])
    return None if following is None else following[1]


def _fact_projection(candidate: Mapping[str, Any], gate: Callable[[Mapping[str, Any]], bool]) -> dict[str, Any]:
    """Select mechanical facts; IDs/ordinals are intentionally excluded."""
    return {
        "window_range": _pair(candidate.get("window_range")),
        "outer_ranges": [_pair(item) for item in candidate.get("outer_ranges") or []]
        if isinstance(candidate.get("outer_ranges"), list)
        else [],
        "current_partition": _strip_labels(candidate.get("current_partition")),
        "candidate_partition": _strip_labels(candidate.get("candidate_partition")),
        "window_guard": _strip_labels(candidate.get("window_guard") or {}),
        "window_status": candidate.get("window_status"),
        "role_rescue": _strip_labels(candidate.get("role_rescue") or {}),
        "role_blocks": _strip_labels(candidate.get("role_blocks") or []),
        "recomputed_gates": _strip_labels(candidate.get("recomputed_gates") or {}),
        "confirmations": _strip_labels(candidate.get("confirmations") or {}),
        "directions": _strip_labels(candidate.get("directions") or []),
        "blocks": _strip_labels(candidate.get("blocks") or []),
        "bd_primitives": _bd_primitives(candidate),
        "gate_pass": bool(gate(candidate)),
    }


def public_decision_state(outcome: Mapping[str, Any]) -> Any:
    """Return the public L0–L4 decision projection without state/timing data."""
    report = outcome.get("report") if isinstance(outcome, Mapping) and isinstance(outcome.get("report"), Mapping) else outcome

    def clean(value: Any) -> Any:
        if isinstance(value, Mapping):
            output: dict[str, Any] = {}
            for key, item in value.items():
                name = str(key)
                lower = name.lower()
                if lower in _DROP_PUBLIC_KEYS or any(token in lower for token in ("timing", "elapsed", "generated_at")):
                    continue
                if lower in {"dependency", "dependency_closure", "diagnostics", "next_state"}:
                    continue
                output[name] = clean(item)
            return output
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, tuple):
            return [clean(item) for item in value]
        return value

    return clean(report)


def public_decision_signature(outcome: Mapping[str, Any]) -> str:
    """Hash final units/formal next units/next ranges across the public levels."""
    return _sha256(public_decision_state(outcome))


def _state_validation(
    state: Mapping[str, Any] | None,
    rows: Sequence[Mapping[str, Any]],
    *,
    state_validator: Callable[..., Mapping[str, Any]] | None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str],
    algorithm_revision: str,
) -> dict[str, Any]:
    if not isinstance(state, Mapping):
        return {"valid": False, "reason": "state_missing", "input_revision_match": False}
    try:
        check = (
            state_validator(
                state,
                rows,
                symbol=SYMBOL,
                base_level=BASE_LEVEL,
                algorithm_revision=algorithm_revision,
            )
            if state_validator is not None
            else _default_state_validator(state, rows, algorithm_revision)
        )
    except (TypeError, ValueError, KeyError, IndexError) as exc:
        check = {"valid": False, "reason": f"state_validation_error:{type(exc).__name__}"}
    check = dict(check) if isinstance(check, Mapping) else {"valid": bool(check)}
    expected_revision = str(input_revision(rows))
    # A predecessor state is validated against the prefix it was materialized
    # from, not against the newly appended target.  The production validator
    # reports this as ``append_only=True``; requiring the full target revision
    # here would reject every legitimate incremental transition.
    expected_state_rows = rows
    if check.get("append_only"):
        raw_count = state.get("input_segment_count", state.get("count"))
        try:
            previous_count = int(raw_count)
        except (TypeError, ValueError):
            previous_count = 0
        if previous_count > 0 and previous_count <= len(rows):
            expected_state_rows = rows[:previous_count]
    expected_state_revision = str(input_revision(expected_state_rows))
    actual_revision = str(state.get("input_revision") or "")
    check["input_revision_match"] = bool(actual_revision and actual_revision == expected_state_revision)
    check["expected_input_revision"] = expected_revision
    check["expected_state_input_revision"] = expected_state_revision
    check["actual_input_revision"] = actual_revision
    check["valid"] = bool(check.get("valid")) and bool(check["input_revision_match"])
    return check


def _default_state_validator(state: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], algorithm_revision: str) -> Mapping[str, Any]:
    from chan_recursive_engine.pipeline.same_level_recursive import validate_same_level_state

    return validate_same_level_state(
        state,
        rows,
        symbol=SYMBOL,
        base_level=BASE_LEVEL,
        algorithm_revision=algorithm_revision,
    )


def _default_input_revision(rows: Sequence[Mapping[str, Any]]) -> str:
    from chan_recursive_engine.pipeline.same_level_recursive import canonical_input_revision

    return canonical_input_revision(rows)


def _default_algorithm_revision() -> str:
    from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision

    return str(sidepath_algorithm_revision())


def force_full_contract(outcome: Mapping[str, Any]) -> dict[str, Any]:
    """Check the authoritative API's top-level cold-replay markers."""
    if not isinstance(outcome, Mapping):
        return {"valid": False, "update_mode": None, "requires_full_audit": None}
    mode = outcome.get("update_mode")
    requires = outcome.get("requires_full_audit")
    return {
        "valid": mode == "forced_full_recompute" and requires is True,
        "update_mode": mode,
        "requires_full_audit": requires,
    }


def _call_classifier(
    classifier: Callable[..., Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    *,
    previous_state: Mapping[str, Any] | None,
    force_full: bool,
    algorithm_revision: str,
) -> dict[str, Any]:
    outcome = classifier(
        [dict(row) for row in rows],
        symbol=SYMBOL,
        base_level=BASE_LEVEL,
        previous_state=previous_state,
        algorithm_revision=algorithm_revision,
        force_full=force_full,
    )
    if not isinstance(outcome, Mapping):
        raise ValueError("authoritative classifier returned a non-object")
    return dict(outcome)


def _analysis_and_rebuild(
    outcome: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    prefix: int,
    analysis_adapter: Callable[..., Any],
    rephase_auditor: Callable[..., Mapping[str, Any]],
    role_rebuilder: Callable[..., Sequence[Mapping[str, Any]]],
    domain_start: int,
    train_end: int,
    holdout_start: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    production_report = outcome.get("report") if isinstance(outcome.get("report"), Mapping) else None
    if production_report is None:
        raise ValueError("authoritative outcome has no report")
    adapted = analysis_adapter(production_report, expected_input_count=int(prefix))
    if isinstance(adapted, tuple) and len(adapted) == 2:
        analysis_payload, production_facts = adapted
    else:
        analysis_payload, production_facts = adapted, {}
    if not isinstance(analysis_payload, Mapping):
        raise ValueError("authoritative analysis payload is unavailable")
    units = analysis_payload.get("units")
    l0_rows = analysis_payload.get("l0")
    if not isinstance(units, list) or not isinstance(l0_rows, list):
        raise ValueError("authoritative analysis payload lacks units/l0")
    fresh = rephase_auditor(
        units,
        l0_rows,
        manual_payload=None,
        domain_start=int(domain_start),
        domain_end=int(prefix),
        train_end=int(train_end),
        holdout_start=int(holdout_start),
    )
    if not isinstance(fresh, Mapping):
        raise ValueError("fresh rephase audit returned a non-object")
    rebuilt = role_rebuilder(
        fresh,
        rows,
        train_end=int(train_end),
        holdout_start=int(holdout_start),
        strict_source=False,
    )
    if not isinstance(rebuilt, Sequence):
        raise ValueError("fresh role rebuild returned no candidate sequence")
    return [dict(row) for row in rebuilt if isinstance(row, Mapping)], dict(production_facts or {})


def _compare_candidate(
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
    *,
    gate: Callable[[Mapping[str, Any]], bool],
) -> tuple[list[str], bool]:
    categories: list[str] = []
    expected_facts = _fact_projection(expected, gate)
    actual_facts = _fact_projection(actual, gate)
    if _candidate_ranges(actual, "current_partition") != _candidate_ranges(expected, "current_partition"):
        categories.append("current_partition_drift")
    if (
        expected_facts["outer_ranges"] != actual_facts["outer_ranges"]
        or expected_facts["window_guard"] != actual_facts["window_guard"]
        or expected_facts["window_status"] != actual_facts["window_status"]
    ):
        categories.append("outer_range_or_guard_drift")
    if (
        expected_facts["role_rescue"] != actual_facts["role_rescue"]
        or expected_facts["role_blocks"] != actual_facts["role_blocks"]
    ):
        categories.append("role_rescue_drift")
    if expected_facts["recomputed_gates"] != actual_facts["recomputed_gates"]:
        categories.append("hard_gate_fact_drift")
    if expected_facts["bd_primitives"] != actual_facts["bd_primitives"]:
        categories.append("hard_gate_fact_drift")
    if expected_facts["gate_pass"] != actual_facts["gate_pass"]:
        categories.append("bd_gate_flip")
    actual_current = _candidate_ranges(actual, "current_partition")
    actual_candidate = _candidate_ranges(actual, "candidate_partition")
    if actual_current and actual_current == actual_candidate:
        categories.append("candidate_became_current_partition")
    structural_equal = not categories
    if structural_equal:
        expected_id = str(expected.get("candidate_id") or "")
        actual_id = str(actual.get("candidate_id") or "")
        if expected_id != actual_id or expected.get("window_position") != actual.get("window_position"):
            categories.append("ordinal_only_drift")
    return list(dict.fromkeys(categories)), structural_equal


def _failed_report(
    categories: Sequence[str],
    *,
    reason: str | None = None,
    input_freeze: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    failure_categories = list(dict.fromkeys(str(item) for item in categories if item))
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "failed",
        "production_eligible": False,
        "failure_categories": failure_categories,
        "reason": reason,
        "input_freeze": dict(input_freeze or {}),
        "baseline": {},
        "prefixes": [],
        "prefix_group_manifest": {},
        "replay_calls": {"force_full": 0, "incremental": 0},
        "temporal_safety": {
            "same_level_prefix_replay": "not_verified",
            "same_level_incremental_full_parity": "not_verified",
            "future_data_used_for_candidate_generation": "not_verified",
            "repainting": "not_verified",
            "state_contamination": "not_verified",
            "predecessor_incremental_state_chain_integrity": "not_verified",
            "upstream_kline_to_l0_causality": "not_verified",
            "historical_terminal_lifecycle_reconstruction": "not_verified",
        },
    }


def audit_prefix_replay(
    frozen_report: Mapping[str, Any],
    root_rows: Sequence[Mapping[str, Any]],
    *,
    prefixes: Sequence[int] = PREFIXES,
    seed_prefix: int = SEED_PREFIX,
    classifier: Callable[..., Mapping[str, Any]] | None = None,
    analysis_adapter: Callable[..., Any] | None = None,
    rephase_auditor: Callable[..., Mapping[str, Any]] | None = None,
    role_rebuilder: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    state_validator: Callable[..., Mapping[str, Any]] | None = None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str] | None = None,
    algorithm_revision: str | None = None,
    gate: Callable[[Mapping[str, Any]], bool] = _three_walk_neutral_b_and_d_gate,
    validate_inputs: bool = True,
    strict_manifests: bool = True,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
) -> dict[str, Any]:
    """Run cold and incremental prefix replay with dependency injection for tests."""
    target_prefixes = tuple(int(value) for value in prefixes)
    categories: list[str] = []
    freeze_evidence: dict[str, Any] = {}
    if not target_prefixes or tuple(sorted(set(target_prefixes))) != target_prefixes:
        return _failed_report(["prefix_schedule_invalid"], reason="prefixes must be strictly increasing")
    if int(seed_prefix) >= target_prefixes[0] or int(seed_prefix) < 1:
        return _failed_report(["seed_prefix_invalid"], reason="seed must precede every target prefix")
    if any(prefix > len(root_rows) for prefix in (*target_prefixes, int(seed_prefix))):
        return _failed_report(["source_prefix_out_of_range"], reason="prefix exceeds root source")
    if strict_manifests and (target_prefixes != PREFIXES or int(seed_prefix) != SEED_PREFIX):
        return _failed_report(["prefix_schedule_manifest_drift"], reason="registered prefix schedule changed")

    try:
        if validate_inputs:
            root_check = role_gate.validate_root_prefix(
                root_rows,
                as_of_root_idx=EXPECTED_AS_OF,
                expected_digest=ROOT_PREFIX_CANONICAL_SHA256,
            )
            frozen_check = role_gate.validate_frozen_inputs(
                frozen_report,
                expected_candidate_count=EXPECTED_CANDIDATE_COUNT,
                source_hash=ROOT_PREFIX_CANONICAL_SHA256,
            )
            range_check = role_gate.validate_candidate_ranges(frozen_report, max_idx=EXPECTED_AS_OF)
            freeze_evidence = {
                "root_prefix": root_check,
                "frozen_report": frozen_check,
                "candidate_ranges": range_check,
            }
            if not root_check.get("valid") or not frozen_check.get("valid") or not range_check.get("valid"):
                reasons = [
                    *root_check.get("reasons", []),
                    *frozen_check.get("reasons", []),
                    *range_check.get("reasons", []),
                ]
                return _failed_report(["source_freeze_mismatch"], reason=",".join(reasons), input_freeze=freeze_evidence)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return _failed_report(["source_freeze_mismatch"], reason=f"freeze_validation_error:{type(exc).__name__}", input_freeze=freeze_evidence)

    classifier = classifier or _default_classifier
    analysis_adapter = analysis_adapter or _analysis_payload_from_authoritative
    rephase_auditor = rephase_auditor or audit_three_walk_rephase
    role_rebuilder = role_rebuilder or role_gate.rebuild_role_gate_candidates
    input_revision = input_revision or _default_input_revision
    algorithm_revision = str(algorithm_revision or _default_algorithm_revision())
    domain_start = 1
    runner = frozen_report.get("runner") if isinstance(frozen_report, Mapping) else None
    if isinstance(runner, Mapping) and isinstance(runner.get("domain"), (list, tuple)) and runner.get("domain"):
        try:
            domain_start = int(runner["domain"][0])
        except (TypeError, ValueError):
            domain_start = 1

    try:
        baseline_rebuilt = role_rebuilder(
            frozen_report,
            root_rows,
            train_end=int(train_end),
            holdout_start=int(holdout_start),
            strict_source=bool(validate_inputs),
        )
        baseline_rebuilt = [dict(row) for row in baseline_rebuilt if isinstance(row, Mapping)]
    except (KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        return _failed_report(
            ["baseline_selection_manifest_drift"],
            reason=f"baseline_role_rebuild_error:{type(exc).__name__}",
            input_freeze=freeze_evidence,
        )

    baseline_manifests = baseline_mechanical_manifests(baseline_rebuilt, gate=gate)
    baseline_gate = mechanical_gate_candidates(baseline_rebuilt, gate=gate)
    baseline_ids = [str(row.get("candidate_id") or "") for row in baseline_gate]
    baseline_manifest = candidate_id_manifest(baseline_gate)
    baseline_rescue_manifest = baseline_manifests["role_rescue_id_manifest"]
    baseline_role_rescue_count = int(baseline_rescue_manifest.get("count") or 0)
    if strict_manifests:
        if len(baseline_rebuilt) != EXPECTED_CANDIDATE_COUNT:
            categories.append("baseline_selection_manifest_drift")
        manifest_check = validate_baseline_manifests(baseline_manifests, strict=True)
        if not manifest_check.get("valid"):
            categories.append("baseline_selection_manifest_drift")
        if set(baseline_ids) != set(EXPECTED_GATE_IDS):
            categories.append("baseline_selection_manifest_drift")

    baseline_by_key: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in baseline_gate:
        try:
            baseline_by_key.setdefault(semantic_candidate_key(row), []).append(row)
        except ValueError:
            categories.append("baseline_selection_manifest_drift")
    if any(len(rows) != 1 for rows in baseline_by_key.values()):
        categories.append("baseline_selection_manifest_drift")

    expected_groups: list[dict[str, Any]] = []
    for prefix in target_prefixes:
        ids = [
            str(row.get("candidate_id") or "")
            for row in baseline_gate
            if _availability(row) == int(prefix)
        ]
        if ids:
            expected_groups.append({"feature_available_at": int(prefix), "candidate_ids": sorted(ids)})
    group_manifest = prefix_group_manifest(expected_groups)
    if strict_manifests:
        if group_manifest.get("count") != len(PREFIXES) or group_manifest.get("sha256") != PREFIX_GROUP_MANIFEST_SHA256:
            categories.append("baseline_selection_manifest_drift")

    previous_incremental_state: Mapping[str, Any] | None = None
    replay_rows: list[dict[str, Any]] = []
    force_count = 0
    incremental_count = 0
    force_outcomes: dict[int, dict[str, Any]] = {}
    incremental_outcomes: dict[int, dict[str, Any]] = {}
    seed_force_check: dict[str, Any] = {"valid": False, "update_mode": None, "requires_full_audit": None}

    # The seed is cold only.  Its state is the sole predecessor for the first
    # incremental target; a force-full target state is never fed to the chain.
    try:
        seed_rows = [dict(row) for row in root_rows[: int(seed_prefix)]]
        seed_outcome = _call_classifier(
            classifier,
            seed_rows,
            previous_state=None,
            force_full=True,
            algorithm_revision=algorithm_revision,
        )
        force_count += 1
        seed_force_check = force_full_contract(seed_outcome)
        if not seed_force_check.get("valid"):
            categories.append("force_full_not_exercised")
        seed_state = seed_outcome.get("next_state")
        seed_check = _state_validation(
            seed_state,
            seed_rows,
            state_validator=state_validator,
            input_revision=input_revision,
            algorithm_revision=algorithm_revision,
        )
        if not seed_check.get("valid"):
            categories.append("state_input_revision_mismatch")
        previous_incremental_state = seed_state if isinstance(seed_state, Mapping) else None
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        categories.append("incremental_not_exercised")
        replay_rows.append({"prefix": int(seed_prefix), "kind": "seed", "status": "failed", "reason": type(exc).__name__})

    for prefix in target_prefixes:
        prefix_row: dict[str, Any] = {
            "prefix": int(prefix),
            "expected_candidate_ids": sorted(
                str(row.get("candidate_id") or "")
                for row in baseline_gate
                if (_availability(row) or -1) <= int(prefix)
            ),
            "force_full": {},
            "incremental": {},
            "candidate_comparison": {},
        }
        force_outcome: dict[str, Any] | None = None
        try:
            prefix_rows = [dict(row) for row in root_rows[: int(prefix)]]
            force_outcome = _call_classifier(
                classifier,
                prefix_rows,
                previous_state=None,
                force_full=True,
                algorithm_revision=algorithm_revision,
            )
            force_count += 1
            force_outcomes[int(prefix)] = force_outcome
            force_check = force_full_contract(force_outcome)
            if not force_check.get("valid"):
                categories.append("force_full_not_exercised")
            prefix_row["force_full"] = {
                "update_mode": force_outcome.get("update_mode"),
                "signature": public_decision_signature(force_outcome),
                "input_row_count": int(prefix),
                "contract": force_check,
            }
            fresh_candidates, production_facts = _analysis_and_rebuild(
                force_outcome,
                prefix_rows,
                prefix=int(prefix),
                analysis_adapter=analysis_adapter,
                rephase_auditor=rephase_auditor,
                role_rebuilder=role_rebuilder,
                domain_start=domain_start,
                train_end=int(train_end),
                holdout_start=int(holdout_start),
            )
            fresh_by_key: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
            for row in fresh_candidates:
                try:
                    fresh_by_key.setdefault(semantic_candidate_key(row), []).append(row)
                except ValueError:
                    continue
            comparison_failures: list[str] = []
            matched_keys: list[tuple[Any, ...]] = []
            candidate_matches: list[dict[str, Any]] = []
            for key, expected_rows in baseline_by_key.items():
                expected = expected_rows[0]
                availability = _availability(expected)
                if availability is None or availability > int(prefix):
                    continue
                matches = fresh_by_key.get(key, [])
                if not matches:
                    comparison_failures.append("candidate_absent_at_declared_availability")
                    candidate_matches.append({"semantic_key": _key_json(key), "status": "absent"})
                    continue
                if len(matches) != 1:
                    comparison_failures.append("candidate_ambiguous")
                    candidate_matches.append({"semantic_key": _key_json(key), "status": "ambiguous", "count": len(matches)})
                    continue
                actual = matches[0]
                actual_availability = _availability(actual)
                if actual_availability is None or actual_availability > int(prefix):
                    comparison_failures.append("candidate_absent_at_declared_availability")
                    continue
                if str(actual.get("window_status") or "") not in {"", "available"} or bool((actual.get("window_guard") or {}).get("reason")):
                    comparison_failures.append("guard_unavailable_at_declared_availability")
                local_failures, _ = _compare_candidate(expected, actual, gate=gate)
                comparison_failures.extend(local_failures)
                matched_keys.append(key)
                candidate_matches.append(
                    {
                        "semantic_key": _key_json(key),
                        "status": "matched" if not local_failures else "failed",
                        "candidate_id": str(actual.get("candidate_id") or ""),
                        "ordinal_only_drift": "ordinal_only_drift" in local_failures,
                        "failures": list(dict.fromkeys(local_failures)),
                    }
                )
            prefix_row["candidate_comparison"] = {
                "matches": candidate_matches,
                "available_expected_count": len(matched_keys) + sum(item.get("status") == "absent" for item in candidate_matches),
                "production_facts": production_facts,
                "failure_categories": list(dict.fromkeys(comparison_failures)),
            }
            categories.extend(comparison_failures)
        except (KeyError, TypeError, ValueError, IndexError, OSError) as exc:
            categories.append("candidate_absent_at_declared_availability")
            prefix_row["force_full"] = {"status": "failed", "reason": f"fresh_rebuild_error:{type(exc).__name__}"}

        try:
            prefix_rows = [dict(row) for row in root_rows[: int(prefix)]]
            state_check_before = _state_validation(
                previous_incremental_state,
                prefix_rows,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
            )
            if not state_check_before.get("valid") or not state_check_before.get("append_only", True):
                categories.append("incremental_not_exercised")
            incremental_outcome = _call_classifier(
                classifier,
                prefix_rows,
                previous_state=previous_incremental_state,
                force_full=False,
                algorithm_revision=algorithm_revision,
            )
            incremental_count += 1
            incremental_outcomes[int(prefix)] = incremental_outcome
            next_state = incremental_outcome.get("next_state")
            state_check_after = _state_validation(
                next_state,
                prefix_rows,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
            )
            update_mode = str(incremental_outcome.get("update_mode") or "")
            incremental_failures: list[str] = []
            if update_mode != "incremental" or incremental_outcome.get("requires_full_audit") is True:
                incremental_failures.append("incremental_not_exercised")
            if not state_check_before.get("valid") or not state_check_after.get("valid"):
                incremental_failures.append("state_input_revision_mismatch")
            if force_outcome is not None and public_decision_signature(force_outcome) != public_decision_signature(incremental_outcome):
                incremental_failures.append("incremental_full_signature_mismatch")
            categories.extend(incremental_failures)
            prefix_row["incremental"] = {
                "update_mode": update_mode,
                "signature": public_decision_signature(incremental_outcome),
                "state_validation_before": state_check_before,
                "state_validation_after": state_check_after,
                "failure_categories": list(dict.fromkeys(incremental_failures)),
            }
            previous_incremental_state = next_state if isinstance(next_state, Mapping) else None
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            categories.append("incremental_not_exercised")
            prefix_row["incremental"] = {"status": "failed", "reason": f"incremental_error:{type(exc).__name__}"}
            previous_incremental_state = None
        replay_rows.append(prefix_row)

    severe = [item for item in categories if item != "ordinal_only_drift"]
    failure_categories = list(dict.fromkeys(str(item) for item in severe))
    status = "failed" if failure_categories else "available"
    all_state_valid = all(
        row.get("incremental", {}).get("state_validation_after", {}).get("valid") is True
        for row in replay_rows
        if row.get("kind") != "seed"
    ) and incremental_count == len(target_prefixes)
    temporal = {
        "same_level_prefix_replay": "verified_conditional_on_frozen_root" if not failure_categories else "not_verified",
        "same_level_incremental_full_parity": "verified_conditional_on_frozen_root" if not failure_categories else "not_verified",
        "future_data_used_for_candidate_generation": "not_verified",
        "future_data_bounded_by_prefix_input": True,
        "repainting": "not_verified",
        "state_contamination": "not_verified",
        "predecessor_incremental_state_chain_integrity": (
            "verified_conditional_on_frozen_root" if all_state_valid and not failure_categories else "not_verified"
        ),
        "upstream_kline_to_l0_causality": "not_verified",
        "historical_terminal_lifecycle_reconstruction": "not_verified",
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": status,
        "production_eligible": False,
        "failure_categories": failure_categories,
        "input_freeze": freeze_evidence,
        "baseline": {
            "candidate_count": len(baseline_rebuilt),
            "role_rescue_count": int(baseline_role_rescue_count),
            "mechanical_gate_count": len(baseline_gate),
            "role_rescue_id_manifest": baseline_rescue_manifest,
            "mechanical_gate_id_manifest": baseline_manifest,
            "registered_mechanical_gate_id_manifest_sha256": PREFIX_GATE_ID_MANIFEST_SHA256,
            "registered_role_rescue_id_manifest_sha256": ROLE_RESCUE_ID_MANIFEST_SHA256,
            "semantic_fact_manifest": baseline_manifests["semantic_fact_manifest"],
            "registered_semantic_fact_manifest_sha256": BASELINE_SEMANTIC_FACT_MANIFEST_SHA256,
        },
        "prefix_schedule": {
            "seed": int(seed_prefix),
            "prefixes": list(target_prefixes),
            "registered_prefix_group_manifest_sha256": PREFIX_GROUP_MANIFEST_SHA256,
            "seed_force_full_contract": seed_force_check,
        },
        "prefix_group_manifest": group_manifest,
        "replay_calls": {
            "force_full": int(force_count),
            "incremental": int(incremental_count),
            "expected_force_full": len(target_prefixes) + 1,
            "expected_incremental": len(target_prefixes),
        },
        "replays": replay_rows,
        "temporal_safety": temporal,
        "runner": {
            "algorithm_revision": algorithm_revision,
            "symbol": SYMBOL,
            "base_level": BASE_LEVEL,
            "root_as_of": EXPECTED_AS_OF,
            "manual_input": False,
            "manual_loaded": False,
            "production_partition_modified": False,
        },
    }


def _default_classifier(rows: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
    from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_authoritative

    return classify_same_level_authoritative(rows, **kwargs)


def run(
    *,
    input_path: Path = DEFAULT_ROOT_L0,
    frozen_path: Path = DEFAULT_FROZEN_REPHASE,
    json_out: Path | None = DEFAULT_OUTPUT,
    **kwargs: Any,
) -> dict[str, Any]:
    """Load the two frozen inputs and execute the labels-free replay."""
    root_rows, input_facts = _load_root_l0(Path(input_path))
    frozen_report = _read_json(Path(frozen_path))
    report = audit_prefix_replay(frozen_report, root_rows, **kwargs)
    report["runner"] = {
        **dict(report.get("runner") or {}),
        "input_path": str(input_path),
        "frozen_rephase_path": str(frozen_path),
        "input_facts": input_facts,
    }
    if json_out is not None:
        output = Path(json_out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, default=DEFAULT_ROOT_L0)
    parser.add_argument("--frozen-rephase", type=Path, default=DEFAULT_FROZEN_REPHASE)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    report = run(input_path=args.input_json, frozen_path=args.frozen_rephase, json_out=args.json_out)
    print(
        json.dumps(
            {
                "schema_version": report.get("schema_version"),
                "status": report.get("status"),
                "failure_categories": report.get("failure_categories"),
                "replay_calls": report.get("replay_calls"),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report.get("status") == "available" else 2


if __name__ == "__main__":
    raise SystemExit(main())
