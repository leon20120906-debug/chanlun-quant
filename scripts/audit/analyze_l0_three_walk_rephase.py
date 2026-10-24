"""Audit three-walk L0 rephasing alternatives without changing production.

The diagnostic looks at one fixed window of three consecutive confirmed final
L0 walks at a time.  It enumerates every three-block odd-length composition of
that window, evaluates the production legality/structure/confirmation
predicates, and only then attaches optional manual labels.  It is deliberately
post-hoc: no candidate is fed back to the classifier or projector.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit.analyze_l0_manual_gold_current_code import (  # noqa: E402
    _analysis_payload_from_authoritative,
    _load_root_l0,
)
from scripts.audit.analyze_l0_manual_gold_partition import (  # noqa: E402
    DEFAULT_DOMAIN,
    DEFAULT_HOLDOUT_START,
    DEFAULT_MANUAL,
    DEFAULT_TRAIN_END,
)


SCHEMA_VERSION = "l0_three_walk_rephase_audit_v1"
DIAGNOSTIC_RULE_VERSION = "three_walk_rephase_posthoc_v1"
EPSILON = 1e-10
RULE_FAMILY_SPECS = {
    "A": "hard-valid three-block rephase",
    "B": "hard-valid plus positive favorable-move delta",
    "C": "hard-valid plus positive delta and endpoint/pivot evidence",
}


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "none", "no"}
    return bool(value)


def _unit_range(unit: Mapping[str, Any]) -> list[int] | None:
    try:
        start = int(unit.get("start_seg_idx", unit.get("global_start")))
        end = int(unit.get("end_seg_idx", unit.get("global_end")))
    except (TypeError, ValueError):
        return None
    return None if end < start else [start, end]


def _unit_indices(unit: Mapping[str, Any]) -> list[int] | None:
    raw = unit.get("segment_indices", unit.get("global_indices"))
    if isinstance(raw, (list, tuple)):
        try:
            values = [int(value) for value in raw]
        except (TypeError, ValueError):
            return None
    else:
        bounds = _unit_range(unit)
        if bounds is None:
            return None
        values = list(range(int(bounds[0]), int(bounds[1]) + 1))
    if not values or values != list(range(values[0], values[-1] + 1)):
        return None
    return values


def _direction(unit: Mapping[str, Any]) -> str:
    return str(unit.get("direction", unit.get("dir", "")) or "").strip().lower()


def _normalize_segments(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    ordered: list[dict[str, Any]] = []
    by_idx: dict[int, dict[str, Any]] = {}
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        value = raw.get("idx", raw.get("global_idx", raw.get("local_idx")))
        try:
            idx = int(value)
        except (TypeError, ValueError):
            continue
        if idx in by_idx:
            raise ValueError(f"duplicate L0 segment index {idx}")
        row = dict(raw)
        row["idx"] = idx
        direction = str(row.get("dir", row.get("direction", "")) or "").strip().lower()
        if direction in {"up", "down"}:
            row["dir"] = direction
        else:
            try:
                row["dir"] = "up" if float(row["p2"]) >= float(row["p1"]) else "down"
            except (KeyError, TypeError, ValueError):
                row["dir"] = ""
        by_idx[idx] = row
        ordered.append(row)
    ordered.sort(key=lambda row: int(row["idx"]))
    if not ordered:
        raise ValueError("L0 source segments are empty or have no indices")
    return ordered, by_idx


def _protection_reasons(unit: Mapping[str, Any]) -> list[str]:
    """Return lifecycle/projection protections that make rephasing unsafe."""
    reasons: list[str] = []
    unit_type = str(unit.get("unit_type") or "").strip().lower()
    if unit_type != "walk":
        reasons.append(f"unit_type:{unit_type or 'missing'}")
    for field in (
        "recursive_projection_blocked",
        "blocked",
        "structure_blocked",
        "walk_structure_blocked",
        "pending",
        "is_pending",
        "boundary_pending",
        "frozen",
        "is_frozen",
        "boundary_frozen",
        "endpoint_frozen",
        "repair_frozen",
        "connector_protected",
        "center_connector_protected",
        "leave_protected",
        "protected",
        "refinement_protected",
        "single_segment_turn",
        "ggdd_single_segment_turn",
        "endpoint_single_segment_turn",
    ):
        if _truthy(unit.get(field)):
            reasons.append(f"explicit:{field}")
    for field in (
        "connector_count",
        "leave_count",
        "connector_segment_indices",
        "connector_global_indices",
        "connector_range",
        "leave_segment_indices",
        "leave_global_indices",
        "leave_range",
        "leave_seg_idx",
    ):
        if _truthy(unit.get(field)):
            reasons.append(f"explicit:{field}")
    layer = str(unit.get("source_layer") or "").strip().lower()
    if any(token in layer for token in ("pending", "connector", "leave", "blocked")):
        reasons.append(f"source_layer:{layer}")
    return list(dict.fromkeys(reasons))


def _family_key(unit: Mapping[str, Any]) -> tuple[Any, ...]:
    try:
        from chan_recursive_engine.pipeline.final_walk_repair import _structural_family_key

        value = _structural_family_key(unit)
        if value:
            return tuple(value)
    except (ImportError, KeyError, TypeError, ValueError, IndexError):
        pass
    raw_ids = unit.get("fallback_structural_family_ids")
    if isinstance(raw_ids, (list, tuple)) and raw_ids:
        return tuple(raw_ids)
    if raw_ids not in (None, "", [], (), {}):
        return (raw_ids,)
    return ()


def _confirmed(
    unit: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    assessor: Callable[..., Mapping[str, Any]],
) -> dict[str, Any]:
    reasons = _protection_reasons(unit)
    if reasons:
        return {"status": "unavailable", "reason": "protected", "protection_reasons": reasons}
    if _direction(unit) not in {"up", "down"}:
        return {"status": "unavailable", "reason": "direction_missing"}
    indices = _unit_indices(unit)
    if indices is None:
        return {"status": "unavailable", "reason": "unit_indices_not_contiguous"}
    missing = [idx for idx in indices if idx not in segment_by_idx]
    if missing:
        return {"status": "unavailable", "reason": "source_rows_missing", "missing_indices": missing}
    normalized = dict(unit)
    normalized["unit_type"] = "walk"
    normalized["segment_indices"] = list(indices)
    try:
        result = dict(assessor(normalized, [segment_by_idx[idx] for idx in indices]))
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        return {"status": "unavailable", "reason": f"confirmation_error:{type(exc).__name__}"}
    result["status"] = "pass" if bool(result.get("confirmed")) else "reject"
    if result["status"] != "pass":
        result.setdefault("reason", "formal_confirmation_failed")
    return result


def _candidate(
    domain_indices: Sequence[int],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    start_offset: int,
    length: int,
) -> dict[str, Any] | None:
    from chan_recursive_engine.pipeline.l0_movement_classifier import _legal_simple_walk_candidate

    try:
        raw = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain_indices,
            segment_by_idx,
            int(start_offset),
            int(length),
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if raw is None:
        return None
    result = dict(raw)
    result["unit_type"] = "walk"
    result["segment_count"] = int(length)
    return result


def _structure_violations(
    candidate: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[str] | None:
    from chan_recursive_engine.pipeline.l0_movement_classifier import _walk_structure_violations

    try:
        return [
            str(value)
            for value in _walk_structure_violations(
                candidate.get("segment_indices") or [],
                segment_by_idx,
            )
        ]
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def _candidate_confirmation(
    candidate: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    assessor: Callable[..., Mapping[str, Any]],
) -> dict[str, Any]:
    indices = _unit_indices(candidate)
    if indices is None:
        return {"status": "unavailable", "reason": "candidate_indices_not_contiguous"}
    if any(idx not in segment_by_idx for idx in indices):
        return {"status": "unavailable", "reason": "source_rows_missing"}
    try:
        result = dict(assessor(dict(candidate), [segment_by_idx[idx] for idx in indices]))
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        return {"status": "unavailable", "reason": f"confirmation_error:{type(exc).__name__}"}
    result["status"] = "pass" if bool(result.get("confirmed")) else "reject"
    if result["status"] != "pass":
        result.setdefault("reason", "formal_confirmation_failed")
    return result


def _move(candidate: Mapping[str, Any], segment_by_idx: Mapping[int, Mapping[str, Any]]) -> float | None:
    from chan_recursive_engine.pipeline.l0_movement_classifier import _candidate_favorable_move

    try:
        value = float(_candidate_favorable_move(candidate, segment_by_idx))
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    return value if math.isfinite(value) else None


def _center_facts(
    candidate: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    from chan_recursive_engine.pipeline.l0_movement_classifier import _detect_fixed_overlap_centers_in_rows

    indices = _unit_indices(candidate) or []
    rows = [segment_by_idx[idx] for idx in indices if idx in segment_by_idx]
    try:
        centers = _detect_fixed_overlap_centers_in_rows(rows, honor_connectors=True)
    except (KeyError, TypeError, ValueError, IndexError):
        return []
    facts: list[dict[str, Any]] = []
    for center in centers:
        member_indices = [int(value) for value in center.get("segment_indices") or []]
        member_rows = [segment_by_idx[idx] for idx in member_indices if idx in segment_by_idx]
        if not member_rows:
            continue
        facts.append(
            {
                "role": "internal_center_member",
                "member_segment_indices": member_indices,
                "member_count": int(len(member_indices)),
                "zd": center.get("zd"),
                "zg": center.get("zg"),
                "dd": float(min(float(row.get("low", row.get("l", row.get("p1", 0.0)))) for row in member_rows)),
                "gg": float(max(float(row.get("high", row.get("h", row.get("p2", 0.0)))) for row in member_rows)),
            }
        )
    return facts


def _odd_compositions(total: int) -> list[tuple[int, int, int]]:
    result: list[tuple[int, int, int]] = []
    for first in range(3, int(total) + 1, 2):
        for second in range(3, int(total) + 1, 2):
            third = int(total) - first - second
            if third >= 3 and third % 2 == 1:
                result.append((int(first), int(second), int(third)))
    return result


def _alternates(directions: Sequence[str]) -> bool:
    values = [str(value or "").lower() for value in directions]
    return len(values) >= 2 and all(
        left in {"up", "down"}
        and right in {"up", "down"}
        and left != right
        for left, right in zip(values, values[1:])
    )


def _window_protection(
    units: Sequence[Mapping[str, Any]],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    assessor: Callable[..., Mapping[str, Any]],
) -> tuple[str, dict[str, Any]]:
    all_units = list(units)
    if len(all_units) != 5:
        return "unavailable", {"reason": "missing_external_neighbors"}
    ranges: list[list[int]] = []
    for position, unit in enumerate(all_units):
        bounds = _unit_range(unit)
        indices = _unit_indices(unit)
        if bounds is None or indices is None:
            return "unavailable", {
                "reason": "window_unit_range_or_indices_invalid",
                "position": int(position),
            }
        if indices[0] != bounds[0] or indices[-1] != bounds[1]:
            return "unavailable", {
                "reason": "window_unit_range_mismatch",
                "position": int(position),
                "range": bounds,
                "indices": [indices[0], indices[-1]],
            }
        ranges.append(bounds)
    if any(left[1] + 1 != right[0] for left, right in zip(ranges, ranges[1:])):
        return "unavailable", {
            "reason": "window_units_not_strictly_adjacent",
            "ranges": ranges,
        }
    current_lengths = [len(_unit_indices(unit) or []) for unit in all_units[1:4]]
    if any(length < 3 or length % 2 == 0 for length in current_lengths):
        return "unavailable", {
            "reason": "current_partition_not_odd_min",
            "current_lengths": current_lengths,
        }
    for position, unit in enumerate(all_units):
        unit_reasons = _protection_reasons(unit)
        if any(reason in {"explicit:frozen", "explicit:is_frozen", "explicit:boundary_frozen", "explicit:repair_frozen"} for reason in unit_reasons):
            return "unavailable", {
                "reason": "pre_existing_frozen",
                "position": int(position),
                "protection_reasons": unit_reasons,
            }
        if unit_reasons:
            return "unavailable", {
                "reason": "window_protection",
                "position": int(position),
                "protection_reasons": unit_reasons,
            }
        confirmation = _confirmed(unit, segment_by_idx=segment_by_idx, assessor=assessor)
        if confirmation.get("status") != "pass":
            return "unavailable", {
                "reason": "window_confirmation_failed",
                "position": int(position),
                "confirmation": confirmation,
            }
        indices = _unit_indices(unit)
        if indices is None:
            return "unavailable", {"reason": "window_unit_indices_not_contiguous", "position": int(position)}
        if any(idx not in segment_by_idx for idx in indices):
            return "unavailable", {"reason": "window_source_rows_missing", "position": int(position)}
    family_keys = [_family_key(unit) for unit in all_units]
    if any(family_keys):
        return "unavailable", {
            "reason": "structural_family_boundary",
            "family_keys": [list(key) for key in family_keys],
        }
    directions = [_direction(unit) for unit in all_units]
    if not _alternates(directions):
        return "unavailable", {"reason": "direction_alternation", "directions": directions}
    return "available", {"directions": directions, "family_keys": [list(key) for key in family_keys]}


def _window_ranges(units: Sequence[Mapping[str, Any]]) -> list[list[int]]:
    result: list[list[int]] = []
    for unit in units:
        bounds = _unit_range(unit)
        if bounds is None:
            return []
        result.append(bounds)
    return result


def _manual_entries(manual_payload: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(manual_payload, Mapping):
        return []
    raw = manual_payload.get("windows")
    if not isinstance(raw, list):
        raw = manual_payload.get("segments")
    if not isinstance(raw, list):
        return []
    return [dict(row) for row in raw if isinstance(row, Mapping)]


def _manual_ranges(row: Mapping[str, Any]) -> list[list[int]]:
    for key in ("partition_ranges", "ranges", "manual_ranges"):
        raw = row.get(key)
        if isinstance(raw, list) and raw and all(isinstance(item, (list, tuple)) and len(item) == 2 for item in raw):
            try:
                return [[int(item[0]), int(item[1])] for item in raw]
            except (TypeError, ValueError):
                return []
    raw_boundaries = row.get("boundaries")
    window = row.get("window_range", row.get("range"))
    if isinstance(raw_boundaries, (list, tuple)) and len(raw_boundaries) == 2 and isinstance(window, (list, tuple)) and len(window) == 2:
        try:
            start, end = int(window[0]), int(window[1])
            b1, b2 = int(raw_boundaries[0]), int(raw_boundaries[1])
            return [[start, b1], [b1 + 1, b2], [b2 + 1, end]]
        except (TypeError, ValueError):
            return []
    if "start_seg_idx" in row and "end_seg_idx" in row:
        try:
            return [[int(row["start_seg_idx"]), int(row["end_seg_idx"])]]
        except (TypeError, ValueError):
            return []
    return []


def _manual_partition_for_window(
    entries: Sequence[Mapping[str, Any]],
    window_range: Sequence[int],
) -> tuple[list[list[int]], list[dict[str, Any]]] | None:
    """Reconstruct one exact three-row manual partition for a window.

    The real review export stores one range per ``segments`` row and has no
    accept/reject field.  A complete contiguous run of exactly three rows is
    therefore the positive manual partition; all generated alternatives in
    that same window are negative labels.  The synthetic ``windows`` format
    remains accepted for focused tests and earlier review artifacts.
    """
    if len(window_range) != 2:
        return None
    start, end = int(window_range[0]), int(window_range[1])
    for row in entries:
        ranges = _manual_ranges(row)
        if ranges and len(ranges) == 3 and ranges[0][0] == start and ranges[-1][1] == end:
            if all(left[1] + 1 == right[0] for left, right in zip(ranges, ranges[1:])):
                return ranges, [dict(row)]

    rows: list[tuple[list[int], dict[str, Any]]] = []
    for row in entries:
        ranges = _manual_ranges(row)
        if len(ranges) != 1:
            continue
        bounds = ranges[0]
        if bounds[0] >= start and bounds[1] <= end:
            rows.append((bounds, dict(row)))
    rows.sort(key=lambda item: (int(item[0][0]), int(item[0][1])))
    cursor = start
    partition: list[list[int]] = []
    contributors: list[dict[str, Any]] = []
    for bounds, row in rows:
        if bounds[0] != cursor:
            if bounds[0] > cursor:
                break
            continue
        partition.append(list(bounds))
        contributors.append(row)
        cursor = int(bounds[1]) + 1
        if len(partition) > 3:
            return None
    if cursor == end + 1 and len(partition) == 3:
        return partition, contributors
    return None


def _label_value(row: Mapping[str, Any]) -> bool | None:
    for key in ("accepted", "is_valid", "valid", "label", "decision", "class"):
        if key not in row:
            continue
        value = row.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in {0, 1}:
            return bool(value)
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"a", "accept", "accepted", "valid", "yes", "true", "1", "保留", "合格"}:
                return True
            if lowered in {"b", "reject", "rejected", "invalid", "no", "false", "0", "剔除", "不合格"}:
                return False
    return None


def _attach_manual_labels(
    candidates: Sequence[dict[str, Any]],
    manual_payload: Mapping[str, Any] | None,
) -> int:
    entries = _manual_entries(manual_payload)
    attached = 0
    for candidate in candidates:
        candidate_ranges = [
            list(candidate["candidate_partition"]["ranges"][key])
            for key in ("left", "middle", "right")
        ]
        reconstructed = _manual_partition_for_window(entries, candidate["window_range"])
        if reconstructed is not None:
            manual_partition, matching = reconstructed
            candidate["manual_label"] = candidate_ranges == manual_partition
            candidate["manual_label_source"] = "post_generation_three_segment_manual_partition"
            candidate["manual_matches"] = [dict(row) for row in matching]
            attached += 1
            continue
        matching = [
            dict(row)
            for row in entries
            if _manual_ranges(row) == candidate_ranges
            or (
                len(_manual_ranges(row)) == 1
                and _manual_ranges(row)[0] == candidate["window_range"]
                and _label_value(row) is not None
            )
        ]
        if not matching:
            continue
        label = _label_value(matching[0])
        if label is not None:
            candidate["manual_label"] = bool(label)
            candidate["manual_label_source"] = "post_generation_range_match"
            attached += 1
        candidate["manual_matches"] = [dict(row) for row in matching]
    return int(attached)


def _candidate_hash_rows(candidates: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    # Keep only deterministic, independently generated candidate facts.  The
    # function is also intentionally tolerant of future diagnostic fields.
    excluded = {"manual_label", "manual_label_source", "manual_matches"}
    return [
        {str(key): value for key, value in candidate.items() if str(key) not in excluded}
        for candidate in candidates
    ]


def candidate_summary_hash(candidates: Sequence[Mapping[str, Any]]) -> str:
    payload = json.dumps(
        _candidate_hash_rows(candidates),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _rule_predictions(candidate: Mapping[str, Any]) -> dict[str, bool]:
    accepted = bool(candidate.get("accepted"))
    features = candidate.get("features") if isinstance(candidate.get("features"), Mapping) else {}
    delta = features.get("favorable_move_delta")
    positive_delta = isinstance(delta, (int, float)) and float(delta) > EPSILON
    endpoint_delta = features.get("strict_endpoint_extreme_score_delta")
    pivot_delta = features.get("pivot_window_count_delta")
    nonnegative_endpoint_delta = isinstance(endpoint_delta, (int, float)) and float(endpoint_delta) >= 0
    nonnegative_pivot_delta = isinstance(pivot_delta, (int, float)) and float(pivot_delta) >= 0
    return {
        "A": accepted,
        "B": accepted and positive_delta,
        "C": accepted and positive_delta and nonnegative_endpoint_delta and nonnegative_pivot_delta,
    }


def _label_for_candidate(candidate: Mapping[str, Any], labels: Mapping[str, Any] | None) -> bool | None:
    key = str(candidate.get("candidate_id") or "")
    if isinstance(labels, Mapping) and key in labels:
        value = labels[key]
        if isinstance(value, bool):
            return value
        return _label_value({"label": value})
    value = candidate.get("manual_label")
    if isinstance(value, bool):
        return value
    return None


def _metrics(rows: Sequence[tuple[bool, bool]]) -> dict[str, Any]:
    if not rows:
        return {"sample_count": 0, "accuracy": None, "true_positive": 0, "false_positive": 0, "false_negative": 0}
    tp = sum(pred and truth for pred, truth in rows)
    fp = sum(pred and not truth for pred, truth in rows)
    fn = sum((not pred) and truth for pred, truth in rows)
    correct = sum(pred == truth for pred, truth in rows)
    return {
        "sample_count": int(len(rows)),
        "accuracy": float(correct / len(rows)),
        "true_positive": int(tp),
        "false_positive": int(fp),
        "false_negative": int(fn),
    }


def evaluate_frozen_rule_families(
    candidates_or_report: Sequence[Mapping[str, Any]] | Mapping[str, Any],
    *,
    labels: Mapping[str, Any] | None = None,
    train_end: int | None = None,
    holdout_start: int | None = None,
) -> dict[str, Any]:
    """Evaluate frozen A/B/C scaffolding, selecting on train only."""
    if isinstance(candidates_or_report, Mapping):
        raw_candidates = candidates_or_report.get("candidates")
        candidates = [dict(row) for row in raw_candidates if isinstance(row, Mapping)] if isinstance(raw_candidates, list) else []
    else:
        candidates = [dict(row) for row in candidates_or_report if isinstance(row, Mapping)]
    train_rows: list[tuple[str, bool, bool]] = []
    holdout_rows: list[tuple[str, bool, bool]] = []
    for candidate in candidates:
        truth = _label_for_candidate(candidate, labels)
        if truth is None:
            continue
        window = candidate.get("window_range")
        end = int(window[1]) if isinstance(window, (list, tuple)) and len(window) == 2 else None
        start = int(window[0]) if isinstance(window, (list, tuple)) and len(window) == 2 else None
        split = "train" if train_end is not None and end is not None and end <= int(train_end) else (
            "holdout" if holdout_start is not None and start is not None and start >= int(holdout_start) else "unassigned"
        )
        predictions = _rule_predictions(candidate)
        for family, prediction in predictions.items():
            if split == "train":
                train_rows.append((family, prediction, bool(truth)))
            elif split == "holdout":
                holdout_rows.append((family, prediction, bool(truth)))
    train_metrics = {
        family: _metrics([(pred, truth) for fam, pred, truth in train_rows if fam == family])
        for family in RULE_FAMILY_SPECS
    }
    selected_rule = None
    if any(int(row["sample_count"]) > 0 for row in train_metrics.values()):
        selected_rule = max(
            RULE_FAMILY_SPECS,
            key=lambda family: (
                float(train_metrics[family]["accuracy"] or -1.0),
                -int(train_metrics[family]["false_positive"]),
                -ord(family),
            ),
        )
    holdout_metrics = {
        family: _metrics([(pred, truth) for fam, pred, truth in holdout_rows if fam == family])
        for family in RULE_FAMILY_SPECS
    }
    return {
        "status": "scaffold",
        "rule_families": {
            family: {"description": description, "frozen": True}
            for family, description in RULE_FAMILY_SPECS.items()
        },
        "train": {
            "end": None if train_end is None else int(train_end),
            "metrics": train_metrics,
        },
        "holdout": {
            "start": None if holdout_start is None else int(holdout_start),
            "metrics": holdout_metrics,
        },
        "selection": {
            "selected_rule": selected_rule,
            "selection_split": "train_only",
            "holdout_used_for_selection": False,
            "rule_frozen_before_holdout": True,
        },
    }


def audit_three_walk_rephase(
    final_units: Sequence[Mapping[str, Any]],
    l0_segments: Sequence[Mapping[str, Any]],
    *,
    manual_payload: Mapping[str, Any] | None = None,
    domain_start: int | None = None,
    domain_end: int | None = None,
    train_end: int | None = None,
    holdout_start: int | None = None,
    assessor: Callable[..., Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Enumerate all hard-valid three-walk rephasing alternatives."""
    from chan_recursive_engine.pipeline.formal_walk_confirmation import assess_formal_walk_confirmation

    confirmation_assessor = assessor or assess_formal_walk_confirmation
    _, segment_by_idx = _normalize_segments(l0_segments)
    units = sorted(
        (dict(row) for row in final_units if isinstance(row, Mapping)),
        key=lambda row: (_unit_range(row) or [10**18, 10**18]),
    )
    windows: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    excluded_current_count = 0
    for position in range(1, max(1, len(units) - 3)):
        if position + 3 >= len(units):
            break
        outer_and_window = units[position - 1 : position + 4]
        if len(outer_and_window) != 5:
            continue
        previous, first, middle, last, following = outer_and_window
        internal = [first, middle, last]
        internal_ranges = _window_ranges(internal)
        outer_ranges = _window_ranges([previous, following])
        window_start = internal_ranges[0][0] if internal_ranges else None
        window_end = internal_ranges[-1][1] if internal_ranges else None
        if (
            domain_start is not None
            and domain_end is not None
            and window_start is not None
            and window_end is not None
            and (window_start < int(domain_start) or window_end > int(domain_end))
        ):
            continue
        window_id = f"w{int(position)}"
        window_row: dict[str, Any] = {
            "window_id": window_id,
            "window_position": int(position),
            "window_range": None if window_start is None or window_end is None else [int(window_start), int(window_end)],
            "outer_ranges": outer_ranges,
            "current_partition": {"ranges": internal_ranges, "lengths": [int(row[1] - row[0] + 1) for row in internal_ranges]},
            "status": "unavailable",
            "unavailable_reason": None,
            "guard": {},
            "candidates": [],
            "full_exact_regression": {"status": "not_evaluated", "manual_match": False, "current_partition_excluded": True},
        }
        guard_status, guard = _window_protection(
            outer_and_window,
            segment_by_idx=segment_by_idx,
            assessor=confirmation_assessor,
        )
        window_row["guard"] = guard
        if guard_status != "available" or not internal_ranges or window_start is None or window_end is None:
            window_row["unavailable_reason"] = str(guard.get("reason") or "window_unavailable")
            windows.append(window_row)
            continue
        domain_indices = list(range(int(window_start), int(window_end) + 1))
        if any(idx not in segment_by_idx for idx in domain_indices):
            window_row["unavailable_reason"] = "window_source_rows_missing_or_noncontinuous"
            windows.append(window_row)
            continue
        current_lengths = tuple(int(row[1] - row[0] + 1) for row in internal_ranges)
        window_row["status"] = "available"
        for lengths in _odd_compositions(len(domain_indices)):
            if lengths == current_lengths:
                excluded_current_count += 1
                continue
            boundaries = [
                int(window_start + lengths[0] - 1),
                int(window_start + lengths[0] + lengths[1] - 1),
            ]
            ranges = [
                [int(window_start), boundaries[0]],
                [boundaries[0] + 1, boundaries[1]],
                [boundaries[1] + 1, int(window_end)],
            ]
            candidate_id = f"{window_id}:{lengths[0]}-{lengths[1]}-{lengths[2]}"
            candidate_row: dict[str, Any] = {
                "candidate_id": candidate_id,
                "window_id": window_id,
                "window_position": int(position),
                "window_range": [int(window_start), int(window_end)],
                "outer_ranges": outer_ranges,
                "current_partition": {"ranges": internal_ranges, "lengths": [int(value) for value in current_lengths]},
                "candidate_partition": {
                    "lengths": [int(value) for value in lengths],
                    "ranges": {"left": ranges[0], "middle": ranges[1], "right": ranges[2]},
                    "boundaries": boundaries,
                },
                "boundary_move_vector": [
                    int(boundaries[0] - internal_ranges[0][1]),
                    int(boundaries[1] - internal_ranges[1][1]),
                ],
                "boundary_move_max": int(max(abs(boundaries[0] - internal_ranges[0][1]), abs(boundaries[1] - internal_ranges[1][1]))),
                "gate_statuses": {"window": "pass", "odd_lengths": "pass"},
                "first_rejection_gate": None,
                "accepted": False,
            }

            def reject(gate: str, reason: Any) -> None:
                candidate_row["gate_statuses"][gate] = "reject"
                candidate_row["first_rejection_gate"] = gate
                candidate_row[f"{gate}_reason"] = reason

            blocks: list[dict[str, Any]] = []
            offsets = (0, lengths[0], lengths[0] + lengths[1])
            for name, offset, length in zip(("left", "middle", "right"), offsets, lengths):
                block = _candidate(domain_indices, segment_by_idx=segment_by_idx, start_offset=offset, length=length)
                if block is None:
                    reject(f"{name}_legal", "production_legal_candidate_rejected")
                    break
                blocks.append(block)
                candidate_row["gate_statuses"][f"{name}_legal"] = "pass"
            if len(blocks) != 3:
                candidates.append(candidate_row)
                window_row["candidates"].append(candidate_row)
                continue
            center_facts = []
            for name, block in zip(("left", "middle", "right"), blocks):
                violations = _structure_violations(block, segment_by_idx)
                candidate_row[f"{name}_structure_violations"] = violations
                center_facts.append({"role": name, "centers": _center_facts(block, segment_by_idx)})
                if violations is None:
                    reject(f"{name}_structure", "production_structure_unavailable")
                    break
                if violations:
                    reject(f"{name}_structure", violations)
                    break
                candidate_row["gate_statuses"][f"{name}_structure"] = "pass"
            candidate_row["center_roles"] = center_facts
            if candidate_row.get("first_rejection_gate") is not None:
                candidates.append(candidate_row)
                window_row["candidates"].append(candidate_row)
                continue
            confirmations: dict[str, Any] = {}
            for name, block in zip(("left", "middle", "right"), blocks):
                confirmation = _candidate_confirmation(block, segment_by_idx=segment_by_idx, assessor=confirmation_assessor)
                confirmations[name] = confirmation
                candidate_row["gate_statuses"][f"{name}_confirmation"] = confirmation.get("status", "unavailable")
                if confirmation.get("status") != "pass":
                    reject(f"{name}_confirmation", confirmation)
                    break
            candidate_row["confirmations"] = confirmations
            if candidate_row.get("first_rejection_gate") is not None:
                candidates.append(candidate_row)
                window_row["candidates"].append(candidate_row)
                continue
            directions = [_direction(previous), *[_direction(block) for block in blocks], _direction(following)]
            candidate_row["directions"] = directions
            if not _alternates(directions):
                reject("direction_alternation", directions)
                candidates.append(candidate_row)
                window_row["candidates"].append(candidate_row)
                continue
            candidate_row["gate_statuses"]["direction_alternation"] = "pass"
            old_moves = [_move(unit, segment_by_idx) for unit in internal]
            new_moves = [_move(block, segment_by_idx) for block in blocks]
            old_endpoint_scores = [int(unit.get("strict_endpoint_extreme_score") or 0) for unit in internal]
            new_endpoint_scores = [int(block.get("strict_endpoint_extreme_score") or 0) for block in blocks]
            old_pivot_counts = [int(unit.get("pivot_window_count") or 0) for unit in internal]
            new_pivot_counts = [int(block.get("pivot_window_count") or 0) for block in blocks]
            candidate_row["features"] = {
                "favorable_move_old": old_moves,
                "favorable_move_new": new_moves,
                "favorable_move_total": None if any(value is None for value in new_moves) else float(sum(value for value in new_moves if value is not None)),
                "favorable_move_delta": None
                if any(value is None for value in [*old_moves, *new_moves])
                else float(sum(value for value in new_moves if value is not None) - sum(value for value in old_moves if value is not None)),
                "strict_endpoint_extreme_scores_old": old_endpoint_scores,
                "strict_endpoint_extreme_scores": new_endpoint_scores,
                "strict_endpoint_extreme_score_total_old": int(sum(old_endpoint_scores)),
                "strict_endpoint_extreme_score_total": int(sum(new_endpoint_scores)),
                "strict_endpoint_extreme_score_delta": int(sum(new_endpoint_scores) - sum(old_endpoint_scores)),
                "pivot_window_counts_old": old_pivot_counts,
                "pivot_window_counts": new_pivot_counts,
                "pivot_window_count_total_old": int(sum(old_pivot_counts)),
                "pivot_window_count_total": int(sum(new_pivot_counts)),
                "pivot_window_count_delta": int(sum(new_pivot_counts) - sum(old_pivot_counts)),
                "lengths": [int(value) for value in lengths],
                "directions": [_direction(block) for block in blocks],
                "boundary_move_vector": list(candidate_row["boundary_move_vector"]),
                "boundary_move_max": int(candidate_row["boundary_move_max"]),
            }
            candidate_row["blocks"] = [
                {
                    "role": name,
                    "range": list(bounds),
                    "segment_indices": list(block.get("segment_indices") or []),
                    "direction": _direction(block),
                    "length": int(block.get("segment_count") or 0),
                    "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
                    "pivot_window_count": int(block.get("pivot_window_count") or 0),
                }
                for name, block, bounds in zip(("left", "middle", "right"), blocks, ranges)
            ]
            candidate_row["accepted"] = True
            candidates.append(candidate_row)
            window_row["candidates"].append(candidate_row)
        windows.append(window_row)

    # The hash is calculated before manual labels are attached.  This is the
    # key anti-contamination invariant for the review workflow.
    summary_hash = candidate_summary_hash(candidates)
    manual_attached_count = _attach_manual_labels(candidates, manual_payload)
    entries = _manual_entries(manual_payload)
    full_exact_count = 0
    for window in windows:
        current = window.get("current_partition", {}).get("ranges")
        window_range = window.get("window_range")
        if not isinstance(current, list) or not isinstance(window_range, (list, tuple)):
            continue
        reconstructed = _manual_partition_for_window(entries, window_range)
        matched = reconstructed is not None and reconstructed[0] == current
        window["full_exact_regression"] = {
            "status": "flagged" if matched else "not_flagged",
            "manual_match": bool(matched),
            "current_partition_excluded": True,
        }
        full_exact_count += int(matched)
    evaluator = evaluate_frozen_rule_families(
        candidates,
        train_end=train_end,
        holdout_start=holdout_start,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "diagnostic_rule_version": DIAGNOSTIC_RULE_VERSION,
        "status": "available",
        "window_count": int(len(windows)),
        "candidate_count": int(len(candidates)),
        "accepted_candidate_count": int(sum(bool(row.get("accepted")) for row in candidates)),
        "excluded_current_partition_count": int(excluded_current_count),
        "full_exact_regression_count": int(full_exact_count),
        "manual_label_attached_count": int(manual_attached_count),
        "candidate_summary_hash": summary_hash,
        "windows": windows,
        "candidates": candidates,
        "train_holdout_evaluation": evaluator,
        "temporal_safety": {
            "future_data_used_for_candidate_generation": False,
            "manual_labels_attached_after_candidate_generation": True,
            "production_partition_modified": False,
        },
    }


