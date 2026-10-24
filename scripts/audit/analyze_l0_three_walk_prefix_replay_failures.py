"""Diagnose the structural roots of the frozen prefix-replay failures.

This module is intentionally a companion to ``analyze_l0_three_walk_prefix_replay``.
It does not change the classifier, repair code, or the original replay report.  The
companion replays only the five known mismatch prefixes in three isolated episodes,
projects the decision into partition/formal/delivery lanes, and records lifecycle
evidence for the following outer walk.  Any temporal conclusion is conditional on
the frozen root L0 source; this module cannot establish K-line-to-L0 causality.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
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
from scripts.audit import analyze_l0_three_walk_role_gate as role_gate  # noqa: E402
from scripts.audit.analyze_l0_manual_gold_current_code import (  # noqa: E402
    _analysis_payload_from_authoritative,
    _load_root_l0,
)
from scripts.audit.analyze_l0_three_walk_rephase import (  # noqa: E402
    audit_three_walk_rephase,
)


SCHEMA_VERSION = "l0_three_walk_prefix_replay_failure_diagnostic_v1"
DIAGNOSTIC_RULE_VERSION = "l0_three_walk_prefix_replay_failure_frozen_root_v1"
EXPECTED_AS_OF = 5020
SYMBOL = "XAUUSD"
BASE_LEVEL = "1M"
TRAIN_END = 4524
HOLDOUT_START = 4529

ORIGINAL_MISMATCH_PREFIXES = (4205, 4282, 4290, 4906, 4909)
EPISODE_STARTS = (4205, 4906)
EPISODES = ((4205, 4290), (4906, 4909))
ISOLATED_CALL_COUNT = 8
ISOLATED_FORCE_COUNT = 5
ISOLATED_INCREMENTAL_COUNT = 3
FROZEN_DOMAIN_START = 3328

DEFAULT_SOURCE_PREFIX_REPORT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_prefix_replay_asof5020_20260901.json"
)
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
    / "xauusd_l0_three_walk_prefix_replay_failure_diagnostic_20260901.json"
)

# These are the registration values of the frozen inputs.  They are deliberately
# imported as literals rather than inferred from the failure report.
ROOT_PREFIX_CANONICAL_SHA256 = role_gate.ROOT_PREFIX_CANONICAL_SHA256
CANDIDATE_SUMMARY_SHA256 = role_gate.CANDIDATE_SUMMARY_SHA256
BASELINE_SEMANTIC_FACT_MANIFEST_SHA256 = replay.BASELINE_SEMANTIC_FACT_MANIFEST_SHA256
SOURCE_FAILURE_MANIFEST_SHA256 = (
    "6b1209bd6023a78f7079a8e6bcd918c9865d9c1b145d537680e651caf946a278"
)

_LEVELS = tuple(f"L{i}" for i in range(5))
_RANGE_KEYS = (
    "root_range",
    "source_root_l0_range",
    "source_root_range",
    "range",
    "bounds",
    "segment_range",
)
_INDEX_KEYS = (
    "source_root_l0_segment_indices",
    "root_segment_indices",
    "segment_indices",
    "member_indices",
)
_STRUCTURAL_KEYS = frozenset(
    {
        "levels",
        "payload",
        "final_units",
        "next_segments",
        "formal_next_segments",
        "classifier_final_units",
        "pre_fallback_final_units",
        "next_level_segments",
    }
)
_DROP_METADATA_KEYS = frozenset(
    {
        "dependency",
        "dependency_closure",
        "next_state",
        "timing",
        "timings",
        "timings_ms",
        "generated_at",
        "generated_timestamp",
        "elapsed_ms",
        "input_revision",
        "state_revision",
    }
)
_CONFIRMED_VALUES = frozenset({"confirmed", "sure", "pass", "passed", "valid", "complete"})
_PENDING_KEYS = frozenset(
    {
        "boundary_pending",
        "direct_suffix_pending",
        "direct_suffix_pending_predecessor",
        "source_followed_by_boundary_pending",
        "source_walk_right_boundary_pending",
        "residual",
    }
)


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


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _range(value: Any) -> list[int] | None:
    if isinstance(value, Mapping):
        left = value.get("left", value.get("start", value.get("start_idx")))
        right = value.get("right", value.get("end", value.get("end_idx")))
        left_i, right_i = _int_or_none(left), _int_or_none(right)
        return [left_i, right_i] if left_i is not None and right_i is not None and left_i <= right_i else None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    left_i, right_i = _int_or_none(value[0]), _int_or_none(value[1])
    return [left_i, right_i] if left_i is not None and right_i is not None and left_i <= right_i else None


def _row_range(row: Mapping[str, Any]) -> list[int] | None:
    for key in _RANGE_KEYS:
        candidate = _range(row.get(key))
        if candidate is not None:
            return candidate
    for key in _INDEX_KEYS:
        indices = row.get(key)
        if isinstance(indices, (list, tuple)) and indices:
            ints = [_int_or_none(item) for item in indices]
            if all(item is not None for item in ints):
                return [min(ints), max(ints)]
    left = _int_or_none(row.get("start_seg_idx", row.get("start")))
    right = _int_or_none(row.get("end_seg_idx", row.get("end")))
    if left is not None and right is not None and left <= right:
        return [left, right]
    return None


def _level_number(value: Any) -> str | None:
    text = str(value or "")
    match = re.fullmatch(r"L?(\d+)", text, flags=re.IGNORECASE)
    if not match:
        return None
    name = f"L{int(match.group(1))}"
    return name if name in _LEVELS else None


def _level_entries(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    raw = report.get("levels")
    result: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw, Mapping):
        for key, value in raw.items():
            level = _level_number(key)
            if level and isinstance(value, Mapping):
                result[level] = value
    elif isinstance(raw, list):
        for position, value in enumerate(raw):
            if not isinstance(value, Mapping):
                continue
            level = _level_number(value.get("level", value.get("name", position)))
            if level:
                result[level] = value
    return result


def _payload(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    value = entry.get("payload")
    return value if isinstance(value, Mapping) else entry


def _units_from_entry(entry: Mapping[str, Any], names: Sequence[str]) -> list[Mapping[str, Any]]:
    payload = _payload(entry)
    for name in names:
        value = entry.get(name)
        if not isinstance(value, list):
            value = payload.get(name)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, Mapping)]
    return []


def _members(row: Mapping[str, Any]) -> Any:
    for key in _INDEX_KEYS:
        if key in row and isinstance(row.get(key), (list, tuple)):
            return [_copy(item) for item in row[key]]
    value = row.get("members")
    if isinstance(value, (list, tuple)):
        return [_copy(item) for item in value]
    if isinstance(value, Mapping):
        return _copy(value)
    return []


def _geometry(row: Mapping[str, Any]) -> dict[str, Any]:
    explicit = row.get("geometry")
    if isinstance(explicit, Mapping):
        return _copy(dict(explicit))
    keys = (
        "p1",
        "p2",
        "high",
        "low",
        "high_price",
        "low_price",
        "start_price",
        "end_price",
        "dd",
        "gg",
        "zd",
        "zg",
    )
    return {key: _copy(row[key]) for key in keys if key in row}


def _normalise_unit(row: Mapping[str, Any]) -> dict[str, Any]:
    unit_range = _row_range(row)
    unit_type = row.get("unit_type", row.get("type", row.get("kind")))
    count = row.get("segment_count", row.get("count"))
    if count is None and unit_range is not None:
        count = unit_range[1] - unit_range[0] + 1
    return {
        "range": unit_range,
        "unit_type": _copy(unit_type),
        "direction": _copy(row.get("direction")),
        "segment_count": _copy(count),
        "members": _members(row),
        "geometry": _geometry(row),
    }


def _confirmation(row: Mapping[str, Any]) -> Any:
    for key in ("confirmation_state", "formal_confirmation_status", "confirmation", "status"):
        if key in row:
            return _copy(row[key])
    if "is_sure" in row:
        return bool(row["is_sure"])
    if "confirmed" in row:
        return bool(row["confirmed"])
    return None


def _normalise_formal(row: Mapping[str, Any]) -> dict[str, Any]:
    members = _members(row)
    return {
        "range": _row_range(row),
        "direction": _copy(row.get("direction")),
        "unit_type": _copy(row.get("unit_type", row.get("type", row.get("kind")))),
        "confirmation": _confirmation(row),
        "members": members,
        "source_root_l0_segment_indices": _copy(members),
        "root_segment_indices": _copy(members),
        "geometry": _geometry(row),
    }


def _metadata_clean(value: Any) -> Any:
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if _is_dropped_metadata_key(key):
                continue
            name = str(key)
            result[name] = _metadata_clean(item)
        return result
    if isinstance(value, list):
        return [_metadata_clean(item) for item in value]
    if isinstance(value, tuple):
        return [_metadata_clean(item) for item in value]
    return _copy(value)


def _is_dropped_metadata_key(key: Any) -> bool:
    """Return whether a metadata key is observational rather than a decision."""
    lower = str(key).lower()
    if lower in _DROP_METADATA_KEYS:
        return True
    if lower in {
        "elapsed",
        "elapsed_seconds",
        "duration",
        "duration_ms",
        "duration_seconds",
        "timing_ms",
        "generated_at",
        "generated_timestamp",
    }:
        return True
    return lower.endswith(
        (
            "_timing_ms",
            "_timings_ms",
            "_elapsed_ms",
            "_elapsed_seconds",
            "_duration_ms",
            "_duration_seconds",
            "_generated_at",
            "_generated_timestamp",
        )
    )


def _delivery_metadata(report: Mapping[str, Any], outcome: Mapping[str, Any]) -> dict[str, Any]:
    report_meta = {
        str(key): _metadata_clean(value)
        for key, value in report.items()
        if str(key) not in _STRUCTURAL_KEYS
        and str(key) not in {"final_units"}
        and not _is_dropped_metadata_key(key)
    }
    level_meta: dict[str, Any] = {}
    for level, entry in _level_entries(report).items():
        level_meta[level] = {
            str(key): _metadata_clean(value)
            for key, value in entry.items()
            if str(key) not in _STRUCTURAL_KEYS and not _is_dropped_metadata_key(key)
        }
    outcome_meta = {
        str(key): _metadata_clean(value)
        for key, value in outcome.items()
        if str(key) not in {"report", "next_state"}
        and not _is_dropped_metadata_key(key)
    }
    return {"report": report_meta, "levels": level_meta, "outcome": outcome_meta}


def canonical_decision_projection(outcome: Mapping[str, Any]) -> dict[str, Any]:
    """Project an outcome into partition, formal, and delivery decision lanes.

    The first two lanes contain only structural decisions.  Delivery metadata is
    kept separate so a broad public signature cannot turn a timing/state detail
    into an apparent partition change.
    """
    if not isinstance(outcome, Mapping):
        outcome = {}
    report = outcome.get("report") if isinstance(outcome.get("report"), Mapping) else outcome
    levels = _level_entries(report if isinstance(report, Mapping) else {})
    partition: dict[str, Any] = {}
    formal: dict[str, Any] = {}
    for level in _LEVELS:
        entry = levels.get(level, {})
        final_units = _units_from_entry(
            entry,
            ("final_units", "classifier_final_units", "pre_fallback_final_units"),
        )
        next_units = _units_from_entry(entry, ("next_segments", "next_level_segments"))
        formal_units = _units_from_entry(entry, ("formal_next_segments", "formal_segments"))
        partition[level] = [_normalise_unit(item) for item in final_units]
        formal[level] = {
            "next_segments": [_normalise_formal(item) for item in next_units],
            "formal_next_segments": [_normalise_formal(item) for item in formal_units],
        }
    return {
        "partition": partition,
        "formal_projection": formal,
        "delivery_metadata": _delivery_metadata(report if isinstance(report, Mapping) else {}, outcome),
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


def _projection_context(projection: Mapping[str, Any], lane: str, path: str) -> tuple[str | None, int | None, list[int] | None]:
    level_match = re.search(r"\b(L[0-4])\b", path)
    level = level_match.group(1) if level_match else None
    index_match = re.search(r"\[(\d+)\]", path)
    unit = int(index_match.group(1)) if index_match else None
    bounds: list[int] | None = None
    if level is not None and unit is not None:
        branch = projection.get(lane, {})
        if lane == "partition":
            values = branch.get(level, []) if isinstance(branch, Mapping) else []
            if isinstance(values, list) and unit < len(values) and isinstance(values[unit], Mapping):
                bounds = _range(values[unit].get("range"))
        elif lane == "formal_projection" and isinstance(branch, Mapping):
            values = branch.get(level, {})
            if isinstance(values, Mapping):
                for name in ("next_segments", "formal_next_segments"):
                    rows = values.get(name)
                    if isinstance(rows, list) and unit < len(rows) and isinstance(rows[unit], Mapping):
                        bounds = _range(rows[unit].get("range"))
                        if bounds is not None:
                            break
    return level, unit, bounds


def first_structural_diff(full: Mapping[str, Any], incremental: Mapping[str, Any]) -> dict[str, Any]:
    """Return the first deterministic difference across the three lanes."""
    full_projection = full if isinstance(full, Mapping) and "partition" in full else canonical_decision_projection(full)
    incremental_projection = (
        incremental
        if isinstance(incremental, Mapping) and "partition" in incremental
        else canonical_decision_projection(incremental)
    )
    for lane in ("partition", "formal_projection", "delivery_metadata"):
        found = _first_difference(full_projection.get(lane), incremental_projection.get(lane), lane)
        if found is None:
            continue
        path, full_value, incremental_value = found
        level, unit, bounds = _projection_context(full_projection, lane, path)
        if bounds is None:
            _, _, bounds = _projection_context(incremental_projection, lane, path)
        return {
            "equal": False,
            "lane": lane,
            "level": level,
            "unit": unit,
            "range": bounds,
            "path": path,
            "full": _copy(full_value),
            "incremental": _copy(incremental_value),
        }
    return {"equal": True, "lane": None, "level": None, "unit": None, "range": None, "path": None, "full": None, "incremental": None}


def classify_failure(
    full: Mapping[str, Any],
    incremental: Mapping[str, Any],
    *,
    original_schedule_mismatch: bool = False,
    diff: Mapping[str, Any] | None = None,
) -> str:
    """Classify a replay mismatch using the structural lane, not the broad hash."""
    projection_diff = dict(diff or first_structural_diff(full, incremental))
    broad_diff = False
    try:
        broad_diff = replay.public_decision_signature(full) != replay.public_decision_signature(incremental)
    except (TypeError, ValueError):
        broad_diff = _sha256(full) != _sha256(incremental)
    # Force and incremental calls necessarily carry different delivery markers
    # (update mode, audit requirement, and state provenance).  When the actual
    # L0--L4 partition and formal projections are equal, this companion cannot
    # prove that the old full schedule was contaminated: it did not replay the
    # complete historical chain.  Keep the result explicitly unknown.
    structural_lanes_equal = (
        _partition_projection(full) == _partition_projection(incremental)
        and _formal_projection(full) == _formal_projection(incremental)
    )
    if original_schedule_mismatch and structural_lanes_equal:
        return "isolated_replay_not_reproduced"
    if projection_diff.get("equal"):
        if original_schedule_mismatch:
            return "isolated_replay_not_reproduced"
        return "signature_false_positive" if broad_diff else "none"
    lane = projection_diff.get("lane")
    if lane == "delivery_metadata":
        return "signature_false_positive"
    if lane == "formal_projection" and _partition_projection(full) == _partition_projection(incremental):
        return "projection_contract"
    if lane == "partition" and projection_diff.get("level") == "L0":
        return "partition_drift"
    return "local_seam_or_state_reconstruction"


def _partition_projection(value: Mapping[str, Any]) -> Any:
    projection = value if "partition" in value else canonical_decision_projection(value)
    return projection.get("partition")


def _formal_projection(value: Mapping[str, Any]) -> Any:
    projection = value if "formal_projection" in value else canonical_decision_projection(value)
    return projection.get("formal_projection")


def _isolated_structural_equal(full: Mapping[str, Any], incremental: Mapping[str, Any]) -> bool:
    diff = first_structural_diff(full, incremental)
    return bool(diff.get("equal"))


def _report_from_outcome(outcome: Mapping[str, Any]) -> Mapping[str, Any]:
    report = outcome.get("report") if isinstance(outcome, Mapping) else None
    return report if isinstance(report, Mapping) else {}


def _state_from_outcome(outcome: Mapping[str, Any]) -> Mapping[str, Any]:
    state = outcome.get("next_state") if isinstance(outcome, Mapping) else None
    return state if isinstance(state, Mapping) else {}


def _find_l0_final_units(outcome: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    report = _report_from_outcome(outcome)
    entry = _level_entries(report).get("L0", {})
    rows = _units_from_entry(entry, ("final_units", "classifier_final_units", "pre_fallback_final_units"))
    if rows:
        return rows
    state_levels = _level_entries(_state_from_outcome(outcome))
    return _units_from_entry(state_levels.get("L0", {}), ("final_units", "classifier_final_units"))


def _nested_int(mapping: Mapping[str, Any], keys: Sequence[str]) -> int | None:
    for key in keys:
        value = _int_or_none(mapping.get(key))
        if value is not None:
            return value
    return None


def _dependency_root_start(outcome: Mapping[str, Any]) -> int | None:
    state = _state_from_outcome(outcome)
    candidates: list[Mapping[str, Any]] = []
    for source in (state, outcome, _report_from_outcome(outcome)):
        if not isinstance(source, Mapping):
            continue
        for key in ("dependency", "dependency_closure", "lifecycle"):
            value = source.get(key)
            if isinstance(value, Mapping):
                candidates.append(value)
        candidates.append(source)
    for source in candidates:
        value = _nested_int(source, ("root_start", "dependency_root_start", "live_dependency_root_start"))
        if value is not None:
            return value
    return None


def _source_complete_at(outcome: Mapping[str, Any], override: int | None) -> int | None:
    if override is not None:
        return int(override)
    for source in (outcome, _report_from_outcome(outcome), _state_from_outcome(outcome)):
        if not isinstance(source, Mapping):
            continue
        value = _nested_int(
            source,
            (
                "classified_input_row_count",
                "input_segment_count",
                "input_row_count",
                "as_of_root_idx",
            ),
        )
        if value is not None:
            return value
    return None


def _bool_evidence(row: Mapping[str, Any], keys: Sequence[str]) -> bool | None:
    seen = False
    for key in keys:
        if key not in row:
            continue
        seen = True
        value = row.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "yes", "1", "confirmed", "sure", "pass", "passed"}:
                return True
            if lowered in {"false", "no", "0", "pending", "unconfirmed", "blocked"}:
                return False
    return None if not seen else False


def _has_pending_value(value: Any) -> bool:
    if value is None or value is False or value == [] or value == {}:
        return False
    if isinstance(value, Mapping):
        return any(_has_pending_value(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return bool(value)
    return bool(value)


def _formal_status_for_outer(outcome: Mapping[str, Any], bounds: list[int]) -> bool | None:
    report = _report_from_outcome(outcome)
    entry = _level_entries(report).get("L0", {})
    formal_rows = _units_from_entry(entry, ("formal_next_segments", "formal_segments", "next_segments"))
    for row in formal_rows:
        if _row_range(row) != bounds:
            continue
        explicit = _bool_evidence(row, ("confirmed", "is_sure"))
        if explicit is not None:
            return explicit
        value = _confirmation(row)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in _CONFIRMED_VALUES
    return None


def _strict_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1", "confirmed", "sure", "pass", "passed", "complete"}:
            return True
        if lowered in {"false", "no", "0", "pending", "unconfirmed", "blocked", "fail", "failed"}:
            return False
    return None


def _same_range_rows(rows: Sequence[Mapping[str, Any]], bounds: list[int]) -> list[Mapping[str, Any]]:
    return [row for row in rows if isinstance(row, Mapping) and _row_range(row) == bounds]


def _strict_same_range_status(
    rows: Sequence[Mapping[str, Any]],
    *,
    keys: Sequence[str],
    nested_keys: Sequence[str] = (),
) -> tuple[bool, bool | None]:
    """Read a status only from exact-range rows; missing/invalid is unknown."""
    found = False
    values: list[bool] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        containers: list[Mapping[str, Any]] = [row]
        nested = row.get("formal_confirmation")
        if isinstance(nested, Mapping):
            containers.append(nested)
        for container in containers:
            for key in keys:
                if key not in container:
                    continue
                found = True
                parsed = _strict_bool(container.get(key))
                if parsed is None:
                    return False, None
                values.append(parsed)
            for key in nested_keys:
                if key not in container:
                    continue
                found = True
                parsed = _strict_bool(container.get(key))
                if parsed is None:
                    return False, None
                values.append(parsed)
    if not found or not values or len(set(values)) != 1:
        return False, None
    return True, values[0]


def _state_l0_exact_unit(outcome: Mapping[str, Any], bounds: list[int]) -> Mapping[str, Any] | None:
    """Find the exact L0 final unit in production's persisted next_state."""
    state = _state_from_outcome(outcome)
    entry = _level_entries(state).get("L0", {})
    rows = _units_from_entry(entry, ("final_units", "classifier_final_units"))
    matches = _same_range_rows(rows, bounds)
    return matches[0] if len(matches) == 1 else None


