"""Compact, audit-only state-chain probe for the frozen three-walk schedule.

The probe is intentionally separate from the authoritative classifier.  It
compares a cold ``force_full`` result with an incremental result for the same
root prefix, while also comparing the *forward state* that the next
incremental call will consume.  The output keeps only bounded state samples
and hashes; it never serializes the large persisted state arrays.  This makes
the artifact suitable for checking state contamination and latent
incremental drift without turning the diagnostic into another production
state store.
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
from scripts.audit.analyze_l0_manual_gold_current_code import (  # noqa: E402
    _load_root_l0,
)


SCHEMA_VERSION = "l0_three_walk_state_chain_probe_v1"
DIAGNOSTIC_RULE_VERSION = "l0_three_walk_state_chain_probe_frozen_root_v1"
EXPECTED_AS_OF = 5020
SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
SEED_PREFIX = int(replay.SEED_PREFIX)
PREFIXES = tuple(int(value) for value in replay.PREFIXES)

DEFAULT_ROOT_L0 = replay.DEFAULT_ROOT_L0
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_state_chain_probe_asof5020_20260901.json"
)


# The state has four diagnostic lanes.  Observation paths are explicit rather
# than a recursive "drop every key named revision/dependency" rule: a nested
# classifier row may legitimately contain a field with either name and that
# field is part of the forward state.  The top-level contract/input bindings
# are also explicit, because they belong in ``contract`` rather than in the
# forward classifier lane.
_TOP_LEVEL_CONTRACT_KEYS = frozenset(
    {
        "schema_version",
        "root_index_base",
        "symbol",
        "base_level",
        "algorithm_revision",
        "input_revision",
        "market_input_revision",
        "input_segment_count",
        "input_row_count",
        "input_prefix_revisions",
        "highest_materialized_level",
    }
)
_TOP_LEVEL_STORED_KEYS = frozenset(
    {
        "dependency",
        "dependency_closure",
        "revision",
        "state_revision",
        "current_manifest_revision",
    }
)
_TOP_LEVEL_OBSERVATION_KEYS = frozenset(
    {
        "generated_at",
        "generated_timestamp",
        "timing",
        "timings",
        "timings_ms",
        "elapsed_ms",
        "elapsed_seconds",
        "duration_ms",
        "duration_seconds",
        "observations",
        "diagnostics",
    }
)
_LEVEL_OBSERVATION_KEYS = frozenset(
    {
        "timing",
        "timings",
        "timings_ms",
        "elapsed_ms",
        "elapsed_seconds",
        "duration_ms",
        "duration_seconds",
        "generated_at",
        "generated_timestamp",
    }
)
_RANGE_KEYS = (
    "root_range",
    "range",
    "bounds",
    "segment_range",
    "source_range",
)


class StateChainProbeUnavailable(ValueError):
    """Raised at the CLI boundary when the frozen root cannot be loaded."""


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


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_scalar(value: Any) -> Any:
    """Return a JSON-safe scalar without making a large string expansion."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    return str(value)


def _normalise_range(value: Any) -> list[int] | None:
    if isinstance(value, Mapping):
        left = value.get("left", value.get("start", value.get("start_idx")))
        right = value.get("right", value.get("end", value.get("end_idx")))
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        left, right = value
    else:
        return None
    left_i = _int_or_none(left)
    right_i = _int_or_none(right)
    if left_i is None or right_i is None or right_i < left_i:
        return None
    return [left_i, right_i]


def _row_range(value: Any) -> list[int] | None:
    if not isinstance(value, Mapping):
        return _normalise_range(value)
    for key in _RANGE_KEYS:
        result = _normalise_range(value.get(key))
        if result is not None:
            return result
    for key in ("segment_indices", "source_root_l0_segment_indices", "member_indices"):
        raw = value.get(key)
        if isinstance(raw, (list, tuple)) and raw:
            numbers = [_int_or_none(item) for item in raw]
            if all(item is not None for item in numbers):
                return [min(numbers), max(numbers)]
    left = _int_or_none(value.get("start_seg_idx", value.get("start")))
    right = _int_or_none(value.get("end_seg_idx", value.get("end")))
    return [left, right] if left is not None and right is not None and right >= left else None


def _is_observation_path(path: Sequence[str]) -> bool:
    """Return whether ``path`` is an explicitly non-forward observation."""
    parts = tuple(str(item) for item in path)
    if not parts:
        return False
    if len(parts) == 1 and (
        parts[0] in _TOP_LEVEL_CONTRACT_KEYS
        or parts[0] in _TOP_LEVEL_STORED_KEYS
        or parts[0] in _TOP_LEVEL_OBSERVATION_KEYS
    ):
        return True
    # Production level entries may carry timing observations directly under a
    # level object.  This wildcard is intentionally limited to the known
    # ``levels -> L<n>`` path; timing-like fields in a persisted unit row are
    # not silently discarded.
    if len(parts) == 3 and parts[0] == "levels" and re.fullmatch(r"L\d+", parts[1], re.IGNORECASE):
        return parts[2] in _LEVEL_OBSERVATION_KEYS
    # A deliberately named observation container is an observation lane.  It
    # is not a generic recursive key-name filter.
    return bool(parts[0] == "observations")


def _forward_clean(value: Any, *, path: Sequence[str] = ()) -> Any:
    """Remove only explicitly registered observation/contract paths."""
    if isinstance(value, Mapping):
        output: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            child_path = (*path, name)
            if _is_observation_path(child_path):
                continue
            output[name] = _forward_clean(item, path=child_path)
        return output
    if isinstance(value, (list, tuple)):
        return [_forward_clean(item, path=(*path, "[]")) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_forward_clean(item, path=(*path, "[]")) for item in value), key=_canonical)
    return value


