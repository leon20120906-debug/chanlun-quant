"""Audit-only role-gate companion for the frozen three-walk report.

This module is intentionally downstream of the production classifier.  It
does not feed a rescued walk back into partitioning.  Its job is to make a
reproducible, labels-free feature manifest, attach the three manual sources
without allowing them to overwrite one another, and evaluate a small
pre-registered rule whitelist on a chronological train/holdout split.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
from collections import defaultdict
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit.analyze_l0_manual_gold_current_code import _load_root_l0  # noqa: E402
from scripts.audit.analyze_l0_three_walk_rephase import (  # noqa: E402
    candidate_summary_hash as _rephase_candidate_summary_hash,
)


SCHEMA_VERSION = "l0_three_walk_role_gate_diagnostic_v1"
DIAGNOSTIC_RULE_VERSION = "l0_three_walk_role_gate_preregistered_v1"
EXPECTED_AS_OF = 5020
EXPECTED_DOMAIN = [3328, 5020]
EXPECTED_CANDIDATE_COUNT = 1106
EXPECTED_ROLE_RESCUE_COUNT = 235
EXPECTED_PARTITION_LABEL_COUNT = 83
EXPECTED_POSITIVE_COUNT = 6
EXPECTED_NEGATIVE_COUNT = 77
EXPECTED_WINDOW_COUNT = 391
TRAIN_END = 4524
HOLDOUT_START = 4529
# Canonical SHA-256 of the normalized one-based root prefix 1..5020 from the
# frozen XAUUSD L0 source.  It is intentionally registered in code rather
# than calculated from the file supplied at runtime; a tampered source must
# fail closed instead of becoming its own trust anchor.
ROOT_PREFIX_CANONICAL_SHA256 = "e1682ada4a9ec40e9fe8656b00625d3283211d2aaa280d572e9683f8226c810b"
# SHA-256 of the complete mechanical candidate payload in the authoritative
# frozen report.  The declared report hash, a runtime recomputation, and this
# registered digest must all agree for the production-sized input.
CANDIDATE_SUMMARY_SHA256 = "cb609b2913abe0d51c8804dd80906c2cf6c42dd796ac8166964cf7206c43425f"
# SHA-256 of the lexicographically ordered 1106 candidate IDs in the frozen
# report.  Candidate rows may be enriched, but the membership manifest is
# immutable and prevents silently replacing a member while retaining the
# overall count.
CANDIDATE_ID_MANIFEST_SHA256 = "3c5714517a57625a0adce6e263244de8cc7666ab08747847cc64980c3fd5840b"
# SHA-256 of the lexicographically ordered IDs which survive the audit-only
# role detector and of the independently labelled approved partition subset.
ROLE_RESCUE_ID_MANIFEST_SHA256 = "9a8efbe812b48c714dc5358b5ac535c4c0c98d4c841ff2a61f01487f5b45de2b"
APPROVED_PARTITION_ID_MANIFEST_SHA256 = "d86b0e04e0eea537e44206679d608bb84f2fbf3ec0e421f0432ec4230f2f302f"
# Filled after canonicalizing the exact window fields consumed by
# rebuild_role_gate_candidates.  This is independent of candidate_summary_hash
# because the frozen report stores guard/status on its window records.
WINDOW_MECHANICAL_MANIFEST_SHA256 = "4f52107e85c189f2c924948db5e290c6ed29c2f59c587cb0768c4d12f0542245"

DEFAULT_FROZEN_REPHASE = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_rephase_asof5020_20260831.json"
)
DEFAULT_MANUAL_GOLD = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_manual_gold_current_code_trace_asof5020_20260831.json"
)
DEFAULT_DISPUTE = ROOT / "rengong" / "xauusd_l0_three_walk_dispute_annotations_v2.json"
DEFAULT_CONFLICT = ROOT / "rengong" / "xauusd_l0_center_conflict_manual_review.json"
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_role_gate_asof5020_20260901.json"
)
DEFAULT_ROOT_L0 = Path(os.environ.get("MT5_FILES_DIR") or ROOT / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"

_ALLOWED_LEGACY_STRUCTURE_ISSUES = frozenset(
    {"center_dd_gg_overlap", "center_segment_count_gte_9"}
)


class RoleGateUnavailable(ValueError):
    """Raised by the CLI when the audit evidence cannot be trusted."""
_LABEL_KEYS = frozenset(
    {
        "manual_label",
        "manual_label_source",
        "manual_matches",
        "labels",
        "partition_truth",
        "dispute_block_a",
        "conflict_block_choice",
        "label",
        "decision",
    }
)

# This list is part of the diagnostic contract.  It contains only fixed
# predicates and at most one conjunction; there is no data-dependent
# threshold or OR branch hidden in the evaluator.
RULE_WHITELIST: tuple[dict[str, Any], ...] = (
    {
        "rule_id": "role_rescue_only",
        "description": "role detector rescues exactly one legacy structural block",
        "predicates": (
            {"field": "role_rescued", "operator": "eq", "value": True},
        ),
    },
    {
        "rule_id": "role_rescue_and_move",
        "description": "role rescue plus positive favorable-move delta",
        "predicates": (
            {"field": "role_rescued", "operator": "eq", "value": True},
            {"field": "favorable_move_delta_positive", "operator": "eq", "value": True},
        ),
    },
    {
        "rule_id": "role_rescue_and_endpoint",
        "description": "role rescue plus non-negative strict endpoint delta",
        "predicates": (
            {"field": "role_rescued", "operator": "eq", "value": True},
            {"field": "strict_endpoint_delta_nonnegative", "operator": "eq", "value": True},
        ),
    },
)


def _json_default(value: Any) -> Any:
    if isinstance(value, (set, frozenset, tuple)):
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


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def candidate_id_manifest(candidates: Sequence[Mapping[str, Any]] | Sequence[str]) -> dict[str, Any]:
    """Return the fixed-order candidate membership manifest."""
    ids = [
        str(row.get("candidate_id") or "") if isinstance(row, Mapping) else str(row or "")
        for row in candidates
    ]
    ordered = sorted(ids)
    return {
        "count": len(ordered),
        "ordered_candidate_ids": ordered,
        "sha256": _sha256_bytes(_canonical(ordered).encode("utf-8")),
    }


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _range(value: Any) -> list[int] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    start, end = _int_or_none(value[0]), _int_or_none(value[1])
    if start is None or end is None or end < start:
        return None
    return [start, end]


_WINDOW_MECHANICAL_FIELDS = (
    "window_id",
    "window_position",
    "window_range",
    "outer_ranges",
    "current_partition",
    "status",
    "unavailable_reason",
    "guard",
)


def frozen_window_mechanical_manifest(frozen_report: Mapping[str, Any]) -> dict[str, Any]:
    """Canonicalize the window facts consumed by the post-hoc rebuild.

    Candidate rows carry the candidate summary, but the rebuild also joins
    each candidate to its window's guard and status.  Keep those inputs in a
    separate registered manifest so changing a window protection/status cannot
    be hidden by re-signing a candidate row.
    """
    raw_windows = frozen_report.get("windows") if isinstance(frozen_report, Mapping) else None
    rows: list[dict[str, Any]] = []
    for raw in raw_windows or []:
        if not isinstance(raw, Mapping):
            rows.append({"invalid_window": True})
            continue
        outer_raw = raw.get("outer_ranges")
        outer = [_range(item) for item in outer_raw] if isinstance(outer_raw, list) else []
        row = {
            "window_id": str(raw.get("window_id") or ""),
            "window_position": _int_or_none(raw.get("window_position")),
            "window_range": _range(raw.get("window_range")),
            "outer_ranges": outer,
            "current_partition": _strip_labels(raw.get("current_partition")),
            "status": str(raw.get("status") or ""),
            "unavailable_reason": raw.get("unavailable_reason"),
            "guard": _strip_labels(raw.get("guard") or {}),
        }
        rows.append(row)
    rows.sort(
        key=lambda row: (
            row.get("window_position") is None,
            row.get("window_position") if row.get("window_position") is not None else 0,
            str(row.get("window_id") or ""),
        )
    )
    ordered_ids = [str(row.get("window_id") or "") for row in rows]
    return {
        "count": len(rows),
        "ordered_window_ids": ordered_ids,
        "fields": list(_WINDOW_MECHANICAL_FIELDS),
        "windows": rows,
        "sha256": _sha256_bytes(_canonical(rows).encode("utf-8")),
    }


def _candidate_ranges(candidate: Mapping[str, Any]) -> list[list[int]]:
    partition = candidate.get("candidate_partition")
    if not isinstance(partition, Mapping):
        return []
    raw = partition.get("ranges")
    if isinstance(raw, Mapping):
        result = []
        for key in ("left", "middle", "right"):
            bounds = _range(raw.get(key))
            if bounds is None:
                return []
            result.append(bounds)
        return result
    if isinstance(raw, list):
        result = [_range(item) for item in raw]
        return [item for item in result if item is not None] if len(result) == 3 else []
    return []


def _current_ranges(candidate: Mapping[str, Any]) -> list[list[int]]:
    current = candidate.get("current_partition")
    if not isinstance(current, Mapping):
        return []
    raw = current.get("ranges")
    if not isinstance(raw, list):
        return []
    result = [_range(item) for item in raw]
    return [item for item in result if item is not None] if len(result) == 3 else []


def _strip_labels(value: Any) -> Any:
    """Return a deep labels-free copy used before feature hashing."""
    if isinstance(value, Mapping):
        return {
            str(key): _strip_labels(item)
            for key, item in value.items()
            if str(key) not in _LABEL_KEYS
        }
    if isinstance(value, list):
        return [_strip_labels(item) for item in value]
    if isinstance(value, tuple):
        return [_strip_labels(item) for item in value]
    return value


def validate_frozen_inputs(
    frozen_report: Mapping[str, Any],
    *,
    expected_candidate_count: int = EXPECTED_CANDIDATE_COUNT,
    source_hash: str | None = None,
    source_path: Path | None = None,
) -> dict[str, Any]:
    """Validate the immutable report contract without running production."""
    reasons: list[str] = []
    checks: dict[str, bool] = {}
    candidates = frozen_report.get("candidates") if isinstance(frozen_report, Mapping) else None
    candidate_count = len(candidates) if isinstance(candidates, list) else 0
    checks["schema"] = bool(
        isinstance(frozen_report, Mapping)
        and frozen_report.get("schema_version") == "l0_three_walk_rephase_audit_v1"
    )
    if not checks["schema"]:
        reasons.append("frozen_schema_mismatch")
    checks["candidate_count"] = candidate_count == int(expected_candidate_count)
    if not checks["candidate_count"]:
        reasons.append("candidate_count_mismatch")
    declared_hash = frozen_report.get("candidate_summary_hash") if isinstance(frozen_report, Mapping) else None
    computed_hash = _rephase_candidate_summary_hash(candidates or [])
    production_sized = int(expected_candidate_count) == EXPECTED_CANDIDATE_COUNT
    checks["candidate_summary_hash_registered"] = (
        not production_sized or computed_hash == CANDIDATE_SUMMARY_SHA256
    )
    checks["candidate_summary_hash"] = (
        bool(declared_hash)
        and str(declared_hash) == computed_hash
        and checks["candidate_summary_hash_registered"]
    )
    if not checks["candidate_summary_hash"]:
        reasons.append("candidate_summary_hash_mismatch")
    if not checks["candidate_summary_hash_registered"]:
        reasons.append("candidate_summary_hash_not_registered")
    id_manifest = candidate_id_manifest(candidates or [])
    checks["candidate_ids_unique"] = len(id_manifest["ordered_candidate_ids"]) == len(set(id_manifest["ordered_candidate_ids"]))
    if not checks["candidate_ids_unique"]:
        reasons.append("candidate_id_duplicate")
    # Synthetic unit tests can request a non-real candidate count.  The
    # production-sized frozen report must match the registered membership
    # digest exactly.
    checks["candidate_id_manifest"] = (
        int(expected_candidate_count) != EXPECTED_CANDIDATE_COUNT
        or (
            id_manifest["count"] == EXPECTED_CANDIDATE_COUNT
            and id_manifest["sha256"] == CANDIDATE_ID_MANIFEST_SHA256
        )
    )
    if not checks["candidate_id_manifest"]:
        reasons.append("candidate_id_manifest_mismatch")
    window_manifest = frozen_window_mechanical_manifest(frozen_report)
    checks["window_mechanical_manifest"] = (
        not production_sized
        or (
            window_manifest["count"] == EXPECTED_WINDOW_COUNT
            and len(window_manifest["ordered_window_ids"])
            == len(set(window_manifest["ordered_window_ids"]))
            and window_manifest["sha256"] == WINDOW_MECHANICAL_MANIFEST_SHA256
        )
    )
    if not checks["window_mechanical_manifest"]:
        reasons.append("window_mechanical_manifest_mismatch")

    runner = frozen_report.get("runner") if isinstance(frozen_report, Mapping) else {}
    runner = runner if isinstance(runner, Mapping) else {}
    required_runner = {
        "mode": "force_full_recompute",
        "previous_state_used": False,
        "classified_input_row_count": EXPECTED_AS_OF,
        "as_of_root_idx": EXPECTED_AS_OF,
        "domain": EXPECTED_DOMAIN,
        "manual_loaded_after_production_call": True,
        "manual_json_passed_to_production": False,
    }
    for field, expected in required_runner.items():
        actual = runner.get(field)
        ok = actual == expected
        checks[f"runner_{field}"] = ok
        if not ok:
            reasons.append(f"runner_{field}_mismatch")

    declared_source_hash = (
        runner.get("source_sha256")
        or runner.get("input_sha256")
        or (runner.get("input_facts") or {}).get("sha256")
    )
    if source_hash is not None:
        # The frozen report predates an explicit source digest in its runner.
        # In that case the registered companion digest is the trust anchor;
        # a runtime-computed value is never accepted as its own registration.
        checks["source_hash"] = bool(source_hash) and (
            (bool(declared_source_hash) and str(declared_source_hash) == str(source_hash))
            or (not declared_source_hash and str(source_hash) == ROOT_PREFIX_CANONICAL_SHA256)
        )
        if not checks["source_hash"]:
            reasons.append("source_hash_mismatch")
    elif source_path is not None and source_path.exists() and declared_source_hash:
        actual_source_hash = _sha256_file(source_path)
        checks["source_hash"] = actual_source_hash == str(declared_source_hash)
        if not checks["source_hash"]:
            reasons.append("source_hash_mismatch")
    else:
        checks["source_hash"] = False
        # For a synthetic non-production fixture this is an informational
        # absence, not a reason to reject its local contract.  Real frozen
        # validation must be explicitly bound to the registered root prefix.
        if int(expected_candidate_count) == EXPECTED_CANDIDATE_COUNT:
            reasons.append("source_hash_not_checked")

    return {
        "valid": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
        "checks": checks,
        "candidate_count": int(candidate_count),
        "computed_candidate_summary_hash": computed_hash,
        "declared_candidate_summary_hash": declared_hash,
        "registered_candidate_summary_hash": CANDIDATE_SUMMARY_SHA256 if production_sized else None,
        "candidate_id_manifest": id_manifest,
        "window_mechanical_manifest": window_manifest,
        "registered_window_mechanical_manifest_sha256": (
            WINDOW_MECHANICAL_MANIFEST_SHA256 if production_sized else None
        ),
        "source_hash_checked": source_hash is not None or (source_path is not None and source_path.exists()),
    }


def _normalize_root_rows(rows: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    by_idx: dict[int, dict[str, Any]] = {}
    for position, raw in enumerate(rows, start=1):
        if not isinstance(raw, Mapping):
            continue
        idx = _int_or_none(raw.get("idx", raw.get("global_idx", position)))
        if idx is None:
            idx = position
        if idx in by_idx:
            raise ValueError(f"duplicate root segment index {idx}")
        row = dict(raw)
        row["idx"] = idx
        by_idx[idx] = row
    return by_idx


def canonical_root_prefix_digest(
    rows: Sequence[Mapping[str, Any]],
    *,
    as_of_root_idx: int = EXPECTED_AS_OF,
) -> str:
    """Digest the normalized root prefix without trusting runtime metadata.

    The digest is deliberately over the complete normalized rows, not only
    prices.  This makes an input prefix substitution or a price edit fail the
    audit before any candidate or label is evaluated.
    """
    by_idx = _normalize_root_rows(rows)
    prefix = [by_idx[idx] for idx in range(1, int(as_of_root_idx) + 1) if idx in by_idx]
    return _sha256_bytes(_canonical(prefix).encode("utf-8"))


def validate_root_prefix(
    rows: Sequence[Mapping[str, Any]] | None,
    *,
    as_of_root_idx: int = EXPECTED_AS_OF,
    expected_digest: str = ROOT_PREFIX_CANONICAL_SHA256,
) -> dict[str, Any]:
    """Validate the exact one-based, continuous source prefix used by audit."""
    reasons: list[str] = []
    checks: dict[str, bool] = {}
    by_idx: dict[int, dict[str, Any]] = {}
    try:
        by_idx = _normalize_root_rows(rows or [])
    except (TypeError, ValueError) as exc:
        reasons.append(f"root_normalization_error:{type(exc).__name__}")
    required = int(as_of_root_idx)
    checks["prefix_rows_present"] = all(idx in by_idx for idx in range(1, required + 1))
    if not checks["prefix_rows_present"]:
        reasons.append("root_prefix_missing_or_noncontinuous")
    checks["prefix_indices_unique"] = len(by_idx) == len(set(by_idx))
    if not checks["prefix_indices_unique"]:
        reasons.append("root_prefix_duplicate_indices")
    prefix = [by_idx[idx] for idx in range(1, required + 1) if idx in by_idx]
    digest = _sha256_bytes(_canonical(prefix).encode("utf-8")) if prefix else None
    checks["registered_canonical_digest"] = bool(digest) and digest == str(expected_digest)
    if not checks["registered_canonical_digest"]:
        reasons.append("root_prefix_canonical_digest_mismatch")
    return {
        "valid": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
        "checks": checks,
        "as_of_root_idx": required,
        "prefix_row_count": len(prefix),
        "canonical_sha256": digest,
        "registered_canonical_sha256": str(expected_digest),
    }


def validate_candidate_ranges(
    frozen_report: Mapping[str, Any],
    *,
    max_idx: int = EXPECTED_AS_OF,
) -> dict[str, Any]:
    """Fail closed on candidate IDs, ranges, gaps, overlaps, or tail leakage."""
    reasons: list[str] = []
    candidates = frozen_report.get("candidates") if isinstance(frozen_report, Mapping) else None
    if not isinstance(candidates, list):
        return {"valid": False, "reasons": ["candidate_list_missing"], "candidate_count": 0}
    ids: list[str] = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            reasons.append("candidate_not_object")
            continue
        candidate_id = str(candidate.get("candidate_id") or "")
        ids.append(candidate_id)
        window = _range(candidate.get("window_range"))
        current = _current_ranges(candidate)
        proposed = _candidate_ranges(candidate)
        outer_raw = candidate.get("outer_ranges")
        outer = [_range(value) for value in outer_raw] if isinstance(outer_raw, list) else []
        if window is None or len(current) != 3 or len(proposed) != 3 or len(outer) != 2 or any(value is None for value in outer):
            reasons.append(f"candidate_range_shape:{candidate_id or '<missing>'}")
            continue
        all_ranges = [window, *current, *proposed, *[value for value in outer if value is not None]]
        if any(start < 1 or end > int(max_idx) for start, end in all_ranges):
            reasons.append(f"candidate_range_out_of_prefix:{candidate_id or '<missing>'}")
        if any(left[1] + 1 != right[0] for left, right in zip(current, current[1:])):
            reasons.append(f"current_partition_not_adjacent:{candidate_id or '<missing>'}")
        if any(left[1] + 1 != right[0] for left, right in zip(proposed, proposed[1:])):
            reasons.append(f"candidate_partition_not_adjacent:{candidate_id or '<missing>'}")
        if current[0][0] != window[0] or current[-1][1] != window[1]:
            reasons.append(f"current_partition_window_mismatch:{candidate_id or '<missing>'}")
        if proposed[0][0] != window[0] or proposed[-1][1] != window[1]:
            reasons.append(f"candidate_partition_window_mismatch:{candidate_id or '<missing>'}")
        if any((end - start + 1) < 3 or (end - start + 1) % 2 == 0 for start, end in [*current, *proposed]):
            reasons.append(f"partition_length_not_odd_min:{candidate_id or '<missing>'}")
        if outer[0][1] + 1 != window[0] or window[1] + 1 != outer[1][0]:
            reasons.append(f"outer_guard_not_adjacent:{candidate_id or '<missing>'}")
    checks = {
        "candidate_ids_present": all(bool(value) for value in ids),
        "candidate_ids_unique": len(ids) == len(set(ids)),
        "ranges_within_prefix": not any("out_of_prefix" in reason for reason in reasons),
    }
    if not checks["candidate_ids_present"]:
        reasons.append("candidate_id_missing")
    if not checks["candidate_ids_unique"]:
        reasons.append("candidate_id_duplicate")
    return {
        "valid": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
        "candidate_count": len(candidates),
        "candidate_ids": ids,
        "checks": checks,
    }


def _block_ids(bounds: Sequence[int]) -> list[int]:
    return list(range(int(bounds[0]), int(bounds[1]) + 1))


def _legacy_block_evaluation(
    ids: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    """Re-run only legacy predicates for a candidate block, post-hoc."""
    if not ids or any(int(idx) not in segment_by_idx for idx in ids):
        return {"valid": False, "status": "unavailable", "reason": "source_rows_missing", "violations": []}
    try:
        from chan_recursive_engine.pipeline.l0_movement_classifier import (
            _legal_simple_walk_candidate,
            _walk_structure_violations,
        )

        candidate = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            list(ids),
            segment_by_idx,
            0,
            len(ids),
        )
        if candidate is None:
            return {"valid": False, "status": "legal_reject", "reason": "legacy_legal_reject", "violations": []}
        candidate["unit_type"] = "walk"
        violations = [str(value) for value in _walk_structure_violations(ids, segment_by_idx)]
    except (ImportError, KeyError, TypeError, ValueError, IndexError) as exc:
        return {
            "valid": False,
            "status": "unavailable",
            "reason": f"legacy_evaluation_error:{type(exc).__name__}",
            "violations": [],
        }
    return {
        "valid": not violations,
        "status": "pass" if not violations else "structure_reject",
        "reason": None if not violations else "legacy_structure_reject",
        "violations": list(dict.fromkeys(violations)),
    }


def _mapped_role_centers(
    role_facts: Mapping[str, Any],
    start_idx: int,
) -> list[dict[str, Any]]:
    centers: list[dict[str, Any]] = []
    for center in role_facts.get("centers") or []:
        member_offsets = [int(v) for v in center.get("member_relative_offsets") or []]
        if not member_offsets:
            continue
        centers.append(
            {
                "segment_indices": [int(start_idx) + offset for offset in member_offsets],
                "connector_segment_indices": [],
                "leave_segment_indices": [],
                "zd": center.get("zd"),
                "zg": center.get("zg"),
            }
        )
    return centers


def _role_block_facts(
    bounds: Sequence[int],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    ids = _block_ids(bounds)
    try:
        from chan_recursive_engine.pipeline.l0_movement_classifier import (
            _detect_complete_walk_internal_centers,
            _walk_structure_violations,
        )

        rows = [segment_by_idx[idx] for idx in ids if idx in segment_by_idx]
        role_facts = _detect_complete_walk_internal_centers(rows)
        mapped = _mapped_role_centers(role_facts, int(bounds[0])) if role_facts.get("valid") else []
        rescued_structure_violations = (
            [str(value) for value in _walk_structure_violations(ids, segment_by_idx, source_centers=mapped)]
            if mapped
            else []
        )
    except (ImportError, KeyError, TypeError, ValueError, IndexError) as exc:
        role_facts = {"valid": False, "reason": f"role_detector_error:{type(exc).__name__}", "centers": []}
        rescued_structure_violations = []
    return {
        "range": list(bounds),
        "segment_count": len(ids),
        "role_detector_valid": bool(role_facts.get("valid")),
        "role_detector_reason": role_facts.get("reason"),
        "relative_roles": [dict(row) for row in role_facts.get("segment_roles") or []],
        "centers": [dict(row) for row in role_facts.get("centers") or []],
        "connector_relative_offsets": list(role_facts.get("connector_relative_offsets") or []),
        "leave_relative_offsets": list(role_facts.get("leave_relative_offsets") or []),
        "terminal_leave_relative_offsets": list(role_facts.get("terminal_leave_relative_offsets") or []),
        "rescued_structure_violations": rescued_structure_violations,
    }


def _role_rescue_for_candidate(
    candidate: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ranges = _candidate_ranges(candidate)
    if len(ranges) != 3:
        return (
            {
                "eligible": False,
                "rescued_block": None,
                "reason": "candidate_partition_missing_three_ranges",
                "legacy_violation": None,
            },
            [],
        )
    legacy_blocks = [_legacy_block_evaluation(_block_ids(bounds), segment_by_idx) for bounds in ranges]
    role_blocks = [_role_block_facts(bounds, segment_by_idx) for bounds in ranges]
    rescue_indices = [
        position
        for position, (legacy, role) in enumerate(zip(legacy_blocks, role_blocks))
        if legacy.get("violations")
        and set(legacy.get("violations") or []).issubset(_ALLOWED_LEGACY_STRUCTURE_ISSUES)
        and role.get("role_detector_valid")
        and not role.get("rescued_structure_violations")
    ]
    others_legacy_valid = all(
        legacy.get("valid")
        for position, legacy in enumerate(legacy_blocks)
        if position not in rescue_indices
    )
    eligible = len(rescue_indices) == 1 and others_legacy_valid
    rescued = rescue_indices[0] if eligible else None
    reason = "exactly_one_allowed_legacy_block_rescued" if eligible else "not_exactly_one_rescuable_block"
    return (
        {
            "eligible": bool(eligible),
            "rescued_block": None if rescued is None else ("left", "middle", "right")[rescued],
            "rescued_block_position": rescued,
            "reason": reason,
            "legacy_violation": None if rescued is None else list(legacy_blocks[rescued].get("violations") or []),
            "legacy_block_statuses": [dict(item) for item in legacy_blocks],
        },
        role_blocks,
    )


def _production_block_snapshot(
    bounds: Sequence[int],
    *,
    domain_indices: Sequence[int] | None,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    source_centers: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Re-run the old analyzer's production pure predicates for one block."""
    try:
        from chan_recursive_engine.pipeline.formal_walk_confirmation import (
            assess_formal_walk_confirmation,
        )
        from chan_recursive_engine.pipeline.l0_movement_classifier import (
            _candidate_favorable_move,
            _legal_simple_walk_candidate,
            _walk_structure_violations,
        )

        ids = _block_ids(bounds)
        source = [int(value) for value in (domain_indices or ids)]
        start_offset = source.index(int(ids[0])) if int(ids[0]) in source else -1
        block = None
        if start_offset >= 0:
            block = _legal_simple_walk_candidate(
                {"center_id": -1, "parent_trend_id": -1},
                source,
                segment_by_idx,
                start_offset,
                len(ids),
            )
        base: dict[str, Any] = {
            "range": list(bounds),
            "segment_indices": list(ids),
            "segment_count": len(ids),
            "legal": block is not None,
            "legal_status": "pass" if block is not None else "reject",
            "structure_status": "unavailable",
            "formal_confirmation_status": "unavailable",
            "direction": None,
            "movement": None,
            "strict_endpoint_extreme_score": None,
            "pivot_window_count": None,
            "reasons": [],
        }
        if block is None:
            base["reasons"].append("production_legal_candidate_rejected")
            return base
        normalized = dict(block)
        normalized["unit_type"] = "walk"
        violations = [
            str(value)
            for value in _walk_structure_violations(
                ids,
                segment_by_idx,
                source_centers=list(source_centers),
            )
        ]
        base["structure_status"] = "pass" if not violations else "reject"
        base["structure_violations"] = list(dict.fromkeys(violations))
        base["direction"] = str(normalized.get("direction") or "").lower() or None
        base["strict_endpoint_extreme_score"] = int(
            normalized.get("strict_endpoint_extreme_score") or 0
        )
        base["pivot_window_count"] = int(normalized.get("pivot_window_count") or 0)
        try:
            confirmation = dict(
                assess_formal_walk_confirmation(
                    normalized,
                    [segment_by_idx[idx] for idx in ids],
                )
            )
            base["formal_confirmation"] = confirmation
            base["formal_confirmation_status"] = (
                "pass" if bool(confirmation.get("confirmed")) else "reject"
            )
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            base["reasons"].append(f"confirmation_error:{type(exc).__name__}")
        try:
            move = float(_candidate_favorable_move(normalized, segment_by_idx))
            base["movement"] = move if math.isfinite(move) else None
        except (KeyError, TypeError, ValueError, IndexError):
            base["reasons"].append("favorable_move_unavailable")
        if violations:
            base["reasons"].append("production_structure_rejected")
        if base["formal_confirmation_status"] != "pass":
            base["reasons"].append("formal_confirmation_rejected")
        if base["direction"] not in {"up", "down"}:
            base["reasons"].append("direction_unavailable")
        return base
    except (ImportError, KeyError, TypeError, ValueError, IndexError) as exc:
        return {
            "range": list(bounds),
            "segment_indices": _block_ids(bounds),
            "segment_count": int(bounds[1] - bounds[0] + 1),
            "legal": False,
            "legal_status": "unavailable",
            "structure_status": "unavailable",
            "formal_confirmation_status": "unavailable",
            "direction": None,
            "movement": None,
            "strict_endpoint_extreme_score": None,
            "pivot_window_count": None,
            "reasons": [f"production_evaluation_error:{type(exc).__name__}"],
        }