def _state_dependency_root_start(outcome: Mapping[str, Any]) -> int | None:
    """Read the dependency closure certificate from next_state only."""
    dependency = _state_from_outcome(outcome).get("dependency")
    if not isinstance(dependency, Mapping):
        return None
    value = _int_or_none(dependency.get("root_start"))
    return value if value is not None and value >= 1 else None


def following_outer_lifecycle(
    outcome: Mapping[str, Any],
    outer_range: Sequence[int],
    *,
    source_complete_at: int | None = None,
) -> dict[str, Any]:
    """Report fail-closed lifecycle certificates for one following outer walk.

    Dynamic state is read from the exact same-range L0 unit in ``next_state``.
    Pending/confirmation evidence is read only from exact same-range report
    ``next_segments``/``formal_next_segments`` (with the former as a fallback
    when the latter omits a field).  No positional or global pending inference
    is allowed here.
    """
    bounds = _range(outer_range)
    if bounds is None:
        return {
            "outer_range": None,
            "source_complete_at": _source_complete_at(outcome, source_complete_at),
            "exact_outer_materialized": False,
            "outer_dynamic": None,
            "direct_suffix_pending": None,
            "formal_confirmed": None,
            "dependency_root_start": None,
            "outside_live_dependency": None,
            "causal_finality_status": "unavailable",
        }
    matched = _state_l0_exact_unit(outcome, bounds)
    exact = matched is not None
    complete_at = _source_complete_at(outcome, source_complete_at)

    dynamic: bool | None = None
    if matched is not None:
        dynamic = _strict_bool(matched.get("dynamic"))

    report = _report_from_outcome(outcome)
    entry = _level_entries(report).get("L0", {})
    next_rows = _units_from_entry(entry, ("next_segments", "next_level_segments"))
    formal_rows = _units_from_entry(entry, ("formal_next_segments", "formal_segments"))
    exact_next = _same_range_rows(next_rows, bounds)
    exact_formal = _same_range_rows(formal_rows, bounds)
    exact_report_rows = [*exact_formal, *exact_next]
    pending_ok, pending_value = _strict_same_range_status(
        exact_report_rows,
        keys=(
            "direct_suffix_pending",
            "direct_suffix_pending_predecessor",
            "source_followed_by_boundary_pending",
            "source_walk_right_boundary_pending",
            "pending",
            "boundary_pending",
        ),
    )
    pending = pending_value if pending_ok else None
    confirmation_ok, confirmation_value = _strict_same_range_status(
        exact_report_rows,
        keys=("confirmed", "is_sure", "formal_confirmed"),
        nested_keys=("confirmation_state", "formal_confirmation_status"),
    )
    formal_confirmed = confirmation_value if confirmation_ok else None

    dependency_start = _state_dependency_root_start(outcome)
    outside = None
    if dependency_start is not None:
        outside = dependency_start > bounds[1]

    if not exact:
        finality = "unavailable"
    elif dynamic is True or pending is True or formal_confirmed is False or outside is False:
        finality = "not_final"
    elif any(value is None for value in (dynamic, pending, formal_confirmed, outside)):
        finality = "unavailable"
    else:
        finality = "causal_final"
    return {
        "outer_range": bounds,
        "source_complete_at": complete_at,
        "exact_outer_materialized": exact,
        "outer_dynamic": dynamic,
        "direct_suffix_pending": pending,
        "formal_confirmed": formal_confirmed,
        "dependency_root_start": dependency_start,
        "outside_live_dependency": outside,
        "causal_finality_status": finality,
    }