def _bounded(
    value: Any,
    *,
    depth: int = 0,
    path: Sequence[str] = (),
    drop_observations: bool = True,
) -> Any:
    """Bound a state value while retaining samples, ranges and a full hash.

    Lists intentionally expose ``count``, ``sha256``, and at most two first
    and two last items.  The hash still detects a change in the middle of a
    large list, while the JSON artifact never expands that list.
    """
    if depth > 6:
        cleaned = _forward_clean(value, path=path) if drop_observations else value
        return {"sha256": _sha256(cleaned), "type": type(value).__name__}
    if isinstance(value, Mapping):
        if len(value) > 64:
            # Mapping values can be as large as the persisted root/provenance
            # payload.  Keep a deterministic bounded sample and a hash of the
            # complete value; never emit all keys merely because the value is
            # a mapping rather than a list.
            items = sorted(value.items(), key=lambda pair: str(pair[0]))
            sample = dict(items[:8])
            return {
                "count": len(value),
                "sha256": _sha256(
                    _forward_clean(value) if drop_observations else value
                ),
                "sample": {
                    str(key): _bounded(
                        item,
                        depth=depth + 1,
                        path=(*path, str(key)),
                        drop_observations=drop_observations,
                    )
                    for key, item in sample.items()
                },
            }
        output: dict[str, Any] = {}
        for key, item in sorted(value.items(), key=lambda pair: str(pair[0])):
            name = str(key)
            child_path = (*path, name)
            if drop_observations and _is_observation_path(child_path):
                continue
            output[name] = _bounded(
                item,
                depth=depth + 1,
                path=child_path,
                drop_observations=drop_observations,
            )
        return output
    if isinstance(value, (tuple, set, frozenset)):
        value = list(value)
    if isinstance(value, list):
        cleaned = _forward_clean(value, path=path) if drop_observations else value
        first = value[:2]
        last = value[-2:] if len(value) > 2 else value[:]
        return {
            "count": len(value),
            "sha256": _sha256(cleaned),
            "first_ranges": [item for item in (_row_range(row) for row in first) if item is not None],
            "last_ranges": [item for item in (_row_range(row) for row in last) if item is not None],
            "first": [
                _bounded(
                    item,
                    depth=depth + 1,
                    path=(*path, "first", str(index)),
                    drop_observations=drop_observations,
                )
                for index, item in enumerate(first)
            ],
            "last": [
                _bounded(
                    item,
                    depth=depth + 1,
                    path=(*path, "last", str(index)),
                    drop_observations=drop_observations,
                )
                for index, item in enumerate(last)
            ],
        }
    return _safe_scalar(value)


def _infer_input_prefix(state: Mapping[str, Any]) -> int | None:
    for key in ("input_segment_count", "input_row_count", "count", "as_of_root_idx"):
        value = _int_or_none(state.get(key))
        if value is not None and value >= 0:
            return value
    revisions = state.get("input_prefix_revisions")
    if isinstance(revisions, (list, tuple)):
        return len(revisions)
    levels = state.get("levels")
    if isinstance(levels, Mapping):
        l0 = levels.get("L0")
        if isinstance(l0, Mapping):
            segments = l0.get("segments")
            if isinstance(segments, list):
                return len(segments)
            for key in ("final_units", "root_provenance"):
                rows = l0.get(key)
                if isinstance(rows, list):
                    ends = [_row_range(row) for row in rows if isinstance(row, Mapping)]
                    if ends:
                        return max(item[1] for item in ends if item is not None)
    return None