def _recompute_candidate_gates(
    candidate: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    role_rescue: Mapping[str, Any],
    role_blocks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Recompute every post-hoc gate used by the role-rescue contract."""
    ranges = _candidate_ranges(candidate)
    current_ranges = _current_ranges(candidate)
    outer_ranges = candidate.get("outer_ranges")
    outer = [_range(value) for value in outer_ranges] if isinstance(outer_ranges, list) else []
    window = _range(candidate.get("window_range"))
    if len(ranges) != 3 or len(current_ranges) != 3 or len(outer) != 2 or any(value is None for value in outer) or window is None:
        return {
            "status": "unavailable",
            "reason": "candidate_gate_ranges_unavailable",
            "candidate_blocks": [],
            "current_blocks": [],
            "outer_blocks": [],
        }
    window_ids = _block_ids(window)
    target_position = _int_or_none(role_rescue.get("rescued_block_position"))
    candidate_blocks: list[dict[str, Any]] = []
    for position, bounds in enumerate(ranges):
        centers = ()
        if target_position is not None and position == target_position and position < len(role_blocks):
            centers = _mapped_role_centers(role_blocks[position], int(bounds[0]))
        candidate_blocks.append(
            _production_block_snapshot(
                bounds,
                domain_indices=window_ids,
                segment_by_idx=segment_by_idx,
                source_centers=centers,
            )
        )
    current_blocks = [
        _production_block_snapshot(
            bounds,
            domain_indices=_block_ids(bounds),
            segment_by_idx=segment_by_idx,
        )
        for bounds in current_ranges
    ]
    outer_blocks = [
        _production_block_snapshot(
            bounds,
            domain_indices=_block_ids(bounds),
            segment_by_idx=segment_by_idx,
        )
        for bounds in outer
        if bounds is not None
    ]
    all_directions = [str(item.get("direction") or "") for item in [*outer_blocks[:1], *candidate_blocks, *outer_blocks[1:]]]
    direction_available = len(all_directions) == 5 and all(value in {"up", "down"} for value in all_directions)
    try:
        from scripts.audit.analyze_l0_three_walk_rephase import _alternates

        direction_status = "pass" if direction_available and _alternates(all_directions) else (
            "reject" if direction_available else "unavailable"
        )
    except ImportError:
        direction_status = "unavailable"

    def _numeric(blocks: Sequence[Mapping[str, Any]], field: str) -> list[int | float] | None:
        values = [block.get(field) for block in blocks]
        return values if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values) else None

    old_moves = _numeric(current_blocks, "movement")
    new_moves = _numeric(candidate_blocks, "movement")
    old_endpoint = _numeric(current_blocks, "strict_endpoint_extreme_score")
    new_endpoint = _numeric(candidate_blocks, "strict_endpoint_extreme_score")
    old_pivot = _numeric(current_blocks, "pivot_window_count")
    new_pivot = _numeric(candidate_blocks, "pivot_window_count")
    movement_status = "pass" if old_moves is not None and new_moves is not None else "unavailable"
    endpoint_status = "pass" if old_endpoint is not None and new_endpoint is not None else "unavailable"
    pivot_status = "pass" if old_pivot is not None and new_pivot is not None else "unavailable"
    structure_status = "pass" if all(
        block.get("legal") and block.get("structure_status") == "pass" for block in candidate_blocks
    ) else "reject"
    confirmation_status = "pass" if all(
        block.get("formal_confirmation_status") == "pass" for block in candidate_blocks
    ) else "reject"
    outer_status = "pass" if len(outer_blocks) == 2 and all(
        block.get("formal_confirmation_status") == "pass" for block in outer_blocks
    ) else "unavailable"
    window_guard = candidate.get("window_guard") if isinstance(candidate.get("window_guard"), Mapping) else {}
    window_status = str(candidate.get("window_status") or "")
    guard_status = "pass" if window_status == "available" and not window_guard.get("reason") else "unavailable"
    gate_status = {
        "window_guard": guard_status,
        "candidate_legal": "pass" if all(block.get("legal") for block in candidate_blocks) else "reject",
        "candidate_structure": structure_status,
        "formal_confirmation": confirmation_status,
        "outer_confirmation": outer_status,
        "direction_alternation": direction_status,
        "movement": movement_status,
        "endpoint": endpoint_status,
        "pivot": pivot_status,
    }
    all_required = all(value == "pass" for value in gate_status.values())
    return {
        "status": "pass" if all_required else "unavailable" if any(value == "unavailable" for value in gate_status.values()) else "reject",
        "reason": None if all_required else "production_gate_not_passed",
        "gate_statuses": gate_status,
        "candidate_blocks": candidate_blocks,
        "current_blocks": current_blocks,
        "outer_blocks": outer_blocks,
        "directions": all_directions,
        "metrics": {
            "favorable_move_old": old_moves,
            "favorable_move_new": new_moves,
            "favorable_move_delta": None if old_moves is None or new_moves is None else float(sum(new_moves) - sum(old_moves)),
            "strict_endpoint_extreme_score_total_old": None if old_endpoint is None else int(sum(old_endpoint)),
            "strict_endpoint_extreme_score_total": None if new_endpoint is None else int(sum(new_endpoint)),
            "strict_endpoint_extreme_score_delta": None if old_endpoint is None or new_endpoint is None else int(sum(new_endpoint) - sum(old_endpoint)),
            "pivot_window_count_total_old": None if old_pivot is None else int(sum(old_pivot)),
            "pivot_window_count_total": None if new_pivot is None else int(sum(new_pivot)),
            "pivot_window_count_delta": None if old_pivot is None or new_pivot is None else int(sum(new_pivot) - sum(old_pivot)),
        },
    }


def _safe_number(value: Any, *, integer: bool = False) -> int | float | None:
    if isinstance(value, bool):
        return int(value) if integer else float(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if integer else number


def chronology_split(
    observation_range: Sequence[int] | None,
    *,
    feature_available_at: int | None = None,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
) -> str:
    bounds = _range(observation_range)
    if bounds is None:
        return "unassigned"
    available = _int_or_none(feature_available_at)
    if available is None:
        available = bounds[1]
    if bounds[1] <= int(train_end) and available <= int(train_end):
        return "train"
    if bounds[0] >= int(holdout_start):
        return "holdout"
    return "embargo"


def _window_class(candidate: Mapping[str, Any]) -> str:
    ranges = _candidate_ranges(candidate)
    total = sum((bounds[1] - bounds[0] + 1) for bounds in ranges)
    if total <= 9:
        return "small"
    if total <= 15:
        return "medium"
    return "large"


def _boundary_edit_signature(candidate: Mapping[str, Any]) -> str:
    payload = {
        "current": _current_ranges(candidate),
        "candidate": _candidate_ranges(candidate),
        "move": candidate.get("boundary_move_vector"),
    }
    return _sha256_bytes(_canonical(payload).encode("utf-8"))[:24]


def _feature_dict(candidate: Mapping[str, Any]) -> dict[str, Any]:
    raw_features = candidate.get("features") if isinstance(candidate.get("features"), Mapping) else {}
    recomputed = candidate.get("recomputed_gates") if isinstance(candidate.get("recomputed_gates"), Mapping) else {}
    recomputed_metrics = recomputed.get("metrics") if isinstance(recomputed.get("metrics"), Mapping) else {}
    current_ranges = _current_ranges(candidate)
    candidate_ranges = _candidate_ranges(candidate)
    current_lengths = [b - a + 1 for a, b in current_ranges]
    candidate_lengths = [b - a + 1 for a, b in candidate_ranges]
    outer_ranges = candidate.get("outer_ranges")
    outer_ranges = [list(item) for item in outer_ranges] if isinstance(outer_ranges, list) else []
    observation = None
    feature_available_at = None
    if len(outer_ranges) == 2 and all(_range(item) is not None for item in outer_ranges):
        observation = [int(outer_ranges[0][0]), int(outer_ranges[1][1])]
        feature_available_at = int(outer_ranges[1][1])
    role_rescue = candidate.get("role_rescue") if isinstance(candidate.get("role_rescue"), Mapping) else {}
    role_blocks = candidate.get("role_blocks") if isinstance(candidate.get("role_blocks"), list) else []
    role_centers = [
        int(len(block.get("centers") or []))
        for block in role_blocks
        if isinstance(block, Mapping)
    ]
    role_member_counts = [
        [int(center.get("member_count") or len(center.get("member_relative_offsets") or [])) for center in block.get("centers") or []]
        for block in role_blocks
        if isinstance(block, Mapping)
    ]
    old_favorable_delta = _safe_number(
        recomputed_metrics.get("favorable_move_delta", raw_features.get("favorable_move_delta"))
    )
    old_endpoint_delta = _safe_number(
        recomputed_metrics.get(
            "strict_endpoint_extreme_score_delta",
            raw_features.get("strict_endpoint_extreme_score_delta"),
        ),
        integer=True,
    )
    old_pivot_delta = _safe_number(
        recomputed_metrics.get("pivot_window_count_delta", raw_features.get("pivot_window_count_delta")),
        integer=True,
    )
    move = candidate.get("boundary_move_vector")
    move_vector = [int(v) for v in move] if isinstance(move, (list, tuple)) and len(move) == 2 else []
    split = chronology_split(observation, feature_available_at=feature_available_at)
    window_class = _window_class(candidate)
    signature = _boundary_edit_signature(candidate)
    # The fields below intentionally carry signs/counts, not raw price levels.
    # Absolute DD/GG and move amounts remain in price_report only.
    return {
        "identity": {
            "candidate_id": str(candidate.get("candidate_id") or ""),
            "window_id": str(candidate.get("window_id") or ""),
            "window_position": _int_or_none(candidate.get("window_position")),
            "window_range": _range(candidate.get("window_range")),
            "observation_range": observation,
            "feature_available_at": feature_available_at,
            "chronology_split": split,
        },
        "legacy": {
            "accepted": bool(candidate.get("accepted")),
            "first_rejection_gate": candidate.get("first_rejection_gate"),
            "structure_issue_count": sum(
                len(candidate.get(f"{name}_structure_violations") or [])
                for name in ("left", "middle", "right")
                if isinstance(candidate.get(f"{name}_structure_violations"), list)
            ),
        },
        "role_facts": {
            "role_rescued": bool(role_rescue.get("eligible")),
            "rescued_block": role_rescue.get("rescued_block"),
            "center_counts": role_centers,
            "member_counts": role_member_counts,
            "connector_counts": [
                len(block.get("connector_relative_offsets") or [])
                for block in role_blocks
                if isinstance(block, Mapping)
            ],
            "leave_counts": [
                len(block.get("leave_relative_offsets") or [])
                for block in role_blocks
                if isinstance(block, Mapping)
            ],
        },
        "partition": {
            "current_lengths": current_lengths,
            "candidate_lengths": candidate_lengths,
            "boundary_move_vector": move_vector,
            "boundary_move_max": int(max((abs(v) for v in move_vector), default=0)),
        },
        "endpoint_extreme": {
            "strict_endpoint_delta": old_endpoint_delta,
            "strict_endpoint_delta_nonnegative": old_endpoint_delta is not None and old_endpoint_delta >= 0,
            "pivot_delta": old_pivot_delta,
            "pivot_delta_nonnegative": old_pivot_delta is not None and old_pivot_delta >= 0,
        },
        "movement": {
            "favorable_move_delta_sign": (
                "positive" if old_favorable_delta is not None and old_favorable_delta > 1e-10
                else "nonpositive" if old_favorable_delta is not None
                else "unavailable"
            ),
            "favorable_move_delta_positive": old_favorable_delta is not None and old_favorable_delta > 1e-10,
        },
        "neighbor_guard": {
            "outer_guard_count": len(outer_ranges),
            "outer_ranges_strict": len(outer_ranges) == 2,
            "directions": list(candidate.get("directions") or []),
            "guard_unavailable_reason": candidate.get("unavailable_reason"),
        },
        "production_gates": {
            "status": recomputed.get("status"),
            "gate_statuses": dict(recomputed.get("gate_statuses") or {}),
            "all_required_gates_pass": recomputed.get("status") == "pass",
        },
        "window_class": window_class,
        "boundary_edit_signature": signature,
        # Flat aliases make the frozen rule manifest auditable without making
        # the evaluator depend on nested object layout.
        "role_rescued": bool(role_rescue.get("eligible")),
        "favorable_move_delta_positive": old_favorable_delta is not None and old_favorable_delta > 1e-10,
        "strict_endpoint_delta_nonnegative": old_endpoint_delta is not None and old_endpoint_delta >= 0,
        "pivot_delta_nonnegative": old_pivot_delta is not None and old_pivot_delta >= 0,
    }


def build_candidate_features(
    candidates: Sequence[Mapping[str, Any]],
    *,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
) -> list[dict[str, Any]]:
    """Build only labels-free feature rows in deterministic candidate order."""
    result: list[dict[str, Any]] = []
    for raw in candidates:
        candidate = _strip_labels(raw)
        features = _feature_dict(candidate)
        identity = features.get("identity") if isinstance(features.get("identity"), Mapping) else {}
        observation = identity.get("observation_range")
        available = identity.get("feature_available_at")
        features["identity"]["chronology_split"] = chronology_split(
            observation,
            feature_available_at=available,
            train_end=train_end,
            holdout_start=holdout_start,
        )
        result.append({"candidate_id": str(candidate.get("candidate_id") or ""), "features": features})
    return result


def feature_manifest_hash(features: Sequence[Mapping[str, Any]] | Mapping[str, Any]) -> str:
    if isinstance(features, Mapping):
        rows = [features]
    else:
        rows = list(features)
    canonical_rows = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        candidate_id = str(row.get("candidate_id") or "")
        feature_payload = row.get("features") if isinstance(row.get("features"), Mapping) else row
        canonical_rows.append(
            {"candidate_id": candidate_id, "features": _strip_labels(feature_payload)}
        )
    canonical_rows.sort(key=lambda item: item["candidate_id"])
    return _sha256_bytes(_canonical(canonical_rows).encode("utf-8"))


def rebuild_role_gate_candidates(
    frozen_report: Mapping[str, Any],
    root_rows: Sequence[Mapping[str, Any]] | None = None,
    *,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
    strict_source: bool = False,
) -> list[dict[str, Any]]:
    """Rebuild all frozen candidates and add audit-only role rescue facts."""
    raw_candidates = frozen_report.get("candidates") if isinstance(frozen_report, Mapping) else None
    if not isinstance(raw_candidates, list):
        raise ValueError("frozen report has no candidates list")
    segment_by_idx = _normalize_root_rows(root_rows or [])
    if strict_source:
        root_check = validate_root_prefix(root_rows)
        if not root_check["valid"]:
            raise RoleGateUnavailable("root source unavailable: " + ",".join(root_check["reasons"]))
        frozen_check = validate_frozen_inputs(
            frozen_report,
            expected_candidate_count=len(raw_candidates),
            source_hash=(ROOT_PREFIX_CANONICAL_SHA256 if len(raw_candidates) == EXPECTED_CANDIDATE_COUNT else None),
        )
        if not frozen_check["valid"]:
            raise RoleGateUnavailable("frozen input unavailable: " + ",".join(frozen_check["reasons"]))
        range_check = validate_candidate_ranges(frozen_report)
        if not range_check["valid"]:
            raise RoleGateUnavailable("candidate ranges unavailable: " + ",".join(range_check["reasons"]))
    windows = frozen_report.get("windows") if isinstance(frozen_report, Mapping) else None
    window_by_id = {
        str(row.get("window_id")): row
        for row in windows or []
        if isinstance(row, Mapping) and row.get("window_id") is not None
    }
    result: list[dict[str, Any]] = []
    for raw in raw_candidates:
        if not isinstance(raw, Mapping):
            continue
        candidate = _strip_labels(raw)
        role_rescue, role_blocks = _role_rescue_for_candidate(candidate, segment_by_idx)
        candidate["window_guard"] = copy.deepcopy(window_by_id.get(str(candidate.get("window_id") or "")).get("guard") or {}) if isinstance(window_by_id.get(str(candidate.get("window_id") or "")), Mapping) else {}
        candidate["window_status"] = window_by_id.get(str(candidate.get("window_id") or ""), {}).get("status") if isinstance(window_by_id.get(str(candidate.get("window_id") or "")), Mapping) else None
        candidate["role_rescue"] = role_rescue
        candidate["role_blocks"] = role_blocks
        outer_ranges = candidate.get("outer_ranges")
        if isinstance(outer_ranges, list) and len(outer_ranges) == 2:
            normalized_outer = [_range(item) for item in outer_ranges]
        else:
            normalized_outer = []
        if len(normalized_outer) == 2 and all(item is not None for item in normalized_outer):
            observation = [normalized_outer[0][0], normalized_outer[1][1]]
            available = normalized_outer[1][1]
        else:
            observation, available = None, None
        candidate["observation_range"] = observation
        candidate["feature_available_at"] = available
        candidate["chronology_split"] = chronology_split(
            observation,
            feature_available_at=available,
            train_end=train_end,
            holdout_start=holdout_start,
        )
        candidate["boundary_edit_signature"] = _boundary_edit_signature(candidate)
        candidate["recomputed_gates"] = _recompute_candidate_gates(
            candidate,
            segment_by_idx,
            role_rescue,
            role_blocks,
        )
        if role_rescue.get("eligible") and candidate["recomputed_gates"].get("status") != "pass":
            role_rescue = dict(role_rescue)
            role_rescue["eligible"] = False
            role_rescue["reason"] = "production_gate_not_passed"
            role_rescue["production_gate_status"] = candidate["recomputed_gates"].get("status")
            candidate["role_rescue"] = role_rescue
        result.append(candidate)
    features = build_candidate_features(result, train_end=train_end, holdout_start=holdout_start)
    by_id = {row["candidate_id"]: row["features"] for row in features}
    for candidate in result:
        candidate["features"] = by_id.get(str(candidate.get("candidate_id") or ""), {})
    return result


def _manual_range(row: Mapping[str, Any]) -> list[int] | None:
    for key in ("range", "bounds", "segment_range"):
        bounds = _range(row.get(key))
        if bounds is not None:
            return bounds
    start = _int_or_none(row.get("start", row.get("start_seg_idx")))
    end = _int_or_none(row.get("end", row.get("end_seg_idx")))
    if start is None or end is None or end < start:
        return None
    return [start, end]


def _manual_entries(payload: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(payload, Mapping):
        return []
    raw = payload.get("manual_ranges")
    if not isinstance(raw, list):
        raw = payload.get("segments")
    if not isinstance(raw, list):
        raw = payload.get("windows")
    return [dict(row) for row in raw if isinstance(row, Mapping)]


def _manual_partitions(payload: Mapping[str, Any] | None) -> dict[tuple[int, int], list[list[int]]]:
    entries = _manual_entries(payload)
    explicit: dict[tuple[int, int], list[list[int]]] = {}
    individual: list[tuple[list[int], dict[str, Any]]] = []
    for row in entries:
        raw_ranges = row.get("ranges") or row.get("partition_ranges") or row.get("manual_ranges")
        if isinstance(raw_ranges, list) and len(raw_ranges) == 3:
            ranges = [_range(item) for item in raw_ranges]
            if all(item is not None for item in ranges) and all(
                ranges[i][1] + 1 == ranges[i + 1][0] for i in range(2)
            ):
                explicit[(ranges[0][0], ranges[-1][1])] = [list(item) for item in ranges]
                continue
        bounds = _manual_range(row)
        if bounds is not None:
            individual.append((bounds, row))
    individual.sort(key=lambda item: (item[0][0], item[0][1]))
    for pos in range(len(individual) - 2):
        ranges = [individual[pos + offset][0] for offset in range(3)]
        if all(ranges[i][1] + 1 == ranges[i + 1][0] for i in range(2)):
            explicit.setdefault((ranges[0][0], ranges[-1][1]), [list(item) for item in ranges])
    return explicit


def _case_range(case: Mapping[str, Any], *keys: str) -> list[int] | None:
    for key in keys:
        value = _range(case.get(key))
        if value is not None:
            return value
    return None


def attach_labels(
    candidates: Sequence[Mapping[str, Any]],
    *,
    manual_gold: Mapping[str, Any] | None = None,
    dispute_annotations: Mapping[str, Any] | None = None,
    conflict_review: Mapping[str, Any] | None = None,
    strict_dispute: bool = True,
) -> list[dict[str, Any]]:
    """Attach independent manual sources after the feature manifest exists."""
    partitions = _manual_partitions(manual_gold)
    disputes = (
        [dict(row) for row in dispute_annotations.get("cases") or [] if isinstance(row, Mapping)]
        if isinstance(dispute_annotations, Mapping)
        else []
    )
    conflicts = (
        [dict(row) for row in conflict_review.get("cases") or [] if isinstance(row, Mapping)]
        if isinstance(conflict_review, Mapping)
        else []
    )
    dispute_by_id: dict[str, dict[str, Any]] = {}
    dispute_errors: list[str] = []
    for case in disputes:
        case_id = str(case.get("case_id") or "")
        if not case_id:
            dispute_errors.append("dispute_case_id_missing")
            continue
        if case_id in dispute_by_id:
            dispute_errors.append(f"dispute_case_id_duplicate:{case_id}")
            continue
        dispute_by_id[case_id] = case
    candidate_ids = {
        str(row.get("candidate_id") or "")
        for row in candidates
        if isinstance(row, Mapping)
    }
    for case_id in dispute_by_id:
        if case_id not in candidate_ids:
            dispute_errors.append(f"dispute_candidate_id_not_found:{case_id}")
    labelled: list[dict[str, Any]] = []
    for raw in candidates:
        candidate = copy.deepcopy(dict(raw))
        ranges = _candidate_ranges(candidate)
        window = _range(candidate.get("window_range"))
        partition = partitions.get(tuple(window)) if window is not None else None
        candidate["labels"] = {
            "partition_truth": {
                "available": partition is not None,
                "value": bool(partition is not None and ranges == partition),
                "source": "manual_gold_current_code" if partition is not None else None,
                "partition_ranges": partition,
            },
            "dispute_block_a": {"available": False, "value": None, "cases": []},
            "conflict_block_choice": {"available": False, "value": None, "choices": [], "cases": []},
        }
        dispute_matches = []
        exact_case = dispute_by_id.get(str(candidate.get("candidate_id") or ""))
        if exact_case is not None:
            target = _case_range(exact_case, "disputed_red_range", "disputed_range", "range")
            rescued_position = _int_or_none(
                (candidate.get("role_rescue") or {}).get("rescued_block_position")
                if isinstance(candidate.get("role_rescue"), Mapping)
                else None
            )
            rescued_range = ranges[rescued_position] if rescued_position is not None and rescued_position < len(ranges) else None
            rescued_eligible = bool(
                isinstance(candidate.get("role_rescue"), Mapping)
                and candidate.get("role_rescue", {}).get("eligible")
            )
            if not rescued_eligible:
                dispute_errors.append(f"dispute_candidate_not_rescued:{candidate.get('candidate_id')}")
            elif target is None or rescued_range is None or target != rescued_range:
                dispute_errors.append(f"dispute_range_not_exact_rescued_block:{candidate.get('candidate_id')}")
            else:
                dispute_matches.append(
                    {
                        "case_id": exact_case.get("case_id"),
                        "decision": exact_case.get("decision"),
                        "range": target,
                    }
                )
        if dispute_matches:
            candidate["labels"]["dispute_block_a"] = {
                "available": True,
                "value": any(str(row.get("decision") or "").upper() == "A" for row in dispute_matches),
                "cases": dispute_matches,
            }
        conflict_matches = []
        for case in conflicts:
            target = _case_range(case, "range", "disputed_range")
            if target is not None and target in ranges:
                conflict_matches.append(
                    {
                        "case_id": case.get("case_id"),
                        "choice": case.get("choice"),
                        "range": target,
                    }
                )
        if conflict_matches:
            choices = [str(row.get("choice")) for row in conflict_matches if row.get("choice") not in (None, "")]
            candidate["labels"]["conflict_block_choice"] = {
                "available": True,
                "value": choices[0] if choices else None,
                "choices": choices,
                "cases": conflict_matches,
            }
        labelled.append(candidate)
    if dispute_errors and strict_dispute:
        raise RoleGateUnavailable("dispute binding unavailable: " + ",".join(dict.fromkeys(dispute_errors)))
    return labelled


def _feature_value(candidate: Mapping[str, Any], field: str) -> Any:
    features = candidate.get("features") if isinstance(candidate.get("features"), Mapping) else {}
    if field in features:
        return features[field]
    for section in features.values():
        if isinstance(section, Mapping) and field in section:
            return section[field]
    return None


def _truth_for_candidate(candidate: Mapping[str, Any], labels: Mapping[str, Any] | None) -> bool | None:
    candidate_id = str(candidate.get("candidate_id") or "")
    if isinstance(labels, Mapping) and candidate_id in labels:
        value = labels[candidate_id]
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in {0, 1}:
            return bool(value)
    nested = candidate.get("labels") if isinstance(candidate.get("labels"), Mapping) else {}
    partition = nested.get("partition_truth") if isinstance(nested, Mapping) else None
    if isinstance(partition, Mapping) and partition.get("available"):
        value = partition.get("value")
        return bool(value) if isinstance(value, (bool, int, float)) else None
    return None


def _predicate_matches(candidate: Mapping[str, Any], predicate: Mapping[str, Any]) -> bool:
    value = _feature_value(candidate, str(predicate.get("field") or ""))
    operator = str(predicate.get("operator") or "")
    expected = predicate.get("value")
    if operator == "eq":
        return value == expected
    return False


def _rule_matches(candidate: Mapping[str, Any], rule: Mapping[str, Any]) -> bool:
    predicates = rule.get("predicates")
    return bool(isinstance(predicates, (list, tuple)) and predicates and all(_predicate_matches(candidate, item) for item in predicates))


def _metric(rows: Sequence[tuple[bool, bool]]) -> dict[str, Any]:
    tp = sum(bool(pred and truth) for pred, truth in rows)
    fp = sum(bool(pred and not truth) for pred, truth in rows)
    fn = sum(bool((not pred) and truth) for pred, truth in rows)
    tn = sum(bool((not pred) and (not truth)) for pred, truth in rows)
    total = len(rows)
    return {
        "sample_count": total,
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "true_negative": tn,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "accuracy": None if not total else (tp + tn) / total,
        "zero_error": bool(total == 0 or (fp == 0 and fn == 0)),
    }


def _rule_feature_signature(candidate: Mapping[str, Any]) -> str:
    features = candidate.get("features") if isinstance(candidate.get("features"), Mapping) else {}
    identity = features.get("identity") if isinstance(features.get("identity"), Mapping) else {}
    payload = _strip_labels({key: value for key, value in features.items() if key != "identity"})
    # Candidate identity is not a market feature; excluding it is what makes
    # indistinguishable-label conflicts observable.
    return _sha256_bytes(_canonical(payload).encode("utf-8"))


def _pareto_front(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    scored = []
    for row in rows:
        candidate = row.get("candidate") if isinstance(row.get("candidate"), Mapping) else row
        features = candidate.get("features") if isinstance(candidate, Mapping) else {}
        values = (
            _safe_number(_feature_value(candidate, "strict_endpoint_delta"), integer=True) or 0,
            _safe_number(_feature_value(candidate, "pivot_delta"), integer=True) or 0,
            int(bool(_feature_value(candidate, "role_rescued"))),
        )
        scored.append((str(candidate.get("candidate_id") or ""), values))
    front: list[str] = []
    for candidate_id, values in scored:
        dominated = False
        for other_id, other in scored:
            if other_id == candidate_id:
                continue
            if all(a >= b for a, b in zip(other, values)) and any(a > b for a, b in zip(other, values)):
                dominated = True
                break
        if not dominated:
            front.append(candidate_id)
    return sorted(front)


def evaluate_rule_whitelist(
    candidates: Sequence[Mapping[str, Any]],
    *,
    labels: Mapping[str, Any] | None = None,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
) -> dict[str, Any]:
    """Select a fixed rule using train only, then freeze before holdout."""
    rows: list[dict[str, Any]] = []
    for raw in candidates:
        candidate = dict(raw)
        truth = _truth_for_candidate(candidate, labels)
        identity = _feature_value(candidate, "identity")
        if isinstance(identity, Mapping):
            observation = identity.get("observation_range")
            available = identity.get("feature_available_at")
        else:
            observation = candidate.get("observation_range")
            available = candidate.get("feature_available_at")
        split = chronology_split(observation, feature_available_at=available, train_end=train_end, holdout_start=holdout_start)
        rows.append({"candidate": candidate, "truth": truth, "split": split})

    split_rows = {
        split: [row for row in rows if row["split"] == split and row["truth"] is not None]
        for split in ("train", "holdout", "embargo", "unassigned")
    }
    train_metrics: dict[str, dict[str, Any]] = {}
    for rule in RULE_WHITELIST:
        train_metrics[str(rule["rule_id"])] = _metric(
            [(_rule_matches(row["candidate"], rule), bool(row["truth"])) for row in split_rows["train"]]
        )
    selected_rule_id = None
    if any(metric["sample_count"] for metric in train_metrics.values()):
        selected_rule_id = max(
            (str(rule["rule_id"]) for rule in RULE_WHITELIST),
            key=lambda rule_id: (
                float(train_metrics[rule_id]["accuracy"] if train_metrics[rule_id]["accuracy"] is not None else -1),
                -int(train_metrics[rule_id]["false_positive"]),
                -int(train_metrics[rule_id]["false_negative"]),
                rule_id,
            ),
        )
    selected_rule = next((rule for rule in RULE_WHITELIST if rule["rule_id"] == selected_rule_id), None)
    if selected_rule is None:
        selected_rule = {"rule_id": None, "predicates": ()}
    split_metrics: dict[str, dict[str, Any]] = {}
    for split, split_candidates in split_rows.items():
        split_metrics[split] = _metric(
            [(_rule_matches(row["candidate"], selected_rule), bool(row["truth"])) for row in split_candidates]
        )
    all_labeled = [row for row in rows if row["truth"] is not None]
    overall = _metric(
        [(_rule_matches(row["candidate"], selected_rule), bool(row["truth"])) for row in all_labeled]
    )
    missing_positive_candidate_ids = [
        str(row["candidate"].get("candidate_id") or "")
        for row in all_labeled
        if bool(row["truth"]) and not _rule_matches(row["candidate"], selected_rule)
    ]
    rule_hash_payload = {
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "rule_whitelist": RULE_WHITELIST,
        "selected_rule_id": selected_rule_id,
        "train_end": int(train_end),
        "holdout_start": int(holdout_start),
    }
    rule_hash = _sha256_bytes(_canonical(rule_hash_payload).encode("utf-8"))
    split_zero_error = all(split_metrics[name]["zero_error"] for name in ("train", "holdout", "embargo", "unassigned"))
    eligibility = {
        "required_true_positive": EXPECTED_POSITIVE_COUNT,
        "required_false_positive": 0,
        "required_false_negative": 0,
        "overall_zero_error": overall["false_positive"] == 0 and overall["false_negative"] == 0,
        "split_zero_error": split_zero_error,
        "overall_true_positive_exact": overall["true_positive"] == EXPECTED_POSITIVE_COUNT,
    }
    production_eligible = bool(
        selected_rule_id is not None
        and eligibility["overall_true_positive_exact"]
        and eligibility["overall_zero_error"]
        and eligibility["split_zero_error"]
    )

    queue: list[dict[str, Any]] = []
    if not production_eligible:
        seen_signatures: set[str] = set()
        for row in split_rows["train"]:
            candidate = row["candidate"]
            signature = str(
                candidate.get("boundary_edit_signature")
                or _feature_value(candidate, "boundary_edit_signature")
                or _boundary_edit_signature(candidate)
            )
            if signature in seen_signatures:
                continue
            seen_signatures.add(signature)
            queue.append(
                {
                    "candidate_id": candidate.get("candidate_id"),
                    "split": "train",
                    "boundary_edit_signature": signature,
                    "reason": "no_production_eligible_frozen_gate",
                }
            )

    by_signature: dict[str, list[bool]] = defaultdict(list)
    for row in all_labeled:
        by_signature[_rule_feature_signature(row["candidate"])].append(bool(row["truth"]))
    conflicts = [
        {"feature_signature": signature, "labels": sorted(set(values))}
        for signature, values in by_signature.items()
        if len(set(values)) > 1
    ]

    pareto: dict[str, Any] = {
        "window_classes": ["small", "medium", "large"],
        "selection_split": "train_only",
        "label_free": True,
        "classes": {},
    }
    for window_class in ("small", "medium", "large"):
        class_rows = [
            row
            # Pareto membership is a feature-manifest diagnostic.  It must
            # not disappear when a manual label is absent or later flipped.
            for row in rows
            if row["split"] == "train"
            if _feature_value(row["candidate"], "window_class") == window_class
        ]
        pareto["classes"][window_class] = {
            "candidate_ids": _pareto_front(class_rows),
            "sample_count": len(class_rows),
            "feature_row_count": len(class_rows),
        }

    return {
        "status": "scaffold",
        "rule_families": [
            {"rule_id": rule["rule_id"], "predicates": [dict(item) for item in rule["predicates"]], "frozen": True}
            for rule in RULE_WHITELIST
        ],
        "train": {"end": int(train_end), "metrics": train_metrics},
        "holdout": {"start": int(holdout_start), "metrics": {"selected_rule": split_metrics["holdout"]}},
        "split_metrics": split_metrics,
        "overall": overall,
        "best_gate_metrics": {
            "rule_id": selected_rule_id,
            "true_positive": overall["true_positive"],
            "false_positive": overall["false_positive"],
            "false_negative": overall["false_negative"],
            "missing_positive_candidate_ids": missing_positive_candidate_ids,
        },
        "selection": {
            "selected_rule": selected_rule_id,
            "selection_split": "train_only",
            "holdout_used_for_selection": False,
            "rule_frozen_before_holdout": True,
            "rule_hash": rule_hash,
        },
        "rule_hash": rule_hash,
        "pareto": pareto,
        "production_eligible": production_eligible,
        "eligibility": eligibility,
        "review_queue": queue,
        "indistinguishable_label_conflicts": conflicts,
    }


def _unavailable_role_gate_report(
    reasons: Sequence[str],
    *,
    frozen_check: Mapping[str, Any] | None = None,
    root_check: Mapping[str, Any] | None = None,
    range_check: Mapping[str, Any] | None = None,
    feature_manifest: str | None = None,
    observed: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return diagnostics without presenting an incomplete report as truth."""
    expected = {
        "candidate_count": EXPECTED_CANDIDATE_COUNT,
        "role_rescue_count": EXPECTED_ROLE_RESCUE_COUNT,
        "partition_labelled_count": EXPECTED_PARTITION_LABEL_COUNT,
        "positive_count": EXPECTED_POSITIVE_COUNT,
        "negative_count": EXPECTED_NEGATIVE_COUNT,
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "unavailable",
        "production_eligible": False,
        "unavailable_reasons": list(dict.fromkeys(str(reason) for reason in reasons if str(reason))),
        "input_freeze": dict(frozen_check or {"valid": False}),
        "root_prefix_freeze": dict(root_check or {"valid": False}),
        "candidate_range_validation": dict(range_check or {"valid": False}),
        "candidate_summary_hash": None,
        "feature_manifest_hash": feature_manifest,
        "counts": {
            "observed": dict(observed or {}),
            "expected": expected,
            "validation": {
                key: (observed or {}).get(key) == value
                for key, value in expected.items()
            },
            "overall_candidate_count_exact": (observed or {}).get("candidate_count") == EXPECTED_CANDIDATE_COUNT,
        },
        "gate_truth": {
            "status": "unavailable",
            "truth_source": "partition_truth_only",
            "dispute_labels_not_used_as_partition_denominator": True,
        },
        "chronology": {
            "train_end": TRAIN_END,
            "holdout_start": HOLDOUT_START,
            "embargo_rule": "observation_range overlaps the boundary or is unavailable",
            "feature_available_at_rule": "following outer guard end",
        },
        "candidates": [],
        "train_holdout_evaluation": None,
        "labels": {
            "attached_after_feature_generation": False,
            "sources_are_non_overwriting": True,
        },
        "temporal_safety": {
            "future_data_used_for_candidate_generation": "not_verified",
            "raw_feature_rows_bounded_to_observation": True,
            "manual_labels_attached_after_feature_generation": True,
            "production_partition_modified": False,
            "repainting": "not_verified",
            "incremental_state_reused": "not_verified",
            "incremental_full_recompute_parity": "not_verified",
            "features_use_following_outer_as_availability_guard_only": True,
        },
    }


def build_role_gate_report(
    frozen_report: Mapping[str, Any],
    root_rows: Sequence[Mapping[str, Any]] | None = None,
    *,
    manual_gold: Mapping[str, Any] | None = None,
    dispute_annotations: Mapping[str, Any] | None = None,
    conflict_review: Mapping[str, Any] | None = None,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
    source_hash: str | None = None,
) -> dict[str, Any]:
    if int(train_end) != TRAIN_END or int(holdout_start) != HOLDOUT_START:
        return _unavailable_role_gate_report(
            ["noncanonical_chronology_boundaries_rejected"],
            observed={"candidate_count": 0},
        )
    range_check = validate_candidate_ranges(frozen_report)
    root_check = validate_root_prefix(root_rows)
    frozen_source_hash = source_hash or root_check.get("canonical_sha256")
    frozen_check = validate_frozen_inputs(frozen_report, source_hash=frozen_source_hash)
    if not frozen_check["valid"] or not range_check["valid"] or not root_check["valid"]:
        reasons = [
            *frozen_check.get("reasons", []),
            *range_check.get("reasons", []),
            *root_check.get("reasons", []),
        ]
        return _unavailable_role_gate_report(
            reasons,
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            observed={"candidate_count": range_check.get("candidate_count", 0)},
        )
    # Candidate rebuilding and feature hashing happen before any manual
    # payload is read by the labeling stage.
    try:
        candidates = rebuild_role_gate_candidates(
            frozen_report,
            root_rows,
            train_end=train_end,
            holdout_start=holdout_start,
            strict_source=True,
        )
    except RoleGateUnavailable as exc:
        return _unavailable_role_gate_report(
            [str(exc)],
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            observed={"candidate_count": len(frozen_report.get("candidates") or [])},
        )
    observed_base = {
        "candidate_count": len(candidates),
        "role_rescue_count": sum(bool(row.get("role_rescue", {}).get("eligible")) for row in candidates),
    }
    if observed_base["candidate_count"] != EXPECTED_CANDIDATE_COUNT:
        return _unavailable_role_gate_report(
            ["candidate_count_mismatch_after_rebuild"],
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            observed=observed_base,
        )
    rescued = [row for row in candidates if row.get("role_rescue", {}).get("eligible")]
    rescue_manifest = candidate_id_manifest(rescued)
    if len(candidates) == EXPECTED_CANDIDATE_COUNT and (
        rescue_manifest["count"] != EXPECTED_ROLE_RESCUE_COUNT
        or rescue_manifest["sha256"] != ROLE_RESCUE_ID_MANIFEST_SHA256
    ):
        return _unavailable_role_gate_report(
            ["role_rescue_id_manifest_mismatch"],
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            observed={
                **observed_base,
                "role_rescue_id_manifest": rescue_manifest,
            },
        )
    unavailable_gate_ids = [
        str(row.get("candidate_id") or "")
        for row in rescued
        if row.get("recomputed_gates", {}).get("status") != "pass"
        or any(
            value != "pass"
            for value in (row.get("recomputed_gates", {}).get("gate_statuses") or {}).values()
        )
    ]
    if unavailable_gate_ids:
        return _unavailable_role_gate_report(
            ["role_rescue_gate_fields_unavailable_or_not_passed"],
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            observed={**observed_base, "gate_unavailable_candidate_ids": unavailable_gate_ids},
        )
    feature_rows = build_candidate_features(candidates, train_end=train_end, holdout_start=holdout_start)
    manifest_hash = feature_manifest_hash(feature_rows)
    try:
        labelled = attach_labels(
            candidates,
            manual_gold=manual_gold,
            dispute_annotations=dispute_annotations,
            conflict_review=conflict_review,
        )
    except RoleGateUnavailable as exc:
        return _unavailable_role_gate_report(
            [str(exc)],
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            feature_manifest=manifest_hash,
            observed=observed_base,
        )
    partition_labels = [
        row["labels"]["partition_truth"]
        for row in labelled
        if isinstance(row.get("labels"), Mapping)
        and isinstance(row["labels"].get("partition_truth"), Mapping)
        and row["labels"]["partition_truth"].get("available")
    ]
    partition_positive = sum(bool(row.get("value")) for row in partition_labels)
    partition_negative = len(partition_labels) - partition_positive
    approved_partition = [
        row
        for row in labelled
        if bool(row.get("role_rescue", {}).get("eligible"))
        and isinstance(row.get("labels"), Mapping)
        and isinstance(row["labels"].get("partition_truth"), Mapping)
        and row["labels"]["partition_truth"].get("available")
    ]
    gate_positive = sum(bool(row["labels"]["partition_truth"].get("value")) for row in approved_partition)
    gate_negative = len(approved_partition) - gate_positive
    approved_manifest = candidate_id_manifest(approved_partition)
    evaluator = evaluate_rule_whitelist(approved_partition, train_end=train_end, holdout_start=holdout_start)
    observed_counts = {
        "candidate_count": len(labelled),
        "role_rescue_count": sum(bool(row.get("role_rescue", {}).get("eligible")) for row in labelled),
        "partition_labelled_count": len(approved_partition),
        "partition_source_label_count": len(partition_labels),
        "positive_count": int(gate_positive),
        "negative_count": int(gate_negative),
        "partition_truth_positive_count": int(partition_positive),
        "partition_truth_negative_count": int(partition_negative),
        "dispute_block_a_count": sum(
            bool(row.get("labels", {}).get("dispute_block_a", {}).get("available"))
            for row in labelled
            if isinstance(row.get("labels"), Mapping)
        ),
        "conflict_block_choice_count": sum(
            bool(row.get("labels", {}).get("conflict_block_choice", {}).get("available"))
            for row in labelled
        if isinstance(row.get("labels"), Mapping)
        ),
    }
    if len(labelled) == EXPECTED_CANDIDATE_COUNT and (
        approved_manifest["count"] != EXPECTED_PARTITION_LABEL_COUNT
        or approved_manifest["sha256"] != APPROVED_PARTITION_ID_MANIFEST_SHA256
    ):
        return _unavailable_role_gate_report(
            ["approved_partition_id_manifest_mismatch"],
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            feature_manifest=manifest_hash,
            observed={
                **observed_counts,
                "role_rescue_id_manifest": rescue_manifest,
                "approved_partition_id_manifest": approved_manifest,
            },
        )
    expected_counts = {
        "candidate_count": EXPECTED_CANDIDATE_COUNT,
        "role_rescue_count": EXPECTED_ROLE_RESCUE_COUNT,
        "partition_labelled_count": EXPECTED_PARTITION_LABEL_COUNT,
        "positive_count": EXPECTED_POSITIVE_COUNT,
        "negative_count": EXPECTED_NEGATIVE_COUNT,
    }
    count_validation = {
        key: observed_counts.get(key) == expected
        for key, expected in expected_counts.items()
    }
    if not all(count_validation.values()):
        return _unavailable_role_gate_report(
            ["frozen_real_count_contract_mismatch"],
            frozen_check=frozen_check,
            root_check=root_check,
            range_check=range_check,
            feature_manifest=manifest_hash,
            observed=observed_counts,
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "available",
        "production_eligible": bool(evaluator.get("production_eligible")),
        "input_freeze": frozen_check,
        "root_prefix_freeze": root_check,
        "candidate_range_validation": range_check,
        "candidate_summary_hash": frozen_report.get("candidate_summary_hash"),
        "registered_candidate_summary_hash": CANDIDATE_SUMMARY_SHA256,
        "window_mechanical_manifest": frozen_check.get("window_mechanical_manifest"),
        "candidate_id_manifest": candidate_id_manifest(labelled),
        "role_rescue_id_manifest": rescue_manifest,
        "approved_partition_id_manifest": approved_manifest,
        "feature_manifest_hash": manifest_hash,
        "counts": {
            "observed": observed_counts,
            "expected": expected_counts,
            "validation": count_validation,
            "overall_candidate_count_exact": observed_counts["candidate_count"] == EXPECTED_CANDIDATE_COUNT,
        },
        "gate_truth": {
            "status": "available",
            "truth_source": "partition_truth_only",
            "candidate_ids": approved_manifest["ordered_candidate_ids"],
            "candidate_id_manifest": approved_manifest,
            "sample_count": approved_manifest["count"],
            "positive_count": int(gate_positive),
            "negative_count": int(gate_negative),
            "dispute_labels_not_used_as_partition_denominator": True,
        },
        "best_gate_metrics": dict(evaluator.get("best_gate_metrics") or {}),
        "chronology": {
            "train_end": int(train_end),
            "holdout_start": int(holdout_start),
            "embargo_rule": "observation_range overlaps the boundary or is unavailable",
            "feature_available_at_rule": "following outer guard end",
        },
        "candidates": labelled,
        "train_holdout_evaluation": evaluator,
        "labels": {
            "attached_after_feature_generation": True,
            "partition_truth_source": "manual_gold_current_code",
            "dispute_block_a_source": "three_walk_dispute_annotations_v2",
            "conflict_block_choice_source": "center_conflict_manual_review",
            "sources_are_non_overwriting": True,
        },
        "temporal_safety": {
            "future_data_used_for_candidate_generation": "not_verified",
            "raw_feature_rows_bounded_to_observation": True,
            "manual_labels_attached_after_feature_generation": True,
            "production_partition_modified": False,
            "repainting": "not_verified",
            "incremental_state_reused": "not_verified",
            "incremental_full_recompute_parity": "not_verified",
            "features_use_following_outer_as_availability_guard_only": True,
        },
    }


def _load_optional(path: Path | None) -> Mapping[str, Any] | None:
    if path is None or not path.exists():
        return None
    payload = _read_json(path)
    return payload if isinstance(payload, Mapping) else None


def run(
    *,
    frozen_path: Path = DEFAULT_FROZEN_REPHASE,
    input_path: Path | None = None,
    manual_path: Path | None = DEFAULT_MANUAL_GOLD,
    dispute_path: Path | None = DEFAULT_DISPUTE,
    conflict_path: Path | None = DEFAULT_CONFLICT,
    train_end: int = TRAIN_END,
    holdout_start: int = HOLDOUT_START,
) -> dict[str, Any]:
    if int(train_end) != TRAIN_END or int(holdout_start) != HOLDOUT_START:
        raise RoleGateUnavailable("noncanonical chronology boundaries rejected")
    frozen = _read_json(frozen_path)
    if not isinstance(frozen, Mapping):
        raise ValueError("frozen rephase report is not an object")
    resolved_input = input_path
    if resolved_input is None:
        runner = frozen.get("runner") if isinstance(frozen.get("runner"), Mapping) else {}
        resolved_input = Path(str(runner.get("input_path") or DEFAULT_ROOT_L0))
    root_rows, input_facts = _load_root_l0(resolved_input)
    root_by_idx = _normalize_root_rows(root_rows)
    root_prefix = [root_by_idx[idx] for idx in range(1, EXPECTED_AS_OF + 1) if idx in root_by_idx]
    root_check = validate_root_prefix(root_prefix)
    if not root_check["valid"]:
        raise RoleGateUnavailable("root source unavailable: " + ",".join(root_check["reasons"]))
    frozen_check = validate_frozen_inputs(frozen, source_hash=root_check["canonical_sha256"])
    range_check = validate_candidate_ranges(frozen)
    if not frozen_check["valid"] or not range_check["valid"]:
        raise RoleGateUnavailable(
            "frozen input unavailable: "
            + ",".join([*frozen_check.get("reasons", []), *range_check.get("reasons", [])])
        )
    # Build the labels-free candidate/feature manifest first.  The three
    # review JSONs are intentionally not opened until this phase completes.
    try:
        mechanical_candidates = rebuild_role_gate_candidates(
            frozen,
            root_prefix,
            train_end=train_end,
            holdout_start=holdout_start,
            strict_source=True,
        )
        feature_manifest_hash(build_candidate_features(mechanical_candidates, train_end=train_end, holdout_start=holdout_start))
    except RoleGateUnavailable:
        raise
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise RoleGateUnavailable(f"mechanical rebuild unavailable: {type(exc).__name__}") from exc
    # Only now read the three independent manual sources.
    manual = _load_optional(manual_path)
    dispute = _load_optional(dispute_path)
    conflict = _load_optional(conflict_path)
    result = build_role_gate_report(
        frozen,
        root_prefix,
        manual_gold=manual,
        dispute_annotations=dispute,
        conflict_review=conflict,
        train_end=train_end,
        holdout_start=holdout_start,
    )
    result["runner"] = {
        "entry_point": "frozen_three_walk_rephase_report",
        "mode": "frozen_posthoc_rebuild",
        "previous_state_used": False,
        "classified_input_row_count": EXPECTED_AS_OF,
        "as_of_root_idx": EXPECTED_AS_OF,
        "domain": EXPECTED_DOMAIN,
        "frozen_report_path": str(frozen_path),
        "input_path": str(resolved_input),
        "input_facts": input_facts,
        "root_prefix_canonical_sha256": root_check["canonical_sha256"],
        "manual_loaded_after_feature_generation": True,
        "manual_json_passed_to_production": False,
    }
    if result.get("status") != "available":
        raise RoleGateUnavailable(",".join(result.get("unavailable_reasons") or ["role gate report unavailable"]))
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen-report", type=Path, default=DEFAULT_FROZEN_REPHASE)
    parser.add_argument("--input-json", type=Path, default=None)
    parser.add_argument("--manual", type=Path, default=DEFAULT_MANUAL_GOLD)
    parser.add_argument("--dispute", type=Path, default=DEFAULT_DISPUTE)
    parser.add_argument("--conflict", type=Path, default=DEFAULT_CONFLICT)
    parser.add_argument("--train-end", type=int, default=TRAIN_END)
    parser.add_argument("--holdout-start", type=int, default=HOLDOUT_START)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        report = run(
            frozen_path=args.frozen_report,
            input_path=args.input_json,
            manual_path=args.manual,
            dispute_path=args.dispute,
            conflict_path=args.conflict,
            train_end=args.train_end,
            holdout_start=args.holdout_start,
        )
    except RoleGateUnavailable as exc:
        print(f"role-gate diagnostic unavailable: {exc}", file=sys.stderr)
        return 2
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "schema_version": report["schema_version"],
                "candidate_count": report["counts"]["observed"]["candidate_count"],
                "role_rescue_count": report["counts"]["observed"]["role_rescue_count"],
                "feature_manifest_hash": report["feature_manifest_hash"],
            },
            ensure_ascii=False,
        )
    )
    return 0


__all__ = [
    "RoleGateUnavailable",
    "RULE_WHITELIST",
    "attach_labels",
    "build_candidate_features",
    "build_role_gate_report",
    "canonical_root_prefix_digest",
    "chronology_split",
    "candidate_id_manifest",
    "evaluate_rule_whitelist",
    "feature_manifest_hash",
    "frozen_window_mechanical_manifest",
    "rebuild_role_gate_candidates",
    "run",
    "validate_candidate_ranges",
    "validate_frozen_inputs",
    "validate_root_prefix",
]


if __name__ == "__main__":
    raise SystemExit(main())