def detect_post_finality_repaint(observations: Sequence[Mapping[str, Any]]) -> bool:
    """Detect a later lifecycle downgrade after an earlier causal-final certificate."""
    had_final = False
    for observation in observations:
        if not isinstance(observation, Mapping):
            continue
        status = str(observation.get("causal_finality_status") or observation.get("causal_finality") or "")
        if status == "causal_final":
            had_final = True
            continue
        if had_final and (
            status in {"not_final", "unavailable"}
            or observation.get("outer_dynamic") is True
            or observation.get("exact_outer_materialized") is False
        ):
            return True
    return False


post_finality_repaint = detect_post_finality_repaint


def _candidate_fact(candidate: Mapping[str, Any]) -> dict[str, Any]:
    fields = (
        "candidate_id",
        "window_id",
        "window_position",
        "window_range",
        "outer_ranges",
        "observation_range",
        "feature_available_at",
        "window_guard",
        "window_status",
        "current_partition",
        "candidate_partition",
        "role_rescue",
        "role_blocks",
        "recomputed_gates",
        "features",
        "boundary_edit_signature",
    )
    return {key: _metadata_clean(candidate.get(key)) for key in fields if key in candidate}


def rebuild_candidate_facts(
    outcome: Mapping[str, Any],
    root_rows: Sequence[Mapping[str, Any]],
    *,
    prefix: int | None = None,
    analysis_adapter: Callable[..., Any] | None = None,
    rephase_auditor: Callable[..., Mapping[str, Any]] | None = None,
    role_rebuilder: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    domain_start: int = 1,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
) -> dict[str, Any]:
    """Rebuild labels-free candidate facts from one outcome.

    This function is called independently for force and incremental outcomes.
    ``manual_payload`` is always passed as ``None`` to the rephase auditor.
    """
    analysis_adapter = analysis_adapter or _analysis_payload_from_authoritative
    rephase_auditor = rephase_auditor or audit_three_walk_rephase
    role_rebuilder = role_rebuilder or role_gate.rebuild_role_gate_candidates
    if prefix is None:
        prefix = len(root_rows)
    rows = [dict(row) for row in root_rows[: int(prefix)]]
    report = _report_from_outcome(outcome)
    adapted = analysis_adapter(report, expected_input_count=int(prefix))
    if isinstance(adapted, tuple) and len(adapted) == 2:
        analysis_payload, production_facts = adapted
    else:
        analysis_payload, production_facts = adapted, {}
    if not isinstance(analysis_payload, Mapping):
        raise ValueError("authoritative analysis payload unavailable")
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
    candidates = [dict(row) for row in rebuilt if isinstance(row, Mapping)]
    return {
        "status": "available",
        "input_prefix": int(prefix),
        "candidate_count": len(candidates),
        "candidate_ids": [str(row.get("candidate_id") or "") for row in candidates],
        "facts": [_candidate_fact(row) for row in candidates],
        "production_facts": _metadata_clean(production_facts),
        "manual_payload_used": False,
    }