def _state_from_value(value: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    nested = value.get("next_state")
    if isinstance(nested, Mapping):
        return nested
    return value


def _stored_observations(state: Mapping[str, Any]) -> dict[str, Any]:
    observations: dict[str, Any] = {}
    for key, value in state.items():
        name = str(key)
        if name in _TOP_LEVEL_OBSERVATION_KEYS:
            # Keep observation fields bounded as well.  This branch is never
            # consulted by forward diffing.
            observations[name] = _bounded(value, drop_observations=False)
    return observations


def _contract_value(key: str, value: Any) -> Any:
    if key == "input_prefix_revisions" and isinstance(value, (list, tuple)):
        return {"count": len(value), "sha256": _sha256(value)}
    return _safe_scalar(value)


def _derive_dependency(state: Mapping[str, Any], prefix: int | None) -> Any:
    """Call the production dependency closure, retaining only its certificate."""
    if prefix is None:
        return None
    try:
        from chan_recursive_engine.pipeline import same_level_recursive

        dependency = same_level_recursive._dependency_closure(state, int(prefix))
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
        return {"status": "unavailable", "reason": f"dependency_error:{type(exc).__name__}"}
    return _bounded(dependency) if isinstance(dependency, Mapping) else dependency


def canonical_state_manifest(
    state: Mapping[str, Any] | None,
    *,
    prefix: int | None = None,
) -> dict[str, Any]:
    """Build a compact state manifest with forward and diagnostic lanes.

    ``contract`` records binding fields, ``forward_state`` contains the
    bounded/hashes-only classifier state, ``derived_dependency`` is freshly
    recomputed by production ``_dependency_closure``, and
    ``stored_diagnostic`` preserves the state's stored dependency/revision
    metadata without making it part of forward equality.
    """
    raw_state = _state_from_value(state)
    inferred_prefix = _infer_input_prefix(raw_state)
    effective_prefix = int(prefix) if prefix is not None else inferred_prefix
    forward = _forward_clean(raw_state)
    forward_state = _bounded(forward)
    if not isinstance(forward_state, Mapping):
        forward_state = {"value": forward_state}
    else:
        forward_state = dict(forward_state)
    forward_state["sha256"] = _sha256(forward)

    contract = {
        "schema_version": raw_state.get("schema_version"),
        "root_index_base": raw_state.get("root_index_base"),
        "symbol": raw_state.get("symbol"),
        "base_level": raw_state.get("base_level"),
        "algorithm_revision": raw_state.get("algorithm_revision"),
        "input_segment_count": effective_prefix,
        "input_revision": raw_state.get("input_revision"),
        "market_input_revision": raw_state.get("market_input_revision"),
        "input_prefix_revisions": _contract_value(
            "input_prefix_revisions", raw_state.get("input_prefix_revisions")
        ),
        "highest_materialized_level": raw_state.get("highest_materialized_level"),
    }
    stored_dependency = raw_state.get("dependency", raw_state.get("dependency_closure"))
    stored_revision = raw_state.get("revision", raw_state.get("state_revision"))
    return {
        "contract": contract,
        "forward_state": forward_state,
        "derived_dependency": _derive_dependency(raw_state, effective_prefix),
        "stored_dependency": (
            _bounded(stored_dependency, drop_observations=False)
            if stored_dependency is not None
            else None
        ),
        "stored_revision": _safe_scalar(stored_revision),
        "stored_observations": _stored_observations(raw_state),
    }


def _first_difference(left: Any, right: Any, path: str = "") -> tuple[str, Any, Any] | None:
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        keys = sorted(set(str(key) for key in left) | set(str(key) for key in right))
        for key in keys:
            left_value = left.get(key, _MISSING)
            right_value = right.get(key, _MISSING)
            child = f"{path}.{key}" if path else key
            if left_value is _MISSING or right_value is _MISSING:
                return child, None if left_value is _MISSING else left_value, None if right_value is _MISSING else right_value
            found = _first_difference(left_value, right_value, child)
            if found is not None:
                return found
        return None
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return f"{path}.length", len(left), len(right)
        for index, (left_value, right_value) in enumerate(zip(left, right)):
            found = _first_difference(left_value, right_value, f"{path}[{index}]")
            if found is not None:
                return found
        return None
    if left != right:
        return path, left, right
    return None


_MISSING = object()


def _normalise_forward_path(path: str) -> str:
    # ``first``/``last`` are the bounded sample slots.  Expose the logical
    # classifier-state path to callers, which is stable even if sample layout
    # changes.
    path = re.sub(r"\.first\[(\d+)\]", r"[\1]", path)
    path = re.sub(r"\.last\[(\d+)\]", r"[\1]", path)
    if path.endswith(".sha256"):
        return path
    return path


def _path_text(path: Sequence[str]) -> str:
    result = ""
    for part in path:
        if part.startswith("["):
            result += part
        elif not result:
            result = part
        else:
            result += f".{part}"
    return result


def _first_forward_raw_difference(
    left: Any,
    right: Any,
    *,
    path: Sequence[str] = (),
) -> tuple[str, Any, Any] | None:
    """Stream through cleaned structures and stop at the first leaf change.

    The traversal intentionally does not build an expanded copy of a state
    list.  Only the two values at the first difference are returned; callers
    bound those values before placing them in the JSON artifact.
    """
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        keys = sorted(set(str(key) for key in left) | set(str(key) for key in right))
        for key in keys:
            child = (*path, key)
            if _is_observation_path(child):
                continue
            left_present = key in left or any(str(raw_key) == key for raw_key in left)
            right_present = key in right or any(str(raw_key) == key for raw_key in right)
            left_value = next((raw_value for raw_key, raw_value in left.items() if str(raw_key) == key), _MISSING)
            right_value = next((raw_value for raw_key, raw_value in right.items() if str(raw_key) == key), _MISSING)
            if not left_present or not right_present:
                return _path_text(child), None if left_value is _MISSING else left_value, None if right_value is _MISSING else right_value
            found = _first_forward_raw_difference(left_value, right_value, path=child)
            if found is not None:
                return found
        return None
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        if len(left) != len(right):
            return f"{_path_text(path)}.length", len(left), len(right)
        for index, (left_value, right_value) in enumerate(zip(left, right)):
            found = _first_forward_raw_difference(
                left_value,
                right_value,
                path=(*path, f"[{index}]"),
            )
            if found is not None:
                return found
        return None
    if isinstance(left, (set, frozenset)) or isinstance(right, (set, frozenset)):
        left_clean = sorted((_forward_clean(item) for item in left), key=_canonical) if isinstance(left, (set, frozenset)) else left
        right_clean = sorted((_forward_clean(item) for item in right), key=_canonical) if isinstance(right, (set, frozenset)) else right
        return _first_forward_raw_difference(left_clean, right_clean, path=path)
    if left != right:
        return _path_text(path), left, right
    return None


def first_forward_state_diff(
    cold_state: Mapping[str, Any] | None,
    incremental_state: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Return the first forward-state difference, ignoring diagnostics."""
    cold_raw = _state_from_value(cold_state)
    incremental_raw = _state_from_value(incremental_state)
    found = _first_forward_raw_difference(cold_raw, incremental_raw)
    if found is None:
        return {
            "equal": True,
            "path": None,
            "raw_path": None,
            "cold": None,
            "incremental": None,
            "relevance": None,
        }
    raw_path, cold_value, incremental_value = found
    logical_path = _normalise_forward_path(raw_path.removeprefix("forward_state."))
    return {
        "equal": False,
        "path": logical_path,
        "raw_path": raw_path,
        "cold": _bounded(cold_value, drop_observations=False),
        "incremental": _bounded(incremental_value, drop_observations=False),
        "relevance": "forward_classifier_state",
    }


def _public_lanes(value: Mapping[str, Any]) -> dict[str, Any]:
    projection = failure_diagnostic.canonical_decision_projection(value)
    return {
        "partition": projection.get("partition", {}),
        "formal_projection": projection.get("formal_projection", {}),
    }


def first_public_lane_diff(
    cold_outcome: Mapping[str, Any],
    incremental_outcome: Mapping[str, Any],
) -> dict[str, Any]:
    """Compare only canonical partition/formal public lanes."""
    cold = _public_lanes(cold_outcome)
    incremental = _public_lanes(incremental_outcome)
    try:
        diff = failure_diagnostic.first_structural_diff(cold, incremental)
    except (KeyError, TypeError, ValueError, IndexError):
        diff = {"equal": False, "lane": "unavailable", "path": None, "full": None, "incremental": None}
    if not isinstance(diff, Mapping):
        return {"equal": False, "lane": "unavailable", "path": None}
    result = dict(diff)
    result["cold_public_sha256"] = _sha256(cold)
    result["incremental_public_sha256"] = _sha256(incremental)
    # Never return an unbounded projection in a compact artifact.
    result.pop("full", None)
    result.pop("incremental", None)
    return result


def _default_classifier(rows: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
    from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_authoritative

    return classify_same_level_authoritative(rows, **kwargs)


def _default_input_revision(rows: Sequence[Mapping[str, Any]]) -> str:
    return replay._default_input_revision(rows)


def _default_algorithm_revision() -> str:
    return replay._default_algorithm_revision()


def _call_classifier(
    classifier: Callable[..., Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
    *,
    previous_state: Mapping[str, Any] | None,
    force_full: bool,
    symbol: str,
    base_level: str,
    algorithm_revision: str,
) -> dict[str, Any]:
    outcome = classifier(
        # The caller supplies a fresh deep copy for every scheduled call.  Do
        # not shallow-copy here: nested input mutation is part of the probe's
        # evidence and must be observable at the call boundary.
        rows,
        symbol=symbol,
        base_level=base_level,
        previous_state=previous_state,
        algorithm_revision=algorithm_revision,
        force_full=force_full,
    )
    if not isinstance(outcome, Mapping):
        raise ValueError("authoritative classifier returned a non-object")
    return dict(outcome)


def _validate_schedule(
    root_count: int,
    prefixes: Sequence[int],
    seed_prefix: int,
    *,
    strict_schedule: bool,
) -> list[str]:
    reasons: list[str] = []
    values: list[int] = []
    for value in prefixes:
        number = _int_or_none(value)
        if number is None:
            reasons.append("prefix_schedule_invalid")
            continue
        values.append(number)
    if len(values) != len(tuple(prefixes)) or values != sorted(set(values)):
        reasons.append("prefix_schedule_invalid")
    if seed_prefix < 1 or any(value <= seed_prefix or value > root_count for value in values):
        reasons.append("prefix_schedule_invalid")
    if strict_schedule and (seed_prefix != SEED_PREFIX or tuple(values) != PREFIXES):
        reasons.append("prefix_schedule_manifest_drift")
    return list(dict.fromkeys(reasons))


def _state_check(
    state: Mapping[str, Any] | None,
    rows: Sequence[Mapping[str, Any]],
    *,
    state_validator: Callable[..., Mapping[str, Any]] | None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str],
    algorithm_revision: str,
    symbol: str,
    base_level: str,
    validate_inputs: bool,
    expected_prefix: int | None = None,
    predecessor: bool = False,
) -> dict[str, Any]:
    if not isinstance(state, Mapping):
        return {"valid": False, "reason": "state_missing"}
    inferred_count = _infer_input_prefix(state)
    generic: dict[str, Any] = {
        "valid": inferred_count is not None,
        "input_segment_count": inferred_count,
        "validation_skipped": not validate_inputs and state_validator is None,
    }
    if inferred_count is None:
        generic["reason"] = "state_input_count_missing"
    elif expected_prefix is not None and inferred_count > int(expected_prefix):
        generic.update({"valid": False, "reason": "state_input_count_exceeds_prefix"})
    elif expected_prefix is not None and not predecessor and inferred_count != int(expected_prefix):
        generic.update({"valid": False, "reason": "state_input_count_not_current_prefix"})
    # A predecessor is expected to be strictly shorter than the target prefix;
    # a materialized cold/incremental next_state is expected to cover it.
    generic["append_only"] = bool(
        inferred_count is not None
        and expected_prefix is not None
        and inferred_count < int(expected_prefix)
    )
    # Validators are part of the diagnostic boundary too.  Give them private
    # copies so an over-eager validator cannot mutate the chain state or the
    # frozen root while merely inspecting it.
    validation_state = _copy(state)
    validation_rows = _copy(list(rows))
    try:
        if state_validator is None and not validate_inputs:
            result = generic
        elif state_validator is not None:
            result = state_validator(
                validation_state,
                validation_rows,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
            )
        else:
            result = replay._state_validation(
                validation_state,
                validation_rows,
                state_validator=None,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
            )
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
        return {"valid": False, "reason": f"state_validation_error:{type(exc).__name__}"}
    supplied = dict(result) if isinstance(result, Mapping) else {"valid": bool(result)}
    # Keep the generic count/append contract visible even when the injected
    # validator only returns a bare boolean.  A production validator remains
    # authoritative for its own validity reason.
    supplied.setdefault("input_segment_count", inferred_count)
    supplied.setdefault("append_only", generic["append_only"])
    supplied.setdefault("validation_skipped", generic["validation_skipped"])
    supplied["valid"] = bool(supplied.get("valid")) and bool(generic.get("valid"))
    if predecessor:
        supplied["append_only"] = bool(supplied.get("append_only")) and bool(generic["append_only"])
        if not supplied["append_only"] and supplied["valid"]:
            supplied["valid"] = False
            supplied.setdefault("reason", "predecessor_not_append_only")
    return supplied


def _safe_outcome_state(outcome: Mapping[str, Any]) -> Mapping[str, Any] | None:
    state = outcome.get("next_state") if isinstance(outcome, Mapping) else None
    return state if isinstance(state, Mapping) else None


def _compact_exception(prefix: int, kind: str, exc: BaseException) -> dict[str, Any]:
    return {"prefix": int(prefix), "kind": kind, "status": "failed", "reason": f"{kind}:{type(exc).__name__}"}


def _lane_diff(cold_manifest: Mapping[str, Any], incremental_manifest: Mapping[str, Any], lane: str) -> dict[str, Any]:
    """Compare one manifest lane without returning an expanded state value."""
    cold_value = cold_manifest.get(lane)
    incremental_value = incremental_manifest.get(lane)
    found = _first_difference(cold_value, incremental_value, lane)
    if found is None:
        return {"equal": True, "lane": lane, "path": None, "cold": None, "incremental": None}
    path, cold_leaf, incremental_leaf = found
    return {
        "equal": False,
        "lane": lane,
        "path": path,
        "cold": _bounded(cold_leaf, drop_observations=False),
        "incremental": _bounded(incremental_leaf, drop_observations=False),
    }


def _mutation_check(
    predecessor_before: Mapping[str, Any] | None,
    predecessor_after: Mapping[str, Any] | None,
    input_before: Sequence[Mapping[str, Any]],
    input_after: Sequence[Mapping[str, Any]],
) -> dict[str, bool]:
    """Compare the exact objects supplied to one classifier invocation."""
    return {
        "predecessor_state_mutated": bool(predecessor_after != predecessor_before),
        "input_rows_mutated": bool(list(input_after) != list(input_before)),
    }


def audit_state_chain_probe(
    root_rows: Sequence[Mapping[str, Any]],
    *,
    classifier: Callable[..., Mapping[str, Any]] | None = None,
    prefixes: Sequence[int] = PREFIXES,
    seed_prefix: int = SEED_PREFIX,
    symbol: str = SYMBOL,
    base_level: str = BASE_LEVEL,
    algorithm_revision: str | None = None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str] | None = None,
    state_validator: Callable[..., Mapping[str, Any]] | None = None,
    validate_inputs: bool = True,
    strict_schedule: bool = True,
) -> dict[str, Any]:
    """Run the seed + cold/incremental chain with bounded evidence only."""
    if not isinstance(root_rows, Sequence):
        raise ValueError("root_rows must be a sequence")
    target_prefixes = tuple(int(value) for value in prefixes)
    reasons = _validate_schedule(
        len(root_rows),
        target_prefixes,
        int(seed_prefix),
        strict_schedule=strict_schedule,
    )
    if reasons:
        return {
            "schema_version": SCHEMA_VERSION,
            "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
            "status": "failed",
            "verified": False,
            "production_eligible": False,
            "failure_categories": reasons,
            "prefix_schedule": {"seed": int(seed_prefix), "prefixes": list(target_prefixes)},
            "calls": {"total": 0, "force_full": 0, "incremental": 0},
            "replays": [],
            "temporal_safety": {
                "future_data_bounded_by_prefix_input": False,
                "same_level_incremental_full_parity": "not_verified",
                "state_contamination": "not_verified",
                "repainting": "not_verified",
                "predecessor_incremental_state_chain_integrity": "not_verified",
                "upstream_kline_to_l0_causality": "not_verified",
                "historical_terminal_lifecycle_reconstruction": "not_verified",
            },
        }

    classifier = classifier or _default_classifier
    input_revision = input_revision or _default_input_revision
    algorithm_revision = str(algorithm_revision or _default_algorithm_revision())
    categories: list[str] = []
    records: list[dict[str, Any]] = []
    mutation_events: list[dict[str, Any]] = []
    mutation_prefixes: list[int] = []
    row_mutation_prefixes: list[int] = []
    force_count = 0
    incremental_count = 0
    first_latent_prefix: int | None = None
    first_latent_diff: dict[str, Any] | None = None
    first_forward_prefix: int | None = None
    first_forward_diff: dict[str, Any] | None = None
    first_public_prefix: int | None = None
    first_public_diff: dict[str, Any] | None = None
    public_diverged = False
    predecessor_checks: list[dict[str, Any]] = []
    state_checks: list[dict[str, Any]] = []
    cold_successes: list[bool] = []
    incremental_successes: list[bool] = []
    seed_force_success = False

    # Every classifier call receives a distinct deep-copied row sequence.  A
    # row mutation must never be able to contaminate the frozen root used by a
    # later cold replay.
    seed_call_rows = _copy(list(root_rows[: int(seed_prefix)]))
    seed_rows_before = _copy(seed_call_rows)
    seed_predecessor_before: Mapping[str, Any] | None = None
    seed_predecessor_after: Mapping[str, Any] | None = None
    try:
        seed_outcome = _call_classifier(
            classifier,
            seed_call_rows,
            previous_state=None,
            force_full=True,
            symbol=symbol,
            base_level=base_level,
            algorithm_revision=algorithm_revision,
        )
        force_count += 1
        seed_state = _safe_outcome_state(seed_outcome)
        seed_mutation = _mutation_check(
            seed_predecessor_before,
            seed_predecessor_after,
            seed_rows_before,
            seed_call_rows,
        )
        seed_record: dict[str, Any] = {
            "prefix": int(seed_prefix),
            "kind": "seed",
            "force_full": {
                "update_mode": seed_outcome.get("update_mode"),
                "requires_full_audit": seed_outcome.get("requires_full_audit"),
            },
            "state_manifest": canonical_state_manifest(seed_state, prefix=int(seed_prefix)),
            "mutation_check": seed_mutation,
        }
        seed_check = _state_check(
            seed_state,
            seed_call_rows,
            state_validator=state_validator,
            input_revision=input_revision,
            algorithm_revision=algorithm_revision,
            symbol=symbol,
            base_level=base_level,
            validate_inputs=validate_inputs,
            expected_prefix=int(seed_prefix),
        )
        seed_record["state_validation"] = seed_check
        state_checks.append(seed_check)
        seed_force_success = (
            isinstance(seed_state, Mapping)
            and seed_outcome.get("update_mode") == "forced_full_recompute"
            and seed_outcome.get("requires_full_audit") is True
        )
        if not seed_force_success:
            categories.append("seed_not_forced_full")
        if not seed_check.get("valid"):
            categories.append("seed_state_invalid")
        if seed_mutation["predecessor_state_mutated"]:
            mutation_prefixes.append(int(seed_prefix))
            categories.append("predecessor_state_mutation")
        if seed_mutation["input_rows_mutated"]:
            row_mutation_prefixes.append(int(seed_prefix))
            categories.append("input_predecessor_mutation")
        mutation_events.append({"prefix": int(seed_prefix), "kind": "seed", **seed_mutation})
        records.append(seed_record)
        chain_state: Mapping[str, Any] | None = _copy(seed_state) if isinstance(seed_state, Mapping) else None
        chain_prefix: int | None = int(seed_prefix) if chain_state is not None else None
    except (KeyError, TypeError, ValueError, IndexError, OSError, RuntimeError) as exc:
        mutation = _mutation_check(None, None, seed_rows_before, seed_call_rows)
        state_checks.append({"valid": False, "reason": "seed_call_failed"})
        mutation_events.append({"prefix": int(seed_prefix), "kind": "seed", **mutation})
        if mutation["predecessor_state_mutated"]:
            mutation_prefixes.append(int(seed_prefix))
            categories.append("predecessor_state_mutation")
        if mutation["input_rows_mutated"]:
            row_mutation_prefixes.append(int(seed_prefix))
            categories.append("input_predecessor_mutation")
        records.append({
            **_compact_exception(int(seed_prefix), "seed", exc),
            "kind": "seed",
            "mutation_check": mutation,
            "state_validation": {"valid": False, "reason": "seed_call_failed"},
        })
        categories.append("seed_call_failed")
        chain_state = None
        chain_prefix = None

    for prefix in target_prefixes:
        row: dict[str, Any] = {"prefix": int(prefix)}

        # Check the actual predecessor against the current prefix *before* the
        # incremental call.  This is independent of whether the full input
        # freeze check is enabled.
        predecessor_check = _state_check(
            chain_state,
            _copy(list(root_rows[: int(prefix)])),
            state_validator=state_validator,
            input_revision=input_revision,
            algorithm_revision=algorithm_revision,
            symbol=symbol,
            base_level=base_level,
            validate_inputs=validate_inputs,
            expected_prefix=int(prefix),
            predecessor=True,
        )
        predecessor_checks.append(predecessor_check)
        row["predecessor_validation"] = predecessor_check
        if not predecessor_check.get("valid") or not predecessor_check.get("append_only"):
            categories.append("predecessor_state_invalid")

        cold_call_rows = _copy(list(root_rows[: int(prefix)]))
        cold_rows_before = _copy(cold_call_rows)
        cold: dict[str, Any] = {}
        cold_state: Mapping[str, Any] | None = None
        cold_mutation = {"predecessor_state_mutated": False, "input_rows_mutated": False}
        cold_state_check: dict[str, Any] = {"valid": False, "reason": "cold_call_not_run"}
        try:
            cold = _call_classifier(
                classifier,
                cold_call_rows,
                previous_state=None,
                force_full=True,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
            )
            force_count += 1
            cold_state = _safe_outcome_state(cold)
            cold_state_check = _state_check(
                cold_state,
                cold_call_rows,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
                symbol=symbol,
                base_level=base_level,
                validate_inputs=validate_inputs,
                expected_prefix=int(prefix),
            )
            state_checks.append(cold_state_check)
            cold_mutation = _mutation_check(None, None, cold_rows_before, cold_call_rows)
            cold_success = bool(
                isinstance(cold_state, Mapping)
                and cold.get("update_mode") == "forced_full_recompute"
                and cold.get("requires_full_audit") is True
                and cold_state_check.get("valid")
            )
            cold_successes.append(cold_success)
            if not cold_success:
                categories.append("cold_not_forced_full")
            row["cold"] = {
                "update_mode": cold.get("update_mode"),
                "requires_full_audit": cold.get("requires_full_audit"),
                "state_manifest": canonical_state_manifest(cold_state, prefix=int(prefix)),
                "state_validation": cold_state_check,
            }
        except (KeyError, TypeError, ValueError, IndexError, OSError, RuntimeError) as exc:
            cold_mutation = _mutation_check(None, None, cold_rows_before, cold_call_rows)
            categories.append("cold_call_failed")
            cold_successes.append(False)
            state_checks.append(cold_state_check)
            row["cold"] = {
                **_compact_exception(int(prefix), "cold", exc),
                "mutation_check": cold_mutation,
                "state_validation": cold_state_check,
            }
            cold = {}
            cold_state = None
        mutation_events.append({"prefix": int(prefix), "kind": "cold", **cold_mutation})
        row.setdefault("mutation_check", {})["cold_input_rows_mutated"] = cold_mutation["input_rows_mutated"]
        if cold_mutation["input_rows_mutated"]:
            row_mutation_prefixes.append(int(prefix))
            categories.append("input_predecessor_mutation")

        previous_for_call = _copy(chain_state) if isinstance(chain_state, Mapping) else None
        previous_before_call = _copy(previous_for_call)
        incremental_call_rows = _copy(list(root_rows[: int(prefix)]))
        incremental_rows_before = _copy(incremental_call_rows)
        incremental: dict[str, Any] = {}
        incremental_state: Mapping[str, Any] | None = None
        incremental_mutation = {"predecessor_state_mutated": False, "input_rows_mutated": False}
        incremental_state_check: dict[str, Any] = {"valid": False, "reason": "incremental_call_not_run"}
        predecessor_source = "missing" if chain_prefix is None else (
            "seed_full" if chain_prefix == int(seed_prefix) else f"incremental:{chain_prefix}"
        )
        row["predecessor_state_source"] = predecessor_source
        try:
            incremental = _call_classifier(
                classifier,
                incremental_call_rows,
                previous_state=previous_for_call,
                force_full=False,
                symbol=symbol,
                base_level=base_level,
                algorithm_revision=algorithm_revision,
            )
            incremental_count += 1
            incremental_state = _safe_outcome_state(incremental)
            incremental_mutation = _mutation_check(
                previous_before_call,
                previous_for_call,
                incremental_rows_before,
                incremental_call_rows,
            )
            incremental_state_check = _state_check(
                incremental_state,
                incremental_call_rows,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
                symbol=symbol,
                base_level=base_level,
                validate_inputs=validate_inputs,
                expected_prefix=int(prefix),
            )
            state_checks.append(incremental_state_check)
            incremental_success = bool(
                isinstance(incremental_state, Mapping)
                and incremental.get("update_mode") == "incremental"
                and incremental.get("requires_full_audit") is False
                and incremental_state_check.get("valid")
            )
            incremental_successes.append(incremental_success)
            if not incremental_success:
                categories.append("incremental_not_exercised")
            latent_diff = first_forward_state_diff(cold_state or {}, incremental_state or {})
            public_diff = first_public_lane_diff(cold, incremental)
            cold_manifest = canonical_state_manifest(cold_state, prefix=int(prefix))
            incremental_manifest = canonical_state_manifest(incremental_state, prefix=int(prefix))
            lane_comparison = {
                lane: _lane_diff(cold_manifest, incremental_manifest, lane)
                for lane in (
                    "contract",
                    "forward_state",
                    "derived_dependency",
                    "stored_dependency",
                    "stored_revision",
                    "stored_observations",
                )
            }
            lane_comparison["public"] = public_diff
            row["incremental"] = {
                "update_mode": incremental.get("update_mode"),
                "requires_full_audit": incremental.get("requires_full_audit"),
                "state_manifest": incremental_manifest,
                "state_validation": incremental_state_check,
            }
            row["forward_state_diff"] = latent_diff
            row["public_diff"] = public_diff
            row["lane_comparison"] = lane_comparison
            if not latent_diff.get("equal") and first_latent_prefix is None:
                if public_diff.get("equal") and not public_diverged:
                    first_latent_prefix = int(prefix)
                    first_latent_diff = latent_diff
            if not latent_diff.get("equal") and first_forward_prefix is None:
                first_forward_prefix = int(prefix)
                first_forward_diff = latent_diff
            if not public_diff.get("equal") and first_public_prefix is None:
                first_public_prefix = int(prefix)
                first_public_diff = public_diff
            if not public_diff.get("equal"):
                public_diverged = True
            if not latent_diff.get("equal"):
                categories.append("forward_state_drift")
            if not public_diff.get("equal"):
                categories.append("public_lane_drift")
            for lane, comparison in lane_comparison.items():
                if lane in {"public", "stored_dependency", "stored_revision", "stored_observations"} or not isinstance(comparison, Mapping) or comparison.get("equal"):
                    continue
                categories.append(f"{lane}_drift")
            if incremental_mutation["predecessor_state_mutated"]:
                mutation_prefixes.append(int(prefix))
                categories.append("predecessor_state_mutation")
            if incremental_mutation["input_rows_mutated"]:
                row_mutation_prefixes.append(int(prefix))
                categories.append("input_predecessor_mutation")
            # The next chain link is always an independent copy of the
            # incremental result.  A cold result is never fed forward.
            chain_state = _copy(incremental_state) if isinstance(incremental_state, Mapping) else None
            chain_prefix = int(prefix) if chain_state is not None else None
        except (KeyError, TypeError, ValueError, IndexError, OSError, RuntimeError) as exc:
            incremental_mutation = _mutation_check(
                previous_before_call,
                previous_for_call,
                incremental_rows_before,
                incremental_call_rows,
            )
            incremental_count += 1
            incremental_successes.append(False)
            categories.append("incremental_call_failed")
            state_checks.append(incremental_state_check)
            row["incremental"] = {
                **_compact_exception(int(prefix), "incremental", exc),
                "mutation_check": incremental_mutation,
                "state_validation": incremental_state_check,
            }
            row["forward_state_diff"] = {"equal": False, "path": None, "relevance": "unavailable"}
            row["public_diff"] = {"equal": False, "lane": "unavailable", "path": None}
            chain_state = None
            chain_prefix = None
            if incremental_mutation["predecessor_state_mutated"]:
                mutation_prefixes.append(int(prefix))
                categories.append("predecessor_state_mutation")
            if incremental_mutation["input_rows_mutated"]:
                row_mutation_prefixes.append(int(prefix))
                categories.append("input_predecessor_mutation")
        row["mutation_check"] = {
            **row.get("mutation_check", {}),
            "predecessor_state_mutated": incremental_mutation["predecessor_state_mutated"],
            "input_rows_mutated": incremental_mutation["input_rows_mutated"],
        }
        mutation_events.append({"prefix": int(prefix), "kind": "incremental", **incremental_mutation})
        records.append(row)

    # Every non-observation lane is independently visible.  These booleans
    # are deliberately used by the verification result instead of allowing a
    # broad state hash to hide which lane diverged.
    lane_drift = {
        lane: any(
            isinstance(record.get("lane_comparison"), Mapping)
            and isinstance(record["lane_comparison"].get(lane), Mapping)
            and not record["lane_comparison"][lane].get("equal")
            for record in records
        )
        for lane in (
            "contract",
            "forward_state",
            "derived_dependency",
            "public",
        )
    }
    stored_observation_drift = {
        lane: any(
            isinstance(record.get("lane_comparison"), Mapping)
            and isinstance(record["lane_comparison"].get(lane), Mapping)
            and not record["lane_comparison"][lane].get("equal")
            for record in records
        )
        for lane in ("stored_dependency", "stored_revision", "stored_observations")
    }
    failure_categories = list(dict.fromkeys(categories))
    all_state_valid = bool(state_checks) and all(item.get("valid") is True for item in state_checks)
    all_predecessor_valid = bool(predecessor_checks) and all(
        item.get("valid") is True and item.get("append_only") is True
        for item in predecessor_checks
    )
    cold_ok = len(cold_successes) == len(target_prefixes) and all(cold_successes)
    incremental_ok = len(incremental_successes) == len(target_prefixes) and all(incremental_successes)
    mutation_free = not mutation_prefixes and not row_mutation_prefixes
    # ``verified`` is intentionally stricter than merely having made the
    # calls: it requires state validation at every point, cold markers,
    # genuine incremental markers, and no lane/mutation drift.
    verified = bool(
        all_state_valid
        and all_predecessor_valid
        and seed_force_success
        and cold_ok
        and incremental_ok
        and mutation_free
        and not any(lane_drift.values())
    )
    public_parity = not lane_drift["public"] and incremental_count == len(target_prefixes)
    temporal = {
        "future_data_bounded_by_prefix_input": True,
        "future_data_used_for_candidate_generation": "not_verified",
        "same_level_incremental_full_parity": "verified_conditional_on_frozen_root" if verified and public_parity else "not_verified",
        "state_contamination": "detected" if not mutation_free else "not_detected_by_probe",
        "repainting": "not_verified",
        "predecessor_incremental_state_chain_integrity": "verified_conditional_on_frozen_root" if verified else "not_verified",
        "upstream_kline_to_l0_causality": "not_verified",
        "historical_terminal_lifecycle_reconstruction": "not_verified",
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "available" if verified else "failed",
        "verified": verified,
        "production_eligible": False,
        "failure_categories": failure_categories,
        "prefix_schedule": {"seed": int(seed_prefix), "prefixes": list(target_prefixes)},
        "calls": {
            "total": force_count + incremental_count,
            "force_full": force_count,
            "incremental": incremental_count,
            "expected_force_full": len(target_prefixes) + 1,
            "expected_incremental": len(target_prefixes),
        },
        "state_validation_summary": {
            "all_state_valid": all_state_valid,
            "all_predecessor_valid_append_only": all_predecessor_valid,
            "seed_force_full_success": seed_force_success,
            "cold_success": cold_ok,
            "incremental_success": incremental_ok,
        },
        "lane_validity": {
            **lane_drift,
            # Stored dependency/revision/timing are visible evidence only;
            # they cannot by themselves turn a forward/public parity check
            # into a failure.
            "stored_dependency": True,
            "stored_revision": True,
            "stored_observations": True,
        },
        "stored_lane_observation_drift": stored_observation_drift,
        "first_forward_difference_prefix": first_forward_prefix,
        "first_forward_difference": first_forward_diff,
        "first_latent_state_difference_prefix": first_latent_prefix,
        "first_latent_state_difference": first_latent_diff,
        "first_public_difference_prefix": first_public_prefix,
        "first_public_difference": first_public_diff,
        "predecessor_mutation": {
            "detected": bool(mutation_prefixes or row_mutation_prefixes),
            "prefixes": sorted(set(mutation_prefixes + row_mutation_prefixes)),
            "state_prefixes": list(mutation_prefixes),
            "input_row_prefixes": list(row_mutation_prefixes),
            "events": mutation_events,
        },
        "predecessor_state_mutation_detected": bool(mutation_prefixes),
        "replays": records,
        "temporal_safety": temporal,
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


def run(
    *,
    input_path: Path = DEFAULT_ROOT_L0,
    json_out: Path | None = DEFAULT_OUTPUT,
    **kwargs: Any,
) -> dict[str, Any]:
    """Load the frozen root L0 source and write the compact probe artifact."""
    try:
        root_rows, input_facts = _load_root_l0(Path(input_path))
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        raise StateChainProbeUnavailable(f"cannot load root L0: {type(exc).__name__}") from exc
    report = audit_state_chain_probe(root_rows, **kwargs)
    report["runner"] = {
        **dict(report.get("runner") or {}),
        "input_path": str(input_path),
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
    parser.add_argument("--json-out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        report = run(input_path=args.input_json, json_out=args.json_out)
    except StateChainProbeUnavailable as exc:
        print(f"state-chain probe unavailable: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": report.get("status"), "output": str(args.json_out)}, ensure_ascii=False))
    return 0 if report.get("status") in {"available", "failed"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
