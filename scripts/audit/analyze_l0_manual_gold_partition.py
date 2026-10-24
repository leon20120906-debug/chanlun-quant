"""Compare the first manual L0 gold partition with a review HTML snapshot.

This is a read-only diagnostic.  It does not modify the manual export, the
HTML payload, or any classifier output.  Manual ranges that violate the
current L0 hard structure predicate are reported separately and excluded from
boundary-agreement targets; those ranges are evidence for a rule discussion,
not labels for tuning the endpoint repair.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANUAL = ROOT / "rengong" / "xauusd_l0_manual_partition (18).json"
DEFAULT_HTML = ROOT / "output" / "l0_l1_review_current_rules" / "xauusd2400_L0_to_L1_partition_20260829.html"
DEFAULT_DOMAIN = (3328, 5020)
DEFAULT_TRAIN_END = 4524
DEFAULT_HOLDOUT_START = 4529
REPORT_SCHEMA_VERSION = "l0_manual_gold_partition_comparison_v3"
BOUNDARY_MATCHING_METHOD = (
    "ordered_exclusive_exact_first_then_within_2_then_min_distance"
)
NEAREST_METRICS_ROLE = "nonexclusive_diagnostic_only"
ERROR_FAMILY_RULES = {
    "full_exact": "exact manual range is an algorithm range and has no strict internal algorithm end",
    "pure_oversplit": "exact start-1 and end boundaries plus at least one strict internal algorithm end",
    "exact_boundaries_nonwalk_gap": "exact start-1 and end boundaries but no walk range or internal walk end",
    "boundary_shift": "right boundary is within +/-2 and the start-1 boundary is exact",
    "exact_end_start_misaligned": "right boundary is exact but start-1 boundary is absent",
    "start_boundary_missing": "right boundary is within +/-2 but start-1 boundary is absent",
    "far_missing": "no right algorithm end is within +/-2",
}
COUNTERFACTUAL_REASON_RULES = {
    "candidate_outside_original_window": "an explicit event window/original range does not contain the manual candidate",
    "candidate_rejected_by_hard_filter": "an event explicitly records hard-filter rejection",
    "candidate_valid_but_score_lost": "an event explicitly records a valid candidate score below a selected/winner score",
    "candidate_selected_then_overwritten": "an explicit replacement/selected range equals the manual range and the final right boundary is absent",
    "source_stage_frozen_before_solver": "an event explicitly records a frozen source stage before solving",
    "insufficient_event_evidence": "no unique associated event proves one of the supported causes",
}
LOW_CONFIDENCE_RANGES = (
    (3328, 3328),
    (3525, 3528),
    (3621, 3630),
    (3723, 3728),
    (4123, 4130),
    (4225, 4228),
    (4525, 4528),
    (4627, 4632),
    (4824, 4829),
    (4927, 4930),
)
HARD_STRUCTURE_ISSUES = frozenset(
    {
        "center_segment_count_gte_9",
        "center_dd_gg_overlap",
        "unresolved_upgrade_a_center_gte_9",
        "unresolved_upgrade_b_ggdd_overlap",
    }
)

# These fields are copied only when they are present on an algorithm unit.
# In particular, an absent repair/profile/source-id field is not reconstructed
# from ``source_layer`` or from a display label: provenance is evidence, not a
# guess made by this diagnostic.
_OPTIONAL_PROVENANCE_FIELDS = frozenset(
    {
        "source_layer",
        "fallback_repair_rule",
        "repair_rule",
        "partition_profile",
        "source_final_unit_ids",
        "source_final_unit_labels",
        "source_stage1_trend_ids",
        "source_root_l0_segment_indices",
        "source_l0_segment_indices",
        "source_ranges",
        "source_range",
        "root_range",
        "fallback_structural_family_ids",
        "fallback_structural_outer_range",
        "global_indices",
        "segment_indices",
        "connector_global_indices",
        "leave_global_indices",
        "center_member_global_indices",
        "center_member_range",
        "connector_range",
        "leave_range",
        "centers",
    }
)


def _copy_present_provenance(
    raw: Mapping[str, Any],
    *,
    fields: Iterable[str] = _OPTIONAL_PROVENANCE_FIELDS,
) -> dict[str, Any]:
    """Copy provenance fields without inventing values for absent fields."""
    result = {
        str(key): raw[key]
        for key in fields
        if key in raw and raw[key] is not None
    }
    # Production revisions have added singular/plural source ids and nested
    # fallback ranges over time.  Preserve those names generically while
    # avoiding unrelated display fields.
    for key, value in raw.items():
        key_text = str(key)
        if value is None or key_text in result:
            continue
        if (
            key_text.startswith("source_")
            or key_text.startswith("fallback_")
            or key_text.endswith("_range")
            or key_text.endswith("_ranges")
        ):
            result[key_text] = value
    return result


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def load_html_payload(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    match = re.search(
        r'<script id="payload" type="application/json">(.*?)</script>',
        text,
        re.DOTALL,
    )
    if match is None:
        raise ValueError(f"review payload not found in {path}")
    value = json.loads(match.group(1))
    if not isinstance(value, dict):
        raise ValueError(f"review payload is not an object: {path}")
    return value


def _is_low_confidence(
    start: int,
    end: int,
    ranges: Sequence[tuple[int, int]] = (),
) -> bool:
    return any(start <= high and end >= low for low, high in ranges)


def _manual_rows(
    payload: Mapping[str, Any],
    *,
    domain_start: int,
    domain_end: int,
    low_confidence_ranges: Sequence[tuple[int, int]] = (),
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    raw_rows = payload.get("segments") or []
    if not isinstance(raw_rows, list):
        raise ValueError("manual payload does not contain a segments list")
    rows: list[dict[str, Any]] = []
    counts = Counter()
    for raw in raw_rows:
        if not isinstance(raw, Mapping):
            continue
        try:
            start = int(raw["start_seg_idx"])
            end = int(raw["end_seg_idx"])
            count = int(raw.get("segment_count") or end - start + 1)
        except (KeyError, TypeError, ValueError):
            counts["malformed"] += 1
            continue
        if start < domain_start or end > domain_end or end < start:
            counts["outside_domain"] += 1
            continue
        if _is_low_confidence(start, end, low_confidence_ranges):
            counts["low_confidence_excluded"] += 1
            continue
        if count < 3 or count % 2 == 0:
            counts["invalid_odd_or_minimum"] += 1
            continue
        row = {
            "manual_segment_id": int(raw.get("manual_segment_id") or len(rows) + 1),
            "start": start,
            "end": end,
            "length": end - start + 1,
        }
        rows.append(row)
        counts["valid_domain_rows"] += 1
    rows.sort(key=lambda row: (row["start"], row["end"], row["manual_segment_id"]))
    return rows, {str(key): int(value) for key, value in counts.items()}


def _normalize_direction(row: Mapping[str, Any]) -> str:
    """Normalize source direction without treating an invalid value as DOWN."""
    for field in ("dir", "direction"):
        value = str(row.get(field) or "").strip().lower()
        if value in {"up", "down"}:
            return value.upper()
    try:
        p1 = float(row["p1"])
        p2 = float(row["p2"])
    except (KeyError, TypeError, ValueError):
        return ""
    return "UP" if p2 >= p1 else "DOWN"


def _source_rows(
    html_payload: Mapping[str, Any],
    *,
    domain_start: int,
    domain_end: int,
) -> list[dict[str, Any]]:
    raw_rows = html_payload.get("l0") or []
    if not isinstance(raw_rows, list):
        raise ValueError("HTML payload does not contain an l0 list")
    rows: list[dict[str, Any]] = []
    for raw in raw_rows:
        if not isinstance(raw, Mapping):
            continue
        try:
            idx = int(raw["global_idx"])
        except (KeyError, TypeError, ValueError):
            continue
        if not domain_start <= idx <= domain_end:
            continue
        row = dict(raw)
        row["idx"] = idx
        row["name"] = f"seg{idx}"
        row["dir"] = _normalize_direction(row)
        row["high"] = float(row.get("high", max(float(row["p1"]), float(row["p2"]))))
        row["low"] = float(row.get("low", min(float(row["p1"]), float(row["p2"]))))
        rows.append(row)
    rows.sort(key=lambda row: int(row["idx"]))
    expected = list(range(domain_start, domain_end + 1))
    actual = [int(row["idx"]) for row in rows]
    if actual != expected:
        raise ValueError(
            f"HTML l0 does not cover the requested domain continuously: "
            f"expected {domain_start}–{domain_end}, got {actual[:1]}–{actual[-1:] }"
        )
    return rows


def _algorithm_rows(
    html_payload: Mapping[str, Any],
    *,
    domain_start: int,
    domain_end: int,
) -> list[dict[str, Any]]:
    raw_units = html_payload.get("units") or []
    if not isinstance(raw_units, list):
        raise ValueError("HTML payload does not contain a units list")
    rows: list[dict[str, Any]] = []
    for raw in raw_units:
        if not isinstance(raw, Mapping) or str(raw.get("unit_type") or "") != "walk":
            continue
        try:
            start = int(raw["global_start"])
            end = int(raw["global_end"])
        except (KeyError, TypeError, ValueError):
            continue
        # Keep the immediately preceding walk as well as units whose endpoint
        # falls inside the requested domain.  Its end at domain_start-1 is the
        # left external boundary of the first manual candidate in this scope.
        if end < domain_start - 1 or end > domain_end or end < start:
            continue
        row = {
            "algorithm_unit_id": int(raw.get("final_unit_id") or len(rows) + 1),
            "start": start,
            "end": end,
            "length": end - start + 1,
            "status": str(raw.get("status") or ""),
            "projects_to_formal_l1": bool(raw.get("projects_to_formal_l1")),
            "audit_status": str(raw.get("audit_status") or ""),
            "audit_issue_types": [str(value) for value in raw.get("audit_issue_types") or []],
        }
        if raw.get("source_layer") is not None:
            row["source_layer"] = str(raw["source_layer"])
        row.update(_copy_present_provenance(raw))
        rows.append(row)
    rows.sort(key=lambda row: (row["start"], row["end"], row["algorithm_unit_id"]))
    return rows


_REPAIR_EVENT_CONTAINER_HINTS = frozenset(
    {
        "final_assembly_repairs",
        "repair_events",
        "repairs",
    }
)
_REPAIR_EVENT_RANGE_FIELDS = (
    ("source", "source_range"),
    ("source", "source_ranges"),
    ("original", "original_range"),
    ("original", "original_ranges"),
    ("original", "original_window"),
    ("original", "original_window_range"),
    ("original", "original_window_ranges"),
    ("window", "window_range"),
    ("window", "window_ranges"),
    ("window", "solver_window_range"),
    ("window", "solver_window_ranges"),
    ("replacement", "replacement_range"),
    ("replacement", "replacement_ranges"),
    ("target", "target_range"),
    ("target", "target_ranges"),
    ("candidate", "candidate_range"),
    ("candidate", "candidate_ranges"),
    ("selected_candidate", "selected_range"),
    ("selected_candidate", "selected_ranges"),
    ("selected_candidate", "candidate_selected_range"),
    ("selected_candidate", "candidate_selected_ranges"),
    ("selected_candidate", "selected_candidate_range"),
    ("selected_candidate", "selected_candidate_ranges"),
    ("root", "root_range"),
    ("root", "root_ranges"),
    ("fallback", "fallback_structural_outer_range"),
)


def _normalize_repair_event(
    raw: Mapping[str, Any],
    *,
    path: str,
    index: int,
    container: str | None = None,
) -> dict[str, Any]:
    """Copy one production event and add only traceability metadata.

    Event payloads have changed shape across the L0 repair passes.  Keep every
    supplied field (including pass-specific fields), but do not create an
    absent score, window, source range, or frozen flag.  ``event_type`` and
    ``rule`` are canonical aliases only when one of their real source fields
    exists.
    """
    event = {
        str(key): value
        for key, value in raw.items()
        if value is not None
    }
    event["event_path"] = str(path)
    event["event_index"] = int(index)
    if container is not None:
        event["event_container"] = str(container)
    event_type = event.get("event_type")
    if event_type is None:
        event_type = event.get("repair_type")
    if event_type is not None:
        event["event_type"] = str(event_type)
    rule = event.get("rule")
    if rule is None:
        rule = event.get("repair_rule")
    if rule is not None:
        event["rule"] = str(rule)
    return event


def _normalize_repair_events(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Collect repair/event lists from an authoritative payload.

    The walk classifier exposes final assembly repairs at the L0 payload and
    earlier passes may expose event lists below ``stage1``/other mappings.  A
    pre-normalized ``repair_events`` list is authoritative when present so a
    runner can safely pass its result through this analyzer without duplicating
    events from the original containers.
    """
    existing = payload.get("repair_events")
    if isinstance(existing, list) and existing:
        return [
            _normalize_repair_event(
                item,
                path=str(item.get("event_path") or "repair_events"),
                index=index,
                container=str(item.get("event_container") or "repair_events"),
            )
            for index, item in enumerate(existing)
            if isinstance(item, Mapping)
        ]

    result: list[dict[str, Any]] = []

    def visit(value: Any, path: str) -> None:
        if isinstance(value, Mapping):
            for key, child in value.items():
                key_text = str(key)
                child_path = f"{path}.{key_text}" if path else key_text
                if isinstance(child, list) and (
                    key_text in _REPAIR_EVENT_CONTAINER_HINTS
                    or "repair" in key_text.lower()
                    or "event" in key_text.lower()
                ):
                    for child_index, item in enumerate(child):
                        if isinstance(item, Mapping):
                            result.append(
                                _normalize_repair_event(
                                    item,
                                    path=f"{child_path}[{child_index}]",
                                    index=len(result),
                                    container=key_text,
                                )
                            )
                    # Event dictionaries may contain ordinary range lists but
                    # are not themselves containers.  Continue through the
                    # parent only, preventing the same event from being
                    # discovered a second time.
                    continue
                visit(child, child_path)
        elif isinstance(value, list):
            for child_index, child in enumerate(value):
                visit(child, f"{path}[{child_index}]")

    visit(payload, "")
    return result