def _extract_l0_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    levels = payload.get("levels")
    if isinstance(levels, list):
        for entry in levels:
            if isinstance(entry, Mapping) and str(entry.get("level") or "") == "L0":
                nested = entry.get("payload")
                if isinstance(nested, Mapping):
                    return nested
    return payload


def run(
    *,
    input_path: Path,
    manual_path: Path | None = DEFAULT_MANUAL,
    domain_start: int = DEFAULT_DOMAIN[0],
    domain_end: int = DEFAULT_DOMAIN[1],
    train_end: int = DEFAULT_TRAIN_END,
    holdout_start: int = DEFAULT_HOLDOUT_START,
) -> dict[str, Any]:
    if int(domain_start) < 1 or int(domain_end) < int(domain_start):
        raise ValueError("invalid requested L0 domain")
    root_rows, input_facts = _load_root_l0(input_path)
    if int(domain_end) > len(root_rows):
        raise ValueError(
            f"requested domain ends at {int(domain_end)}, input has {len(root_rows)} rows"
        )

    # This is the only production classification call.  It always receives a
    # fresh prefix and force_full=True; no prior incremental state is reused.
    from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_authoritative

    classified_rows = root_rows[: int(domain_end)]
    authoritative = classify_same_level_authoritative(
        classified_rows,
        symbol="XAUUSD",
        base_level="1M",
        algorithm_revision="three-walk-rephase-audit",
        force_full=True,
    )
    production_report = authoritative.get("report") if isinstance(authoritative, Mapping) else None
    if not isinstance(production_report, Mapping):
        raise ValueError("authoritative classifier returned no report")
    analysis_payload, production_facts = _analysis_payload_from_authoritative(
        production_report,
        expected_input_count=len(classified_rows),
    )

    # Manual data is intentionally loaded after classification and is never
    # passed to production or used to create candidate windows.
    manual = None
    if manual_path is not None:
        manual = json.loads(manual_path.read_text(encoding="utf-8-sig"))
    result = audit_three_walk_rephase(
        analysis_payload["units"],
        analysis_payload["l0"],
        manual_payload=manual if isinstance(manual, Mapping) else None,
        domain_start=int(domain_start),
        domain_end=int(domain_end),
        train_end=int(train_end),
        holdout_start=int(holdout_start),
    )
    result["runner"] = {
        "entry_point": "chan_recursive_engine.pipeline.same_level_recursive.classify_same_level_authoritative",
        "algorithm_revision": "three-walk-rephase-audit",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "mode": "force_full_recompute",
        "previous_state_used": False,
        "input_path": str(input_path),
        "input_facts": input_facts,
        "classified_input_row_count": int(len(classified_rows)),
        "as_of_root_idx": int(domain_end),
        "domain": [int(domain_start), int(domain_end)],
        "manual_loaded_after_production_call": True,
        "manual_json_passed_to_production": False,
        "production_facts": production_facts,
    }
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, required=True)
    parser.add_argument("--manual", type=Path, default=DEFAULT_MANUAL)
    parser.add_argument("--domain-start", type=int, default=DEFAULT_DOMAIN[0])
    parser.add_argument("--domain-end", type=int, default=DEFAULT_DOMAIN[1])
    parser.add_argument("--train-end", type=int, default=DEFAULT_TRAIN_END)
    parser.add_argument("--holdout-start", type=int, default=DEFAULT_HOLDOUT_START)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args(argv)
    report = run(
        input_path=args.input_json,
        manual_path=args.manual,
        domain_start=args.domain_start,
        domain_end=args.domain_end,
        train_end=args.train_end,
        holdout_start=args.holdout_start,
    )
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("schema_version", "window_count", "candidate_count", "accepted_candidate_count", "candidate_summary_hash")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