def _availability(candidate: Mapping[str, Any]) -> int | None:
    for key in ("feature_available_at", "source_complete_at", "available_at"):
        value = _int_or_none(candidate.get(key))
        if value is not None:
            return value
    outer = candidate.get("outer_ranges")
    if isinstance(outer, list) and len(outer) == 2:
        bounds = _range(outer[1])
        if bounds:
            return bounds[1]
    return None


def _candidate_key(candidate: Mapping[str, Any]) -> str:
    try:
        return _canonical(replay.semantic_candidate_key(candidate))
    except (TypeError, ValueError, KeyError):
        return _canonical(
            {
                "window_range": candidate.get("window_range"),
                "candidate_partition": candidate.get("candidate_partition"),
            }
        )


def _selected_baseline_candidates(
    frozen_report: Mapping[str, Any],
    root_rows: Sequence[Mapping[str, Any]],
    *,
    strict: bool,
) -> list[dict[str, Any]]:
    if not strict:
        raw = frozen_report.get("candidates")
        if isinstance(raw, list):
            return [dict(item) for item in raw if isinstance(item, Mapping)]
    rebuilt = role_gate.rebuild_role_gate_candidates(frozen_report, root_rows, strict_source=bool(strict))
    return [dict(item) for item in rebuilt if isinstance(item, Mapping)]