def _event_range_entries(event: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Read only explicit event ranges, retaining their source field/kind."""
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, int]] = set()

    def add(kind: str, field: str, value: Any) -> None:
        values: list[Any]
        if isinstance(value, (list, tuple)) and len(value) >= 2 and not isinstance(
            value[0], (list, tuple, Mapping)
        ):
            values = [value]
        elif isinstance(value, (list, tuple)):
            values = list(value)
        else:
            values = [value]
        for candidate in values:
            if not isinstance(candidate, (list, tuple)) or len(candidate) < 2:
                continue
            try:
                start, end = int(candidate[0]), int(candidate[1])
            except (TypeError, ValueError):
                continue
            if end < start:
                continue
            key = (str(kind), str(field), start, end)
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                {
                    "kind": str(kind),
                    "field": str(field),
                    "range": [int(start), int(end)],
                }
            )

    for kind, field in _REPAIR_EVENT_RANGE_FIELDS:
        if field in event and event[field] is not None:
            add(kind, field, event[field])

    # Some passes publish scalar start/end fields rather than a range object.
    scalar_pairs = (
        ("source", "source_start_seg_idx", "source_end_seg_idx"),
        ("original", "original_start_seg_idx", "original_end_seg_idx"),
        ("window", "window_start_seg_idx", "window_end_seg_idx"),
        ("target", "target_start_seg_idx", "target_end_seg_idx"),
        ("candidate", "candidate_start_seg_idx", "candidate_end_seg_idx"),
        ("selected_candidate", "selected_start_seg_idx", "selected_end_seg_idx"),
        ("selected_candidate", "candidate_selected_start_seg_idx", "candidate_selected_end_seg_idx"),
        ("selected_candidate", "selected_candidate_start_seg_idx", "selected_candidate_end_seg_idx"),
        ("absorbed", "absorbed_gap_start_seg_idx", "absorbed_gap_end_seg_idx"),
        ("absorbed", "absorbed_residual_start_seg_idx", "absorbed_residual_end_seg_idx"),
    )
    for kind, start_field, end_field in scalar_pairs:
        if start_field in event and end_field in event:
            add(kind, f"{start_field}/{end_field}", [event[start_field], event[end_field]])
    return entries


def _repair_events_from_payload(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    events = payload.get("repair_events")
    if isinstance(events, list) and events:
        return [dict(event) for event in events if isinstance(event, Mapping)]
    return _normalize_repair_events(payload)


def _ranges_intersect(left: Sequence[int], right: Sequence[int]) -> bool:
    return max(int(left[0]), int(right[0])) <= min(int(left[1]), int(right[1]))


def _repair_event_matches(
    events: Sequence[Mapping[str, Any]],
    *,
    start: int,
    end: int,
    local_algorithm: Sequence[Mapping[str, Any]],
    nearest_boundary_end: int | None,
    local_matched_algorithm_end: int | None,
) -> list[dict[str, Any]]:
    """Associate events with a candidate using explicit local ranges only."""
    contexts: list[tuple[str, tuple[int, int]]] = [
        ("manual_range", (int(start), int(end))),
        ("left_boundary", (int(start) - 1, int(start) - 1)),
        ("right_boundary", (int(end), int(end))),
    ]
    selected_ends = {
        int(value)
        for value in (nearest_boundary_end, local_matched_algorithm_end)
        if value is not None
    }
    for unit in local_algorithm:
        unit_range = (int(unit["start"]), int(unit["end"]))
        if int(unit["end"]) in selected_ends:
            contexts.append(("nearest_or_matched_unit", unit_range))
        if int(unit["start"]) < int(start) <= int(unit["end"]):
            contexts.append(("crossing_start_unit", unit_range))

    matched: list[dict[str, Any]] = []
    for event_index, raw_event in enumerate(events):
        if not isinstance(raw_event, Mapping):
            continue
        event = dict(raw_event)
        event_ranges = _event_range_entries(event)
        match_reasons: set[str] = set()
        matched_ranges: list[dict[str, Any]] = []
        for event_range in event_ranges:
            for context_name, context_range in contexts:
                if _ranges_intersect(event_range["range"], context_range):
                    match_reasons.add(context_name)
                    matched_ranges.append(
                        {
                            "event_kind": event_range["kind"],
                            "event_field": event_range["field"],
                            "event_range": list(event_range["range"]),
                            "context": context_name,
                            "context_range": [int(context_range[0]), int(context_range[1])],
                        }
                    )
        if not match_reasons:
            continue
        event.setdefault("event_index", int(event_index))
        event["match_reasons"] = sorted(match_reasons)
        event["matched_ranges"] = matched_ranges
        matched.append(event)
    return matched


def _event_ranges_of_kind(event: Mapping[str, Any], kinds: set[str]) -> list[list[int]]:
    return [
        list(entry["range"])
        for entry in _event_range_entries(event)
        if str(entry["kind"]) in kinds
    ]


def _numeric_score(value: Any) -> tuple[float, ...] | None:
    values = value if isinstance(value, (list, tuple)) else [value]
    try:
        return tuple(float(item) for item in values)
    except (TypeError, ValueError):
        return None


def _score_direction(event: Mapping[str, Any]) -> str | None:
    raw = event.get("score_order")
    if raw is None:
        raw = event.get("optimization_direction")
    if isinstance(raw, Mapping):
        raw = raw.get("direction") or raw.get("order") or raw.get("objective")
    value = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if value in {
        "max",
        "maximize",
        "maximise",
        "descending",
        "desc",
        "higher",
        "higher_is_better",
        "largest",
    }:
        return "higher_is_better"
    if value in {
        "min",
        "minimize",
        "minimise",
        "ascending",
        "asc",
        "lower",
        "lower_is_better",
        "smallest",
    }:
        return "lower_is_better"
    return None


def _explicit_score_loss(event: Mapping[str, Any]) -> bool:
    if event.get("lost_on_score") is True:
        return True
    result = event.get("score_comparison_result")
    if isinstance(result, Mapping):
        result = result.get("result") or result.get("outcome") or result.get("candidate")
    value = str(result or "").strip().lower().replace("-", "_").replace(" ", "_")
    return value in {
        "lost",
        "candidate_lost",
        "candidate_lower",
        "candidate_worse",
        "loser",
        "rejected_on_score",
    }


def _score_evidence(
    event: Mapping[str, Any],
    *,
    candidate_range_exact: bool,
) -> dict[str, Any]:
    if not candidate_range_exact:
        return {"status": "unavailable", "reason": "candidate_range_not_exact"}
    candidate_value = next(
        (event[key] for key in ("candidate_score", "losing_candidate_score", "rejected_candidate_score") if key in event),
        None,
    )
    winner_value = next(
        (event[key] for key in ("selected_candidate_score", "selected_score", "winner_score", "best_score", "chosen_score") if key in event),
        None,
    )
    explicit_loss = _explicit_score_loss(event)
    score_direction = _score_direction(event)
    if candidate_value is None or winner_value is None:
        if explicit_loss and event.get("candidate_valid") is True:
            return {
                "status": "available",
                "proof": "explicit_score_loss_marker",
            }
        return {"status": "unavailable", "reason": "candidate_or_winner_score_missing"}
    candidate_score = _numeric_score(candidate_value)
    winner_score = _numeric_score(winner_value)
    if candidate_score is None or winner_score is None:
        return {"status": "unavailable", "reason": "score_not_numeric"}
    if event.get("candidate_valid") is not True and event.get("candidate_is_valid") is not True:
        return {"status": "unavailable", "reason": "candidate_validity_not_explicit"}
    if event.get("candidate_selected") is not False and event.get("selected") is not False:
        return {"status": "unavailable", "reason": "candidate_loss_not_explicit"}
    if explicit_loss:
        comparison = "explicit_score_loss_marker"
    elif score_direction == "higher_is_better" and candidate_score < winner_score:
        comparison = "candidate_score_lower_than_winner_under_higher_is_better"
    elif score_direction == "lower_is_better" and candidate_score > winner_score:
        comparison = "candidate_score_higher_than_winner_under_lower_is_better"
    elif score_direction is None:
        return {"status": "unavailable", "reason": "score_direction_missing"}
    else:
        return {"status": "unavailable", "reason": "score_does_not_prove_loss"}
    return {
        "status": "available",
        "candidate_score": list(candidate_score),
        "winner_score": list(winner_score),
        "comparison": comparison,
        "score_direction": score_direction,
    }


def _counterfactual_trace(
    row: Mapping[str, Any],
    *,
    full_range_exact: bool,
    exact_end_boundary: bool,
    events: Sequence[Mapping[str, Any]],
    local_algorithm: Sequence[Mapping[str, Any]],
    nearest_boundary_end: int | None,
    local_matched_algorithm_end: int | None,
) -> dict[str, Any]:
    start, end = int(row["start"]), int(row["end"])
    forced_candidate = {
        "range": [start, end],
        "length": int(row.get("candidate_length") or row.get("length") or end - start + 1),
        "continuous": row.get("candidate_continuous"),
        "odd": row.get("candidate_odd"),
        "legal_simple_candidate": row.get("legal_simple_candidate"),
        "legal_simple_candidate_available": row.get("legal_simple_candidate_available"),
        "structure_violations": list(row.get("structure_violations") or []),
    }
    if full_range_exact:
        return {
            "status": "not_applicable",
            "counterfactual_reason": None,
            "confidence": "not_applicable",
            "ambiguous": False,
            "event_match_count": 0,
            "matched_events": [],
            "forced_candidate": forced_candidate,
            "score_evidence": {"status": "not_applicable", "reason": "full_exact"},
        }

    matched_events = _repair_event_matches(
        events,
        start=start,
        end=end,
        local_algorithm=local_algorithm,
        nearest_boundary_end=nearest_boundary_end,
        local_matched_algorithm_end=local_matched_algorithm_end,
    )
    trace: dict[str, Any] = {
        "status": "available" if matched_events else "insufficient",
        "counterfactual_reason": "insufficient_event_evidence",
        "confidence": "low",
        "ambiguous": len(matched_events) > 1,
        "event_match_count": len(matched_events),
        "matched_events": matched_events,
        "forced_candidate": forced_candidate,
        "score_evidence": {"status": "unavailable", "reason": "no_unique_event"},
        "evidence": [],
    }
    if not matched_events:
        trace["evidence"] = [{"kind": "no_associated_repair_event"}]
        return trace
    if len(matched_events) > 1:
        trace["evidence"] = [{
            "kind": "multiple_events_match",
            "event_indices": [event.get("event_index") for event in matched_events],
        }]
        return trace

    event = matched_events[0]
    candidate_ranges = _event_ranges_of_kind(
        event,
        {"candidate", "selected_candidate"},
    )
    candidate_range_exact = any(
        int(item[0]) == start and int(item[1]) == end
        for item in candidate_ranges
    )
    trace["candidate_range_evidence"] = {
        "status": "available" if candidate_range_exact else "unavailable",
        "exact_manual_range": candidate_range_exact,
        "ranges": candidate_ranges,
    }
    windows = _event_ranges_of_kind(event, {"window", "original"})
    if (
        windows
        and candidate_range_exact
        and not any(start >= int(item[0]) and end <= int(item[1]) for item in windows)
    ):
        trace.update(
            {
                "counterfactual_reason": "candidate_outside_original_window",
                "confidence": "high",
                "evidence": [{"kind": "explicit_window_ranges", "window_ranges": windows}],
            }
        )
        return trace

    rejection_text = " ".join(
        str(event.get(key) or "").lower()
        for key in (
            "filter_reason",
            "rejection_reason",
            "candidate_rejection_reason",
        )
    )
    if (
        candidate_range_exact
        and (
        event.get("candidate_rejected_by_hard_filter") is True
        or event.get("hard_filter_passed") is False
        or event.get("candidate_hard_filter_passed") is False
        or (
            str(event.get("filter_status") or "").lower() in {"rejected", "failed"}
            and "hard" in rejection_text
        )
        or (
            "hard" in rejection_text
            and "filter" in rejection_text
        )
        )
    ):
        trace.update(
            {
                "counterfactual_reason": "candidate_rejected_by_hard_filter",
                "confidence": "high",
                "evidence": [{"kind": "explicit_hard_filter_rejection"}],
            }
        )
        return trace

    score_evidence = _score_evidence(
        event,
        candidate_range_exact=candidate_range_exact,
    )
    trace["score_evidence"] = score_evidence
    if score_evidence.get("status") == "available":
        trace.update(
            {
                "counterfactual_reason": "candidate_valid_but_score_lost",
                "confidence": "high",
                "evidence": [{"kind": "explicit_score_comparison"}],
            }
        )
        return trace

    selected_ranges = [
        list(item)
        for item in (
            _event_ranges_of_kind(event, {"replacement", "selected_candidate"})
        )
        if int(item[0]) == start and int(item[1]) == end
    ]
    if selected_ranges and not exact_end_boundary:
        trace.update(
            {
                "counterfactual_reason": "candidate_selected_then_overwritten",
                "confidence": "high",
                "evidence": [
                    {
                        "kind": "replacement_or_selected_range_exact_manual_range_but_final_end_missing",
                        "replacement_ranges": selected_ranges,
                        "target_end": end,
                    }
                ],
            }
        )
        return trace

    frozen_keys = (
        "source_stage_frozen",
        "source_stage_frozen_before_solver",
        "frozen_before_solver",
        "stage_frozen",
        "frozen_boundary",
        "frozen",
    )
    if any(event.get(key) is True for key in frozen_keys) or str(event.get("status") or "").lower() == "frozen":
        trace.update(
            {
                "counterfactual_reason": "source_stage_frozen_before_solver",
                "confidence": "high",
                "evidence": [{"kind": "explicit_frozen_stage_marker"}],
            }
        )
        return trace
    trace["status"] = "insufficient"
    trace["evidence"] = [{"kind": "event_fields_do_not_prove_a_supported_reason"}]
    return trace


def _structure_facts(
    manual_rows: Sequence[Mapping[str, Any]],
    source_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    # Keep the import local so this standalone reporting script remains cheap
    # to inspect, while using the same detector and hard predicate as L0.
    import sys

    src = ROOT / "delivery" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from chan_recursive_engine.pipeline.l0_movement_classifier import (  # noqa: PLC0415
        _detect_fixed_overlap_centers_in_rows,
        _center_member_rows,
        _legal_simple_walk_candidate,
        _seg_high,
        _seg_low,
        _walk_structure_violations,
    )

    by_idx = {int(row["idx"]): dict(row) for row in source_rows}

    def _role_indices(center: Mapping[str, Any], *fields: str) -> set[int]:
        values: set[int] = set()
        for field in fields:
            raw = center.get(field)
            if isinstance(raw, (list, tuple, set)):
                for value in raw:
                    try:
                        values.add(int(value))
                    except (TypeError, ValueError):
                        continue
            elif raw is not None:
                try:
                    values.add(int(raw))
                except (TypeError, ValueError):
                    continue
        return values

    def _center_role_facts(
        centers: Sequence[Mapping[str, Any]],
        *,
        start: int,
        end: int,
    ) -> tuple[list[dict[str, Any]], bool, str]:
        """Materialize detector center roles for a manual candidate.

        The detector's fixed center is a three-segment core.  When the
        detector does not publish an explicit core list, the first three
        effective members are therefore the only role split this diagnostic
        can derive without inventing a new production rule.  Connector and
        leave roles are derived only from the gaps between ordered centers;
        they are never included in the member-only envelope.
        """
        ordered = sorted(
            (dict(center) for center in centers),
            key=lambda center: (
                int(center.get("start_seg_idx", center.get("start_pos", 0))),
                int(center.get("center_id", 0)),
            ),
        )
        if not ordered:
            return [], True, "fixed_overlap_detector_no_centers"

        role_rows: list[dict[str, Any]] = []
        explicit_connector = any(
            "connector_global_indices" in center
            or "connector_segment_indices" in center
            for center in ordered
        )
        explicit_leave = any(
            "leave_global_indices" in center
            or "leave_segment_indices" in center
            or "leave_seg_idx" in center
            for center in ordered
        )
        for center in ordered:
            try:
                effective = sorted(
                    {
                        int(row["idx"])
                        for row in _center_member_rows(center, by_idx)
                        if start <= int(row["idx"]) <= end
                    }
                )
            except (KeyError, TypeError, ValueError):
                return [], False, "center_member_fields_unavailable"
            raw_core = _role_indices(center, "core_segment_indices")
            if raw_core:
                core = [idx for idx in effective if idx in raw_core]
                role_source = "explicit_core_segment_indices"
            else:
                # Every detector center starts with a fixed three-segment
                # overlap core; later effective members are extensions.
                core = effective[:3]
                role_source = "fixed_three_segment_core_prefix"
            extension = [idx for idx in effective if idx not in set(core)]
            role_rows.append(
                {
                    "center_id": int(center.get("center_id", len(role_rows))),
                    "member_global_indices": core,
                    "extension_global_indices": extension,
                    "effective_member_global_indices": effective,
                    "connector_global_indices": sorted(
                        _role_indices(
                            center,
                            "connector_global_indices",
                            "connector_segment_indices",
                        ).intersection(range(start, end + 1))
                    ),
                    "leave_global_indices": sorted(
                        _role_indices(
                            center,
                            "leave_global_indices",
                            "leave_segment_indices",
                            "leave_seg_idx",
                        ).intersection(range(start, end + 1))
                    ),
                    "role_source": role_source,
                    "detector_start_seg_idx": center.get("start_seg_idx"),
                    "detector_end_seg_idx": center.get("end_seg_idx"),
                    "detector_segment_count": int(
                        center.get("segment_count") or len(effective)
                    ),
                }
            )

        all_members = {
            int(index)
            for center in role_rows
            for index in center["effective_member_global_indices"]
        }
        if not explicit_leave:
            for position, role in enumerate(role_rows):
                center_end = max(
                    role["effective_member_global_indices"],
                    default=int(role.get("detector_end_seg_idx") or start - 1),
                )
                next_start = (
                    min(role_rows[position + 1]["member_global_indices"])
                    if position + 1 < len(role_rows)
                    and role_rows[position + 1]["member_global_indices"]
                    else end + 1
                )
                for index in range(center_end + 1, min(next_start, end + 1)):
                    if index not in all_members:
                        role["leave_global_indices"] = [int(index)]
                        break
        all_leaves = {
            int(index)
            for center in role_rows
            for index in center["leave_global_indices"]
        }
        if not explicit_connector:
            for position in range(len(role_rows) - 1):
                left = role_rows[position]
                right = role_rows[position + 1]
                left_end = max(
                    left["effective_member_global_indices"],
                    default=start - 1,
                )
                right_start = min(
                    right["effective_member_global_indices"],
                    default=end + 1,
                )
                left["connector_global_indices"] = [
                    int(index)
                    for index in range(left_end + 1, right_start)
                    if start <= index <= end
                    and index not in all_members
                    and index not in all_leaves
                ]

        for role in role_rows:
            member_indices = [
                int(index)
                for index in role["effective_member_global_indices"]
                if int(index) not in set(role["connector_global_indices"])
                and int(index) not in set(role["leave_global_indices"])
                and int(index) in by_idx
            ]
            member_rows = [by_idx[index] for index in member_indices]
            if member_rows:
                dd = min(float(_seg_low(row)) for row in member_rows)
                gg = max(float(_seg_high(row)) for row in member_rows)
                member_dd_gg: dict[str, float] | None = {
                    "dd": float(dd),
                    "gg": float(gg),
                }
            else:
                member_dd_gg = None
            role["member_only_dd_gg"] = member_dd_gg
            role["member_count"] = len(role["member_global_indices"])
            role["extension_count"] = len(role["extension_global_indices"])
            role["effective_member_count"] = len(member_indices)
            role["connector_count"] = len(role["connector_global_indices"])
            role["leave_count"] = len(role["leave_global_indices"])
            role["effective_member_global_indices"] = member_indices
        return role_rows, True, "detector_fixed_overlap_roles"

    result: list[dict[str, Any]] = []
    for row in manual_rows:
        start, end = int(row["start"]), int(row["end"])
        indices = list(range(start, end + 1))
        scoped_rows = [by_idx[index] for index in indices]
        centers = _detect_fixed_overlap_centers_in_rows(
            scoped_rows,
            honor_connectors=True,
        )
        violations = [
            str(value)
            for value in _walk_structure_violations(
                indices,
                by_idx,
                source_centers=centers,
            )
        ]
        continuous = [int(item["idx"]) for item in scoped_rows] == indices
        odd = int(row["length"]) % 2 == 1
        legal_simple_candidate: bool | None = None
        legal_simple_candidate_available = False
        legal_simple_candidate_unavailable_reason = ""
        if continuous:
            try:
                legal_simple_candidate = (
                    _legal_simple_walk_candidate(
                        {"center_id": -1},
                        indices,
                        by_idx,
                        0,
                        int(row["length"]),
                    )
                    is not None
                )
                legal_simple_candidate_available = True
            except (KeyError, TypeError, ValueError, IndexError) as exc:
                legal_simple_candidate_unavailable_reason = (
                    f"production_candidate_error:{type(exc).__name__}"
                )
        else:
            legal_simple_candidate_unavailable_reason = "candidate_source_rows_not_contiguous"
        role_rows, role_facts_available, role_facts_source = _center_role_facts(
            centers,
            start=start,
            end=end,
        )
        if role_facts_available:
            role_counts = {
                "member": int(
                    sum(int(center["member_count"]) for center in role_rows)
                ),
                "extension": int(
                    sum(int(center["extension_count"]) for center in role_rows)
                ),
                "connector": int(
                    sum(int(center["connector_count"]) for center in role_rows)
                ),
                "leave": int(
                    sum(int(center["leave_count"]) for center in role_rows)
                ),
            }
            member_only_dd_gg = [
                {
                    "center_id": int(center["center_id"]),
                    **dict(center["member_only_dd_gg"] or {}),
                }
                for center in role_rows
                if center.get("member_only_dd_gg") is not None
            ]
        else:
            role_counts = None
            member_only_dd_gg = None
        result.append(
            {
                **dict(row),
                "candidate_continuous": bool(continuous),
                "candidate_odd": bool(odd),
                "candidate_length": int(row["length"]),
                "legal_simple_candidate": legal_simple_candidate,
                "legal_simple_candidate_available": bool(
                    legal_simple_candidate_available
                ),
                "legal_simple_candidate_unavailable_reason": str(
                    legal_simple_candidate_unavailable_reason
                ),
                "hard_structure_compatible": not bool(violations),
                "structure_violations": violations,
                "walk_structure_violations": list(violations),
                "center_count": len(centers),
                "center_lengths": [
                    int(center.get("segment_count") or 0) for center in centers
                ],
                "center_role_facts_available": bool(role_facts_available),
                "center_role_facts_source": str(role_facts_source),
                "center_role_counts": role_counts,
                "center_member_counts": (
                    [int(center["member_count"]) for center in role_rows]
                    if role_facts_available
                    else None
                ),
                "center_extension_counts": (
                    [int(center["extension_count"]) for center in role_rows]
                    if role_facts_available
                    else None
                ),
                "center_connector_counts": (
                    [int(center["connector_count"]) for center in role_rows]
                    if role_facts_available
                    else None
                ),
                "center_leave_counts": (
                    [int(center["leave_count"]) for center in role_rows]
                    if role_facts_available
                    else None
                ),
                "center_role_details": role_rows if role_facts_available else None,
                "member_only_dd_gg": member_only_dd_gg,
            }
        )
    return result


def _nearest_distance(value: int, candidates: Iterable[int]) -> int | None:
    values = [int(candidate) for candidate in candidates]
    return min((abs(int(value) - candidate) for candidate in values), default=None)


def _ordered_boundary_matches(
    gold_ends: Sequence[int],
    algorithm_ends: Sequence[int],
) -> tuple[tuple[int, int, int], ...]:
    """Match boundaries monotonically, once each, with an explicit objective."""
    gold = tuple(int(value) for value in gold_ends)
    algorithm = tuple(sorted({int(value) for value in algorithm_ends}))
    rows = len(gold)
    columns = len(algorithm)
    Plan = tuple[int, int, int, tuple[tuple[int, int, int], ...]]

    def better(left: Plan, right: Plan | None) -> bool:
        if right is None:
            return True
        if left[:3] != right[:3]:
            return left[:3] > right[:3]
        # Stable deterministic tie-breaker: prefer the earliest ordered pair
        # sequence after the three acceptance metrics are equal.
        return left[3] < right[3]

    table: list[list[Plan | None]] = [
        [None for _ in range(columns + 1)] for _ in range(rows + 1)
    ]
    for row in range(rows + 1):
        table[row][0] = (0, 0, 0, ())
    for column in range(columns + 1):
        table[0][column] = (0, 0, 0, ())

    for row in range(1, rows + 1):
        for column in range(1, columns + 1):
            best: Plan | None = None
            for candidate in (table[row - 1][column], table[row][column - 1]):
                if candidate is not None and better(candidate, best):
                    best = candidate
            distance = abs(gold[row - 1] - algorithm[column - 1])
            previous = table[row - 1][column - 1]
            if distance <= 2 and previous is not None:
                matched: Plan = (
                    previous[0] + int(distance == 0),
                    previous[1] + 1,
                    previous[2] - distance,
                    previous[3] + ((row - 1, column - 1, distance),),
                )
                if better(matched, best):
                    best = matched
            table[row][column] = best

    result = table[rows][columns]
    return () if result is None else result[3]


def _partition_for_scope(
    rows: Sequence[Mapping[str, Any]],
    *,
    start: int,
    end: int,
    include_cross_domain_start: bool = False,
) -> list[dict[str, Any]]:
    if include_cross_domain_start:
        return [
            dict(row)
            for row in rows
            if (
                int(row["end"]) == int(start) - 1
                or int(row["end"]) >= start
            )
            and int(row["end"]) <= end
        ]
    return [
        dict(row)
        for row in rows
        if int(row["start"]) >= start and int(row["end"]) <= end
    ]


def _algorithm_unit_provenance(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return boundary evidence while preserving only fields actually supplied."""
    result = {
        "algorithm_unit_id": int(row.get("algorithm_unit_id", -1)),
        "start": int(row["start"]),
        "end": int(row["end"]),
        "length": int(row.get("length") or int(row["end"]) - int(row["start"]) + 1),
    }
    result.update(_copy_present_provenance(row))
    return result


def _boundary_provenance(
    boundary_end: int,
    algorithm_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Describe the units ending at one end-boundary of a manual walk."""
    units = [
        _algorithm_unit_provenance(row)
        for row in algorithm_rows
        if int(row["end"]) == int(boundary_end)
    ]
    return {
        "boundary_end": int(boundary_end),
        "available": bool(units),
        "unit_count": int(len(units)),
        "units": units,
        "boundary_semantics": "algorithm_unit_end_index",
    }


def _unavailable_boundary_provenance(
    *,
    boundary_end: int | None,
    selection: str,
) -> dict[str, Any]:
    return {
        "boundary_end": None if boundary_end is None else int(boundary_end),
        "available": False,
        "unit_count": 0,
        "units": [],
        "boundary_semantics": "algorithm_unit_end_index",
        "selection": str(selection),
    }


def _classify_error_family(
    *,
    full_range_exact: bool,
    exact_start_boundary: bool,
    exact_end_boundary: bool,
    internal_algorithm_end_count: int,
    nearest_boundary_distance: int | None,
) -> str:
    """Assign one mutually-exclusive comparison family.

    A manual ``[start, end]`` walk has external end-boundaries ``start - 1``
    and ``end``.  An algorithm unit that crosses ``start`` has no exact left
    boundary and therefore cannot be called a pure internal over-split.
    """
    if full_range_exact and internal_algorithm_end_count == 0:
        return "full_exact"
    if (
        exact_start_boundary
        and exact_end_boundary
        and internal_algorithm_end_count > 0
    ):
        return "pure_oversplit"
    if (
        exact_start_boundary
        and exact_end_boundary
        and not full_range_exact
        and internal_algorithm_end_count == 0
    ):
        return "exact_boundaries_nonwalk_gap"
    if exact_end_boundary and not exact_start_boundary:
        return "exact_end_start_misaligned"
    if nearest_boundary_distance is None:
        return "far_missing"
    if nearest_boundary_distance in {1, 2}:
        return "boundary_shift" if exact_start_boundary else "start_boundary_missing"
    if not exact_start_boundary:
        return "start_boundary_missing"
    return "far_missing"


def _compare_scope(
    manual_rows: Sequence[Mapping[str, Any]],
    algorithm_rows: Sequence[Mapping[str, Any]],
    *,
    scope_name: str,
    scope_start: int,
    scope_end: int,
    repair_events: Sequence[Mapping[str, Any]] = (),
    include_counterfactual_trace: bool = True,
) -> dict[str, Any]:
    """Compare one scope using local boundary facts for error families.

    Ordered matching remains available for aggregate legacy metrics, but it
    cannot let another manual boundary consume the only nearby algorithm end
    and thereby turn a locally near case into ``far_missing``.
    """
    gold = _partition_for_scope(manual_rows, start=scope_start, end=scope_end)
    # Keep the original scope-bounded collection for aggregate/legacy
    # metrics.  Diagnostics need a small right-hand look-ahead so a walk
    # ending at scope_end+1/+2 remains visible when it is local evidence for
    # the last manual candidate in a shorter scope.  Both collections keep
    # the walk ending at scope_start-1 as the external left boundary.
    scope_algorithm = _partition_for_scope(
        algorithm_rows,
        start=scope_start,
        end=scope_end,
        include_cross_domain_start=True,
    )
    local_algorithm = _partition_for_scope(
        algorithm_rows,
        start=scope_start,
        end=int(scope_end) + 2,
        include_cross_domain_start=True,
    )
    scope_algorithm_ends = sorted({int(row["end"]) for row in scope_algorithm})
    scope_algorithm_ranges = {
        (int(row["start"]), int(row["end"])) for row in scope_algorithm
    }
    local_algorithm_ends = sorted({int(row["end"]) for row in local_algorithm})
    effective_repair_events = [
        dict(event) for event in (repair_events or ()) if isinstance(event, Mapping)
    ]
    gold_compatible = [row for row in gold if bool(row.get("hard_structure_compatible"))]
    gold_ends = [int(row["end"]) for row in gold_compatible]
    matches = _ordered_boundary_matches(gold_ends, scope_algorithm_ends)
    matched_by_gold = {
        int(gold_position): (
            int(scope_algorithm_ends[algorithm_position]),
            int(distance),
        )
        for gold_position, algorithm_position, distance in matches
    }

    records: list[dict[str, Any]] = []
    category_counts = Counter()
    error_family_counts = Counter()
    length_counts = Counter()
    source_layers = Counter()
    for gold_position, row in enumerate(gold_compatible):
        start, end = int(row["start"]), int(row["end"])
        gold_range = (start, end)
        full_range_exact = gold_range in scope_algorithm_ranges
        nearest_boundary_distance = _nearest_distance(end, local_algorithm_ends)
        nearest_boundary_end = None
        if local_algorithm_ends:
            nearest_boundary_end = min(
                local_algorithm_ends,
                key=lambda candidate: (abs(end - candidate), candidate),
            )
        matched_boundary = matched_by_gold.get(gold_position)
        matched_algorithm_end = None if matched_boundary is None else matched_boundary[0]
        matched_distance = None if matched_boundary is None else matched_boundary[1]
        local_matches = _ordered_boundary_matches((end,), local_algorithm_ends)
        local_matched_boundary = local_matches[0] if local_matches else None
        local_matched_algorithm_end = (
            None
            if local_matched_boundary is None
            else int(local_algorithm_ends[local_matched_boundary[1]])
        )
        local_matched_distance = (
            None
            if local_matched_boundary is None
            else int(local_matched_boundary[2])
        )
        if matched_distance == 0:
            category = "exact"
        elif matched_distance == 1:
            category = "plus_minus_1"
        elif matched_distance == 2:
            category = "plus_minus_2"
        else:
            category = "other"
        # ``start - 1`` is the external left boundary of a manual walk.  An
        # algorithm end at ``start`` is therefore the first internal cut and
        # must be counted when diagnosing an over-split.
        internal_algorithm_ends = [
            value for value in local_algorithm_ends if start <= value < end
        ]
        missing_cut = end not in local_algorithm_ends
        start_boundary_end = int(start) - 1
        exact_start_boundary = start_boundary_end in local_algorithm_ends
        exact_end_boundary = end in local_algorithm_ends
        overlapping_algorithm = [
            dict(candidate)
            for candidate in local_algorithm
            if max(start, int(candidate["start"])) <= min(end, int(candidate["end"]))
        ]
        crossing_start_algorithm = [
            dict(candidate)
            for candidate in local_algorithm
            if int(candidate["start"]) < start <= int(candidate["end"])
        ]
        exact_end_candidates = [
            candidate
            for candidate in overlapping_algorithm
            if int(candidate["end"]) == end
        ]
        for candidate in exact_end_candidates:
            if candidate.get("source_layer") is not None:
                source_layers[str(candidate["source_layer"])] += 1
        error_family = _classify_error_family(
            full_range_exact=bool(full_range_exact),
            exact_start_boundary=bool(exact_start_boundary),
            exact_end_boundary=bool(exact_end_boundary),
            internal_algorithm_end_count=len(internal_algorithm_ends),
            nearest_boundary_distance=nearest_boundary_distance,
        )
        counterfactual_trace = (
            _counterfactual_trace(
                row,
                full_range_exact=bool(full_range_exact),
                exact_end_boundary=bool(exact_end_boundary),
                events=effective_repair_events,
                local_algorithm=local_algorithm,
                nearest_boundary_end=nearest_boundary_end,
                local_matched_algorithm_end=local_matched_algorithm_end,
            )
            if include_counterfactual_trace
            else {
                "status": "disabled",
                "counterfactual_reason": None,
                "confidence": "not_available",
                "ambiguous": False,
                "event_match_count": 0,
                "matched_events": [],
            }
        )
        boundary_provenance = {
            "left": _boundary_provenance(start_boundary_end, local_algorithm),
            "right": _boundary_provenance(end, local_algorithm),
            "internal": [
                _boundary_provenance(value, local_algorithm)
                for value in internal_algorithm_ends
            ],
        }
        nearest_right_boundary_provenance = (
            _boundary_provenance(nearest_boundary_end, local_algorithm)
            if nearest_boundary_end is not None
            else _unavailable_boundary_provenance(
                boundary_end=None,
                selection="nearest_local_algorithm_end",
            )
        )
        nearest_right_boundary_provenance["selection"] = (
            "nearest_local_algorithm_end"
        )
        matched_right_boundary_provenance = (
            _boundary_provenance(local_matched_algorithm_end, local_algorithm)
            if local_matched_algorithm_end is not None
            else _unavailable_boundary_provenance(
                boundary_end=None,
                selection="ordered_local_match",
            )
        )
        matched_right_boundary_provenance.update(
            {
                "selection": "ordered_local_match",
                "matched_distance": local_matched_distance,
            }
        )
        record = {
            **dict(row),
            "scope": scope_name,
            "boundary_category": category,
            "error_family": error_family,
            "matched_algorithm_end": matched_algorithm_end,
            "matched_boundary_distance": matched_distance,
            "local_matched_algorithm_end": local_matched_algorithm_end,
            "local_matched_boundary_distance": local_matched_distance,
            "nearest_nonexclusive_algorithm_end": nearest_boundary_end,
            "nearest_nonexclusive_algorithm_end_distance": nearest_boundary_distance,
            "full_range_exact": full_range_exact,
            "multi_cut": bool(internal_algorithm_ends),
            "internal_algorithm_end_count": len(internal_algorithm_ends),
            "missing_cut": missing_cut,
            "start_boundary_end": start_boundary_end,
            "exact_start_boundary": bool(exact_start_boundary),
            "exact_end_boundary": bool(exact_end_boundary),
            "algorithm_units_crossing_manual_start": [
                [int(candidate["start"]), int(candidate["end"])]
                for candidate in crossing_start_algorithm
            ],
            "algorithm_unit_crosses_manual_start": bool(crossing_start_algorithm),
            "boundary_provenance": boundary_provenance,
            # Convenient aliases for consumers that only need the two
            # external boundaries; the nested object remains authoritative.
            "left_boundary_provenance": boundary_provenance["left"],
            "right_boundary_provenance": boundary_provenance["right"],
            "nearest_right_boundary_provenance": nearest_right_boundary_provenance,
            "matched_right_boundary_provenance": matched_right_boundary_provenance,
            "crossing_start_unit_provenance": [
                _algorithm_unit_provenance(candidate)
                for candidate in crossing_start_algorithm
            ],
            "counterfactual_trace": counterfactual_trace,
            "algorithm_ranges_overlapping": [
                [int(candidate["start"]), int(candidate["end"])]
                for candidate in overlapping_algorithm
            ],
            "algorithm_source_layers_at_exact_end": sorted(
                {
                    str(candidate["source_layer"])
                    for candidate in exact_end_candidates
                    if candidate.get("source_layer") is not None
                }
            ),
        }
        records.append(record)
        category_counts[category] += 1
        error_family_counts[error_family] += 1
        length_counts[int(row["length"])] += 1

    compatible_end_set = {int(row["end"]) for row in gold_compatible}
    all_algorithm_ends = set(scope_algorithm_ends)
    return {
        "scope": scope_name,
        "range": [int(scope_start), int(scope_end)],
        "manual_hard_compatible_count": len(gold_compatible),
        "manual_hard_conflict_count": sum(1 for row in gold if not row.get("hard_structure_compatible")),
        "algorithm_walk_count": len(scope_algorithm),
        "local_diagnostic_algorithm_walk_count": len(local_algorithm),
        "local_diagnostic_right_limit": int(scope_end) + 2,
        "counterfactual_trace_enabled": bool(include_counterfactual_trace),
        "repair_event_count": len(effective_repair_events),
        "exact_boundary_count": int(category_counts["exact"]),
        "plus_minus_1_boundary_count": int(category_counts["plus_minus_1"]),
        "plus_minus_2_boundary_count": int(category_counts["plus_minus_2"]),
        "other_boundary_count": int(category_counts["other"]),
        "error_family_counts": {
            str(key): int(value)
            for key, value in sorted(error_family_counts.items())
        },
        "within_plus_minus_2_count": int(
            category_counts["exact"]
            + category_counts["plus_minus_1"]
            + category_counts["plus_minus_2"]
        ),
        "full_range_exact_count": int(sum(1 for row in records if row["full_range_exact"])),
        "multi_cut_count": int(sum(1 for row in records if row["multi_cut"])),
        "missing_cut_count": int(sum(1 for row in records if row["missing_cut"])),
        "algorithm_extra_boundary_count": int(len(all_algorithm_ends - compatible_end_set)),
        "gold_boundary_count": len(compatible_end_set),
        "algorithm_boundary_count": len(all_algorithm_ends),
        "boundary_matching_method": BOUNDARY_MATCHING_METHOD,
        "nearest_metrics_role": NEAREST_METRICS_ROLE,
        "error_family_rules": dict(ERROR_FAMILY_RULES),
        "ordered_boundary_match_count": len(matches),
        "ordered_boundary_exact_count": sum(1 for _, _, distance in matches if distance == 0),
        "ordered_boundary_total_distance": sum(distance for _, _, distance in matches),
        "ordered_boundary_match_objective": [
            "maximize exact matches",
            "maximize total matches within +/-2",
            "minimize total matched distance",
            "lexicographically earliest pair sequence",
        ],
        "gold_lengths": {str(key): int(value) for key, value in sorted(length_counts.items())},
        "exact_end_source_layers": dict(sorted(source_layers.items())),
        "records": records,
    }


def analyze(
    manual_payload: Mapping[str, Any],
    html_payload: Mapping[str, Any],
    *,
    manual_path: Path = DEFAULT_MANUAL,
    html_path: Path = DEFAULT_HTML,
    domain_start: int = DEFAULT_DOMAIN[0],
    domain_end: int = DEFAULT_DOMAIN[1],
    train_end: int = DEFAULT_TRAIN_END,
    holdout_start: int = DEFAULT_HOLDOUT_START,
    train_start: int | None = None,
    low_confidence_ranges: Sequence[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    if low_confidence_ranges is None:
        # The first manual export has a documented low-confidence mask.  A
        # later export must not inherit that mask merely because it uses this
        # diagnostic script.
        use_default_mask = Path(manual_path).resolve() == DEFAULT_MANUAL.resolve()
        effective_low_confidence_ranges: Sequence[tuple[int, int]] = (
            LOW_CONFIDENCE_RANGES if use_default_mask else ()
        )
    else:
        effective_low_confidence_ranges = low_confidence_ranges
    manual_rows, manual_counts = _manual_rows(
        manual_payload,
        domain_start=domain_start,
        domain_end=domain_end,
        low_confidence_ranges=effective_low_confidence_ranges,
    )
    source_rows = _source_rows(
        html_payload,
        domain_start=domain_start,
        domain_end=domain_end,
    )
    structured_manual_rows = _structure_facts(manual_rows, source_rows)
    algorithm_rows = _algorithm_rows(
        html_payload,
        domain_start=domain_start,
        domain_end=domain_end,
    )
    repair_events = _repair_events_from_payload(html_payload)
    effective_train_start = domain_start if train_start is None else int(train_start)
    scopes = {
        "all": (domain_start, domain_end),
        "train": (effective_train_start, train_end),
        "holdout": (holdout_start, domain_end),
    }
    comparisons = {
        name: _compare_scope(
            structured_manual_rows,
            algorithm_rows,
            scope_name=name,
            scope_start=start,
            scope_end=end,
            repair_events=repair_events,
        )
        for name, (start, end) in scopes.items()
    }
    conflict_counts = Counter(
        issue
        for row in structured_manual_rows
        for issue in row.get("structure_violations") or []
    )
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "source": {
            "manual_path": str(manual_path),
            "html_path": str(html_path),
            "manual_schema_version": manual_payload.get("schema_version"),
            "html_schema_version": html_payload.get("schema_version"),
            "domain": [int(domain_start), int(domain_end)],
            "train": [int(effective_train_start), int(train_end)],
            "holdout": [int(holdout_start), int(domain_end)],
            "boundary_matching_method": BOUNDARY_MATCHING_METHOD,
            "nearest_metrics_role": NEAREST_METRICS_ROLE,
            "counterfactual_reason_rules": dict(COUNTERFACTUAL_REASON_RULES),
        },
        "metrics": {
            "boundary_matching_method": BOUNDARY_MATCHING_METHOD,
            "nearest_metrics_role": NEAREST_METRICS_ROLE,
            "error_family_rules": dict(ERROR_FAMILY_RULES),
            "counterfactual_reason_rules": dict(COUNTERFACTUAL_REASON_RULES),
        },
        "low_confidence_ranges": [list(item) for item in effective_low_confidence_ranges],
        "manual_input_counts": manual_counts,
        "manual_summary": {
            "effective_rows": len(structured_manual_rows),
            "hard_structure_compatible_rows": sum(
                1 for row in structured_manual_rows if row["hard_structure_compatible"]
            ),
            "hard_structure_conflict_rows": sum(
                1 for row in structured_manual_rows if not row["hard_structure_compatible"]
            ),
            "hard_structure_conflict_issues": dict(sorted(conflict_counts.items())),
        },
        "algorithm_summary": {
            "walk_count": len(algorithm_rows),
            "repair_event_count": len(repair_events),
            "source_layers": dict(
                sorted(
                    Counter(
                        str(row["source_layer"])
                        for row in algorithm_rows
                        if row.get("source_layer") not in (None, "")
                    ).items()
                )
            ),
            "lengths": dict(
                sorted(Counter(int(row["length"]) for row in algorithm_rows).items())
            ),
            "statuses": dict(
                sorted(Counter(str(row.get("status") or "") for row in algorithm_rows).items())
            ),
        },
        "comparisons": comparisons,
        "manual_ranges": structured_manual_rows,
        "algorithm_ranges": algorithm_rows,
        "repair_events": [dict(event) for event in repair_events],
    }


def _print_summary(report: Mapping[str, Any]) -> None:
    print("L0 manual gold comparison")
    print(f"domain={report['source']['domain']} train={report['source']['train']} holdout={report['source']['holdout']}")
    print(
        "manual="
        f"{report['manual_summary']['effective_rows']} "
        f"hard_compatible={report['manual_summary']['hard_structure_compatible_rows']} "
        f"hard_conflict={report['manual_summary']['hard_structure_conflict_rows']}"
    )
    for name, comparison in (report.get("comparisons") or {}).items():
        print(
            f"{name}: gold={comparison['manual_hard_compatible_count']} "
            f"algo={comparison['algorithm_walk_count']} "
            f"exact={comparison['exact_boundary_count']} "
            f"±1={comparison['plus_minus_1_boundary_count']} "
            f"±2={comparison['plus_minus_2_boundary_count']} "
            f"full_range={comparison['full_range_exact_count']} "
            f"multi_cut={comparison['multi_cut_count']} "
            f"missing_cut={comparison['missing_cut_count']} "
            f"algo_extra_boundaries={comparison['algorithm_extra_boundary_count']}"
        )
        print(
            f"{name}_error_families="
            + json.dumps(
                comparison.get("error_family_counts") or {},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    print("source_layer_exact_end=" + json.dumps(report["comparisons"]["all"]["exact_end_source_layers"], ensure_ascii=False, sort_keys=True))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manual", type=Path, default=DEFAULT_MANUAL)
    parser.add_argument("--html", type=Path, default=DEFAULT_HTML)
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--domain-start", type=int, default=DEFAULT_DOMAIN[0])
    parser.add_argument("--domain-end", type=int, default=DEFAULT_DOMAIN[1])
    parser.add_argument("--train-end", type=int, default=DEFAULT_TRAIN_END)
    parser.add_argument("--train-start", type=int)
    parser.add_argument("--holdout-start", type=int, default=DEFAULT_HOLDOUT_START)
    parser.add_argument(
        "--no-low-confidence-exclusions",
        action="store_true",
        help="do not apply the first-gold low-confidence ranges to another manual export",
    )
    args = parser.parse_args()
    if args.no_low_confidence_exclusions:
        low_confidence_ranges: Sequence[tuple[int, int]] = ()
    elif args.manual.resolve() == DEFAULT_MANUAL.resolve():
        low_confidence_ranges = LOW_CONFIDENCE_RANGES
    else:
        low_confidence_ranges = ()
    report = analyze(
        _load_json(args.manual),
        load_html_payload(args.html),
        manual_path=args.manual,
        html_path=args.html,
        domain_start=args.domain_start,
        domain_end=args.domain_end,
        train_end=args.train_end,
        holdout_start=args.holdout_start,
        train_start=args.train_start,
        low_confidence_ranges=low_confidence_ranges,
    )
    _print_summary(report)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"json_out={args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