def _baseline_selection_evidence(
    baseline: Sequence[Mapping[str, Any]],
    *,
    strict: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    """Validate the frozen 1106 -> 235 -> 15 selection before comparing.

    The fresh replay is compared only with the 15 registered mechanical gate
    rows.  The complete rebuilt set and both upstream manifests remain in the
    evidence so a same-count replacement cannot be mistaken for the frozen
    baseline.
    """
    rows = [dict(row) for row in baseline if isinstance(row, Mapping)]
    reasons: list[str] = []
    manifests: dict[str, Any] = {}
    try:
        manifests = replay.baseline_mechanical_manifests(rows)
        validation = replay.validate_baseline_manifests(manifests, strict=bool(strict))
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        validation = {"valid": False, "reasons": [f"baseline_manifest_error:{type(exc).__name__}"]}
    reasons.extend(str(item) for item in validation.get("reasons", []))
    rescue_count = int((manifests.get("role_rescue_id_manifest") or {}).get("count") or 0)
    selected = replay.mechanical_gate_candidates(rows)
    selected_ids = {str(row.get("candidate_id") or "") for row in selected}
    # In a synthetic audit the real registered IDs are intentionally absent;
    # compare its provided baseline rows.  Production validation remains
    # exact-count and exact-manifest below.
    if strict:
        if len(rows) != replay.EXPECTED_CANDIDATE_COUNT:
            reasons.append("baseline_candidate_count_mismatch")
        if rescue_count != replay.EXPECTED_ROLE_RESCUE_COUNT:
            reasons.append("baseline_role_rescue_count_mismatch")
        if len(selected) != len(replay.EXPECTED_GATE_IDS) or selected_ids != set(replay.EXPECTED_GATE_IDS):
            reasons.append("baseline_mechanical_gate_count_or_membership_mismatch")
        comparison = [row for row in rows if str(row.get("candidate_id") or "") in set(replay.EXPECTED_GATE_IDS)]
    else:
        comparison = [dict(row) for row in selected]
        if not comparison:
            comparison = rows
    evidence = {
        "candidate_count": len(rows),
        "role_rescue_count": rescue_count,
        "mechanical_gate_count": len(selected),
        "role_rescue_id_manifest": manifests.get("role_rescue_id_manifest", {}),
        "mechanical_gate_id_manifest": manifests.get("mechanical_gate_id_manifest", {}),
        "semantic_fact_manifest": manifests.get("semantic_fact_manifest", {}),
        "validation": validation,
        "comparison_count": len(comparison),
    }
    return comparison, evidence, list(dict.fromkeys(reasons))


def _compare_candidate_facts(
    baseline: Sequence[Mapping[str, Any]],
    fresh: Mapping[str, Any],
    prefix: int,
) -> dict[str, Any]:
    actual = [row for row in fresh.get("facts", []) if isinstance(row, Mapping)] if isinstance(fresh, Mapping) else []
    actual_by_key: dict[str, list[Mapping[str, Any]]] = {}
    for row in actual:
        actual_by_key.setdefault(_candidate_key(row), []).append(row)
    selected = [row for row in baseline if (_availability(row) is None or _availability(row) <= int(prefix))]
    matches: list[dict[str, Any]] = []
    failures: list[str] = []
    for expected in selected:
        key = _candidate_key(expected)
        options = actual_by_key.get(key, [])
        if not options:
            failures.append("candidate_absent_at_declared_availability")
            matches.append({"candidate_id": expected.get("candidate_id"), "status": "absent"})
            continue
        if len(options) != 1:
            failures.append("candidate_ambiguous")
            matches.append({"candidate_id": expected.get("candidate_id"), "status": "ambiguous", "count": len(options)})
            continue
        actual_row = options[0]
        comparable = {key: expected.get(key) for key in ("outer_ranges", "window_guard", "window_status", "candidate_partition", "current_partition", "role_rescue", "role_blocks", "recomputed_gates")}
        observed = {key: actual_row.get(key) for key in comparable}
        row_failures: list[str] = []
        if comparable != observed:
            row_failures.append("candidate_mechanical_fact_drift")
            failures.extend(row_failures)
        matches.append(
            {
                "candidate_id": actual_row.get("candidate_id"),
                "expected_candidate_id": expected.get("candidate_id"),
                "status": "matched" if not row_failures else "failed",
                "failures": row_failures,
            }
        )
    return {
        "available_expected_count": len(selected),
        "matched_count": sum(item.get("status") == "matched" for item in matches),
        "matches": matches,
        "failure_categories": list(dict.fromkeys(failures)),
    }


def _state_check(
    state: Mapping[str, Any] | None,
    rows: Sequence[Mapping[str, Any]],
    *,
    state_validator: Callable[..., Mapping[str, Any]] | None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str],
    algorithm_revision: str,
) -> dict[str, Any]:
    return replay._state_validation(
        state,
        rows,
        state_validator=state_validator,
        input_revision=input_revision,
        algorithm_revision=algorithm_revision,
    )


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


def source_failure_projection(source: Mapping[str, Any]) -> dict[str, Any]:
    """Canonical mechanical identity of the original frozen failure report.

    Only the report contract and registered manifests participate.  Replay
    rows, diagnostics, timing, and any future labels are deliberately omitted
    so a same-count cosmetic edit cannot become a different source failure.
    """
    source = source if isinstance(source, Mapping) else {}
    baseline = source.get("baseline") if isinstance(source.get("baseline"), Mapping) else {}
    group = source.get("prefix_group_manifest") if isinstance(source.get("prefix_group_manifest"), Mapping) else {}
    runner = source.get("runner") if isinstance(source.get("runner"), Mapping) else {}
    def manifest_hash(name: str, registered_name: str) -> Any:
        value = baseline.get(registered_name)
        if value is not None:
            return value
        manifest = baseline.get(name)
        return manifest.get("sha256") if isinstance(manifest, Mapping) else None

    return {
        "schema_version": source.get("schema_version"),
        "diagnostic_rule_version": source.get("diagnostic_rule_version"),
        "root_as_of": _int_or_none(runner.get("root_as_of")),
        "baseline": {
            "candidate_count": _int_or_none(baseline.get("candidate_count")),
            "role_rescue_count": _int_or_none(baseline.get("role_rescue_count")),
            "mechanical_gate_count": _int_or_none(baseline.get("mechanical_gate_count")),
            "role_rescue_id_manifest_sha256": manifest_hash("role_rescue_id_manifest", "registered_role_rescue_id_manifest_sha256"),
            "mechanical_gate_id_manifest_sha256": manifest_hash("mechanical_gate_id_manifest", "registered_mechanical_gate_id_manifest_sha256"),
            "semantic_fact_manifest_sha256": manifest_hash("semantic_fact_manifest", "registered_semantic_fact_manifest_sha256"),
        },
        "prefix_group_manifest": {
            "count": _int_or_none(group.get("count")),
            "sha256": group.get("sha256"),
        },
        "algorithm_revision": runner.get("algorithm_revision"),
        "original_mismatch_prefixes": list(ORIGINAL_MISMATCH_PREFIXES),
        "episode_starts": list(EPISODE_STARTS),
        "episodes": [list(item) for item in EPISODES],
    }


def _validate_failure_source(source: Mapping[str, Any]) -> dict[str, Any]:
    projection = source_failure_projection(source)
    computed_hash = _sha256(projection)
    explicit = source.get("original_mismatch_prefixes")
    if isinstance(explicit, list):
        detected = tuple(sorted({_int_or_none(item) for item in explicit if _int_or_none(item) is not None}))
    else:
        detected_values: set[int] = set()
        for row in source.get("replays", []) if isinstance(source.get("replays"), list) else []:
            if not isinstance(row, Mapping):
                continue
            prefix = _int_or_none(row.get("prefix"))
            if prefix is None:
                continue
            incremental = row.get("incremental") if isinstance(row.get("incremental"), Mapping) else {}
            failures = incremental.get("failure_categories") if isinstance(incremental.get("failure_categories"), list) else []
            if "incremental_full_signature_mismatch" in failures:
                detected_values.add(prefix)
        detected = tuple(sorted(detected_values))
    mismatch_valid = detected == ORIGINAL_MISMATCH_PREFIXES
    hash_valid = bool(SOURCE_FAILURE_MANIFEST_SHA256) and computed_hash == SOURCE_FAILURE_MANIFEST_SHA256
    valid = mismatch_valid and hash_valid
    return {
        "valid": valid,
        "mismatch_manifest_valid": mismatch_valid,
        "canonical_sha256": computed_hash,
        "registered_canonical_sha256": SOURCE_FAILURE_MANIFEST_SHA256,
        "canonical_projection": projection,
        "detected_original_mismatch_prefixes": list(detected),
        "registered_original_mismatch_prefixes": list(ORIGINAL_MISMATCH_PREFIXES),
        "episode_starts": list(EPISODE_STARTS),
        "episodes": [list(item) for item in EPISODES],
        "reason": None if valid else ("source_failure_projection_hash_mismatch" if mismatch_valid else "original_mismatch_manifest_drift"),
    }


def _failed_report(
    categories: Sequence[str],
    *,
    reason: str | None = None,
    input_freeze: Mapping[str, Any] | None = None,
    source_manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "failed",
        "production_eligible": False,
        "failure_categories": list(dict.fromkeys(str(item) for item in categories if item)),
        "reason": reason,
        "source_failure_manifest": dict(source_manifest or {}),
        "input_freeze": dict(input_freeze or {}),
        "calls": {"total": 0, "force_full": 0, "incremental": 0, "expected_total": ISOLATED_CALL_COUNT},
        "chains": [],
        "lifecycle_certificates": [],
        "temporal_safety": {
            "same_level_failure_isolation": "not_verified",
            "same_level_incremental_full_parity": "not_verified",
            "future_data_used_for_candidate_generation": "not_verified",
            "repainting": "not_verified",
            "state_contamination": "not_verified",
            "predecessor_incremental_state_chain_integrity": "not_verified",
            "upstream_kline_to_l0_causality": "not_verified",
            "historical_terminal_lifecycle_reconstruction": "not_verified",
        },
    }


def audit_failure_replay(
    source_failure_report: Mapping[str, Any],
    frozen_report: Mapping[str, Any],
    root_rows: Sequence[Mapping[str, Any]],
    *,
    classifier: Callable[..., Mapping[str, Any]] | None = None,
    analysis_adapter: Callable[..., Any] | None = None,
    rephase_auditor: Callable[..., Mapping[str, Any]] | None = None,
    role_rebuilder: Callable[..., Sequence[Mapping[str, Any]]] | None = None,
    state_validator: Callable[..., Mapping[str, Any]] | None = None,
    input_revision: Callable[[Sequence[Mapping[str, Any]]], str] | None = None,
    algorithm_revision: str | None = None,
    validate_inputs: bool = True,
    strict_manifests: bool = True,
) -> dict[str, Any]:
    """Run the fixed eight-call force/incremental failure isolation audit."""
    categories: list[str] = []
    source_manifest = _validate_failure_source(source_failure_report)
    if strict_manifests and not source_manifest["valid"]:
        return _failed_report(
            ["source_failure_manifest_mismatch"],
            reason=source_manifest.get("reason"),
            source_manifest=source_manifest,
        )
    requested_algorithm_revision = str(algorithm_revision or replay._default_algorithm_revision())
    canonical_algorithm_revision = (
        (source_manifest.get("canonical_projection") or {}).get("algorithm_revision")
        if isinstance(source_manifest.get("canonical_projection"), Mapping)
        else None
    )
    if strict_manifests and requested_algorithm_revision != canonical_algorithm_revision:
        return _failed_report(
            ["algorithm_revision_mismatch"],
            reason="runtime algorithm revision differs from frozen source failure revision",
            source_manifest=source_manifest,
        )
    if not isinstance(root_rows, Sequence):
        return _failed_report(["source_freeze_mismatch"], reason="root source is not a sequence", source_manifest=source_manifest)
    if strict_manifests and len(root_rows) < EXPECTED_AS_OF:
        return _failed_report(["source_freeze_mismatch"], reason="root prefix is shorter than 5020", source_manifest=source_manifest)

    input_revision = input_revision or replay._default_input_revision
    algorithm_revision = requested_algorithm_revision
    classifier = classifier or replay._default_classifier
    analysis_adapter = analysis_adapter or _analysis_payload_from_authoritative
    rephase_auditor = rephase_auditor or audit_three_walk_rephase
    role_rebuilder = role_rebuilder or role_gate.rebuild_role_gate_candidates
    freeze_evidence: dict[str, Any] = {}
    if validate_inputs:
        try:
            root_check = role_gate.validate_root_prefix(
                root_rows,
                as_of_root_idx=EXPECTED_AS_OF,
                expected_digest=ROOT_PREFIX_CANONICAL_SHA256,
            )
            frozen_check = role_gate.validate_frozen_inputs(
                frozen_report,
                expected_candidate_count=role_gate.EXPECTED_CANDIDATE_COUNT,
                source_hash=ROOT_PREFIX_CANONICAL_SHA256,
            )
            range_check = role_gate.validate_candidate_ranges(frozen_report, max_idx=EXPECTED_AS_OF)
            freeze_evidence = {"root_prefix": root_check, "frozen_report": frozen_check, "candidate_ranges": range_check}
            if not root_check.get("valid") or not frozen_check.get("valid") or not range_check.get("valid"):
                reasons = [
                    *root_check.get("reasons", []),
                    *frozen_check.get("reasons", []),
                    *range_check.get("reasons", []),
                ]
                return _failed_report(
                    ["source_freeze_mismatch"],
                    reason=",".join(reasons),
                    input_freeze=freeze_evidence,
                    source_manifest=source_manifest,
                )
        except (KeyError, TypeError, ValueError, OSError) as exc:
            return _failed_report(
                ["source_freeze_mismatch"],
                reason=f"freeze_validation_error:{type(exc).__name__}",
                input_freeze=freeze_evidence,
                source_manifest=source_manifest,
            )

    target_rows = [dict(row) for row in root_rows]
    try:
        baseline = _selected_baseline_candidates(frozen_report, target_rows, strict=bool(validate_inputs and strict_manifests))
    except (KeyError, TypeError, ValueError, IndexError, OSError) as exc:
        return _failed_report(
            ["baseline_selection_manifest_drift"],
            reason=f"baseline_rebuild_error:{type(exc).__name__}",
            input_freeze=freeze_evidence,
            source_manifest=source_manifest,
        )
    comparison_baseline, baseline_evidence, baseline_reasons = _baseline_selection_evidence(
        baseline,
        strict=bool(validate_inputs and strict_manifests),
    )
    if strict_manifests and baseline_reasons:
        return _failed_report(
            ["baseline_selection_manifest_drift"],
            reason=",".join(baseline_reasons),
            input_freeze=freeze_evidence,
            source_manifest=source_manifest,
        )

    call_plan = (
        ("force", 4202, None),
        ("force", 4205, None),
        ("incremental", 4205, 4202),
        ("force", 4882, None),
        ("force", 4906, None),
        ("incremental", 4906, 4882),
        ("force", 4909, None),
        ("incremental", 4909, 4906),
    )
    outcomes: dict[tuple[str, int], dict[str, Any]] = {}
    force_outcomes: dict[int, dict[str, Any]] = {}
    incremental_outcomes: dict[int, dict[str, Any]] = {}
    records: list[dict[str, Any]] = []
    force_count = 0
    incremental_count = 0
    for kind, prefix, predecessor in call_plan:
        rows = target_rows[: int(prefix)]
        previous_state = None
        previous_state_source = None
        predecessor_state_check: dict[str, Any] = {"valid": True, "not_applicable": True}
        if kind == "incremental":
            predecessor_int = int(predecessor or -1)
            # Episode B is a continuous chain: the 4909 append must consume
            # the state produced by incremental 4882->4906, not the separate
            # cold 4906 state.  The earlier episode has no incremental 4202,
            # so its predecessor remains the force 4202 state.
            if predecessor_int in incremental_outcomes:
                previous = incremental_outcomes.get(predecessor_int)
                previous_state_source = f"incremental:{predecessor_int}"
            else:
                previous = force_outcomes.get(predecessor_int)
                previous_state_source = f"force:{predecessor_int}"
            previous_state = previous.get("next_state") if isinstance(previous, Mapping) else None
            predecessor_state_check = _state_check(
                previous_state,
                rows,
                state_validator=state_validator,
                input_revision=input_revision,
                algorithm_revision=algorithm_revision,
            )
            if not predecessor_state_check.get("valid"):
                categories.append("state_input_revision_mismatch")
        record: dict[str, Any] = {
            "kind": kind,
            "prefix": int(prefix),
            "predecessor_prefix": predecessor,
            "previous_state_source": previous_state_source,
            "previous_state_source_prefix": predecessor,
            "predecessor_state_validation": predecessor_state_check,
            "outcome": {},
            "candidate_facts": {},
        }
        try:
            outcome = _call_classifier(
                classifier,
                rows,
                previous_state=previous_state,
                force_full=kind == "force",
                algorithm_revision=algorithm_revision,
            )
            outcomes[(kind, int(prefix))] = outcome
            if kind == "force":
                force_count += 1
                force_outcomes[int(prefix)] = outcome
                contract = replay.force_full_contract(outcome)
                record["contract"] = contract
                if not contract.get("valid"):
                    categories.append("force_full_not_exercised")
            else:
                incremental_count += 1
                incremental_outcomes[int(prefix)] = outcome
                mode = outcome.get("update_mode")
                if mode != "incremental" or outcome.get("requires_full_audit") is True:
                    categories.append("incremental_not_exercised")
                state_after = _state_check(
                    outcome.get("next_state"),
                    rows,
                    state_validator=state_validator,
                    input_revision=input_revision,
                    algorithm_revision=algorithm_revision,
                )
                record["state_validation_after"] = state_after
                if not state_after.get("valid"):
                    categories.append("state_input_revision_mismatch")
            projection = canonical_decision_projection(outcome)
            record["outcome"] = {
                "update_mode": outcome.get("update_mode"),
                "requires_full_audit": outcome.get("requires_full_audit"),
                "broad_signature": replay.public_decision_signature(outcome),
                "projection_hash": _sha256(projection),
                "projection": projection,
            }
            try:
                facts = rebuild_candidate_facts(
                    outcome,
                    target_rows,
                    prefix=int(prefix),
                    analysis_adapter=analysis_adapter,
                    rephase_auditor=rephase_auditor,
                    role_rebuilder=role_rebuilder,
                    domain_start=FROZEN_DOMAIN_START,
                )
            except (KeyError, TypeError, ValueError, IndexError, OSError) as exc:
                facts = {"status": "unavailable", "reason": f"fresh_rebuild_error:{type(exc).__name__}"}
                categories.append("candidate_facts_unavailable")
            record["candidate_facts"] = facts
            record["candidate_comparison"] = _compare_candidate_facts(comparison_baseline, facts, int(prefix))
            categories.extend(record["candidate_comparison"].get("failure_categories", []))
            record["candidate_facts"] = facts
        except (KeyError, TypeError, ValueError, IndexError, OSError) as exc:
            record["status"] = "failed"
            record["reason"] = f"classifier_error:{type(exc).__name__}"
            categories.append("replay_call_failed")
        records.append(record)

    chains: list[dict[str, Any]] = []
    lifecycle_certificates: list[dict[str, Any]] = []
    pair_specs = (("4205", 4202, 4205), ("4906", 4882, 4906), ("4909", 4906, 4909))
    for episode, predecessor, target in pair_specs:
        full = outcomes.get(("force", target))
        incremental = outcomes.get(("incremental", target))
        if full is None or incremental is None:
            categories.append("replay_call_failed")
            chains.append({"episode": episode, "predecessor_prefix": predecessor, "target_prefix": target, "status": "unavailable"})
            continue
        diff = first_structural_diff(full, incremental)
        old_mismatch = target in ORIGINAL_MISMATCH_PREFIXES
        classification = classify_failure(full, incremental, original_schedule_mismatch=old_mismatch, diff=diff)
        if classification not in {"none", "signature_false_positive"}:
            categories.append(classification)
        full_record = next(row for row in records if row.get("kind") == "force" and row.get("prefix") == target)
        incremental_record = next(row for row in records if row.get("kind") == "incremental" and row.get("prefix") == target)
        target_baseline = [row for row in comparison_baseline if (_availability(row) is None or _availability(row) <= target)]
        certs: list[dict[str, Any]] = []
        for candidate in target_baseline:
            outer = candidate.get("outer_ranges")
            if not isinstance(outer, list) or len(outer) != 2:
                continue
            right_outer = _range(outer[1])
            if right_outer is None:
                continue
            full_life = following_outer_lifecycle(full, right_outer, source_complete_at=target)
            incremental_life = following_outer_lifecycle(incremental, right_outer, source_complete_at=target)
            certs.append(
                {
                    "candidate_id": candidate.get("candidate_id"),
                    "following_outer_range": right_outer,
                    "force_full": full_life,
                    "incremental": incremental_life,
                }
            )
        lifecycle_certificates.extend(certs)
        chains.append(
            {
                "episode": episode,
                "predecessor_prefix": predecessor,
                "target_prefix": target,
                "original_schedule_mismatch": old_mismatch,
                "classification": classification,
                "first_structural_diff": diff,
                "force_full": {
                    "prefix": target,
                    "broad_signature": full_record.get("outcome", {}).get("broad_signature"),
                    "projection_hash": full_record.get("outcome", {}).get("projection_hash"),
                    "candidate_facts": full_record.get("candidate_facts", {}),
                },
                "incremental": {
                    "prefix": target,
                    "previous_state_source": incremental_record.get("previous_state_source"),
                    "broad_signature": incremental_record.get("outcome", {}).get("broad_signature"),
                    "projection_hash": incremental_record.get("outcome", {}).get("projection_hash"),
                    "candidate_facts": incremental_record.get("candidate_facts", {}),
                },
                "lifecycle_certificates": certs,
            }
        )

    failure_categories = list(dict.fromkeys(categories))
    status = "available" if not failure_categories else "failed"
    calls_ok = force_count == ISOLATED_FORCE_COUNT and incremental_count == ISOLATED_INCREMENTAL_COUNT and len(records) == ISOLATED_CALL_COUNT
    all_state_valid = all(
        record.get("predecessor_state_validation", {}).get("valid", True)
        and record.get("state_validation_after", {"valid": True}).get("valid", True)
        for record in records
        if record.get("kind") == "incremental"
    )
    temporal = {
        "same_level_failure_isolation": "verified_conditional_on_frozen_root" if calls_ok and not failure_categories else "not_verified",
        "same_level_incremental_full_parity": "verified_conditional_on_frozen_root" if calls_ok and not failure_categories else "not_verified",
        "future_data_used_for_candidate_generation": "not_verified",
        "future_data_bounded_by_prefix_input": True,
        "repainting": "not_verified",
        "state_contamination": "not_verified",
        "predecessor_incremental_state_chain_integrity": (
            "verified_conditional_on_frozen_root" if calls_ok and all_state_valid else "not_verified"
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
        "source_failure_manifest": source_manifest,
        "input_freeze": freeze_evidence,
        "baseline": {
            "candidate_count": len(baseline),
            "role_rescue_count": baseline_evidence.get("role_rescue_count"),
            "mechanical_gate_count": baseline_evidence.get("mechanical_gate_count"),
            "comparison_count": baseline_evidence.get("comparison_count"),
            "manifest_validation": baseline_evidence.get("validation", {}),
            "candidate_summary_hash": frozen_report.get("candidate_summary_hash"),
            "registered_candidate_summary_hash": CANDIDATE_SUMMARY_SHA256,
            "semantic_fact_manifest_sha256": BASELINE_SEMANTIC_FACT_MANIFEST_SHA256,
        },
        "calls": {
            "total": len(records),
            "force_full": force_count,
            "incremental": incremental_count,
            "expected_total": ISOLATED_CALL_COUNT,
            "expected_force_full": ISOLATED_FORCE_COUNT,
            "expected_incremental": ISOLATED_INCREMENTAL_COUNT,
        },
        "chains": chains,
        "lifecycle_certificates": lifecycle_certificates,
        "temporal_safety": temporal,
        "runner": {
            "algorithm_revision": algorithm_revision,
            "symbol": SYMBOL,
            "base_level": BASE_LEVEL,
            "root_as_of": EXPECTED_AS_OF,
            "manual_input": False,
            "manual_loaded": False,
            "production_partition_modified": False,
            "calls_are_isolated": True,
        },
    }


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def run(
    *,
    input_path: Path = DEFAULT_ROOT_L0,
    frozen_path: Path = DEFAULT_FROZEN_REPHASE,
    source_prefix_report_path: Path = DEFAULT_SOURCE_PREFIX_REPORT,
    json_out: Path | None = DEFAULT_OUTPUT,
    **kwargs: Any,
) -> dict[str, Any]:
    """Load root/frozen/original-failure evidence and run without manual data."""
    root_rows, input_facts = _load_root_l0(Path(input_path))
    root_rows = root_rows[:EXPECTED_AS_OF]
    frozen_report = _read_json(Path(frozen_path))
    source_report = _read_json(Path(source_prefix_report_path))
    report = audit_failure_replay(source_report, frozen_report, root_rows, **kwargs)
    report["source_failure_manifest"] = {
        **dict(report.get("source_failure_manifest") or {}),
        "path": str(source_prefix_report_path),
        "original_schema": source_report.get("schema_version"),
    }
    report["runner"] = {
        **dict(report.get("runner") or {}),
        "input_path": str(input_path),
        "frozen_rephase_path": str(frozen_path),
        "source_prefix_report_path": str(source_prefix_report_path),
        "input_facts": input_facts,
        "classified_input_row_count": len(root_rows),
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
    parser.add_argument("--source-prefix-report", "--failure-report", dest="source_prefix_report", type=Path, default=DEFAULT_SOURCE_PREFIX_REPORT)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    report = run(
        input_path=args.input_json,
        frozen_path=args.frozen_rephase,
        source_prefix_report_path=args.source_prefix_report,
        json_out=args.json_out,
    )
    print(json.dumps({"status": report.get("status"), "failure_categories": report.get("failure_categories", [])}, ensure_ascii=False))
    return 0 if report.get("status") == "available" else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
