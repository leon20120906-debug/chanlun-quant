"""Audit the offline L0 center-conflict review outcomes.

The review JSON is an annotation artifact, not classifier input.  This module
joins it to the immutable mechanical HTML snapshot named by the source hash,
reports the current mechanical retention/boundary evidence, and exposes a
non-enforcing gold gate for later production candidates.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DEFAULT_REVIEW = ROOT / "rengong" / "xauusd_l0_center_conflict_manual_review.json"
DEFAULT_MANUAL_SOURCE = ROOT / "rengong" / "xauusd_l0_manual_partition_1500 (2).json"
DEFAULT_ANNOTATION_SOURCE_HTML = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd2400_L0_to_L1_partition_20260829_after_connector.html"
)
# Kept as an annotation-only compatibility alias.  Candidate files must use
# the explicit candidate_html_path/candidate_html_payload parameters below.
DEFAULT_HTML = DEFAULT_ANNOTATION_SOURCE_HTML
DEFAULT_CLEAN_GOLD = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "l0_manual_gold_1500_rollback_baseline.json"
)
REVIEW_SCHEMA = "chan_l0_center_conflict_manual_review_v1"
HTML_SCHEMA = "l0_l1_walk_partition_review_v1"
CLEAN_GOLD_SCHEMA = "l0_manual_gold_partition_comparison_v2"
DOMAIN = (4229, 5717)
CONTEXT_RADIUS = 4
ALLOWED_CHOICES = frozenset({None, "A", "B", "C", "D"})
BOUNDARY_MATCHING_METHOD = (
    "ordered_exclusive_exact_first_then_within_2_then_min_distance"
)
NEAREST_METRICS_ROLE = "nonexclusive_diagnostic_only"
EXPECTED_REVIEW_CASE_COUNT = 62
# Frozen manifest for this signed annotation snapshot.  Candidate validation
# must not rerun the production detector, whose output may legitimately drift.
ANNOTATION_REVIEW_SHA256 = (
    "366f16f2b0bac4365d9d31339268374cd4ba82c50191e19d1fd40a43ff0b1dd6"
)
ANNOTATION_IMMUTABLE_MANIFEST_SHA256 = (
    "3f8e00fe43bafecbdb641742aee74567fc5ec142c1175e7225671821c8a987ab"
)
GATE_TARGETS = {
    "A_full_range_exact": {"minimum": 43},
    "B_plus_C_old_full_range_not_retained": {"minimum_fraction": 1.0},
    "C_revised_boundary_complete": {"minimum_fraction": 1.0},
    "clean_gold_exact": {"minimum": 118},
    "clean_gold_within_plus_minus_2": {"minimum": 174},
    "clean_gold_full_range_exact": {"minimum": 96},
}


def _is_strict_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_payload_matches_path(
    payload: Mapping[str, Any],
    path: Path,
    *,
    label: str,
) -> str:
    """Bind an in-memory payload to the exact on-disk artifact it names."""

    path = Path(path)
    if not path.exists():
        raise ValueError(f"{label} not found: {path}")
    parsed = _load_json(path) if path.suffix.lower() == ".json" else load_html_payload(path)
    if dict(payload) != parsed:
        raise ValueError(f"{label} payload does not match path bytes: {path}")
    return _sha256(path)


def _payload_domain(payload: Mapping[str, Any]) -> list[int]:
    """Return the immutable global segment domain emitted by an HTML payload."""

    source = payload.get("source")
    if not isinstance(source, Mapping):
        raise ValueError("mechanical HTML source缺失")
    top_domain = payload.get("domain")
    source_domain = source.get("global_idx_range")
    if top_domain is not None and source_domain is not None and top_domain != source_domain:
        raise ValueError("mechanical HTML domain字段不一致")
    raw_domain = top_domain if top_domain is not None else source_domain
    if (
        not isinstance(raw_domain, list)
        or len(raw_domain) != 2
        or not all(_is_strict_integer(value) for value in raw_domain)
        or raw_domain[0] > raw_domain[1]
    ):
        raise ValueError("mechanical HTML domain无效")
    return [int(raw_domain[0]), int(raw_domain[1])]


def _validate_html_binding(
    payload: Mapping[str, Any],
    path: Path,
    *,
    role: str,
) -> dict[str, Any]:
    """Validate schema/domain and prove payload bytes belong to ``path``."""

    if not isinstance(payload, Mapping):
        raise ValueError(f"{role} payload不是对象")
    path = Path(path)
    actual_sha256 = _assert_payload_matches_path(payload, path, label=role)
    if payload.get("schema_version") != HTML_SCHEMA:
        raise ValueError(f"{role} schema_version不匹配")
    if payload.get("symbol") != "XAUUSD" or payload.get("base_level") != "1M":
        raise ValueError(f"{role} symbol/base_level不匹配")
    domain = _payload_domain(payload)
    return {
        "role": role,
        "path": str(path),
        "sha256": actual_sha256,
        "schema_version": str(payload["schema_version"]),
        "symbol": str(payload["symbol"]),
        "base_level": str(payload["base_level"]),
        "domain": domain,
        "source": dict(payload.get("source") or {}),
        "payload_bound": True,
    }


def load_html_payload(path: Path = DEFAULT_ANNOTATION_SOURCE_HTML) -> dict[str, Any]:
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


def _immutable_center_view(center: Mapping[str, Any]) -> dict[str, Any]:
    """Match the generator's ``centerExport`` contract exactly."""

    return {
        "center_id": center.get("center_id"),
        "start_seg_idx": center.get("start_seg_idx"),
        "end_seg_idx": center.get("end_seg_idx"),
        "member_global_indices": list(center.get("member_global_indices") or []),
        "connector_global_indices": list(center.get("connector_global_indices") or []),
        "leave_global_indices": list(center.get("leave_global_indices") or []),
        "count": center.get("count"),
        "dd": center.get("dd"),
        "gg": center.get("gg"),
    }


def _immutable_case_view(case: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case.get("case_id"),
        "range": list(case.get("range") or []),
        "original_issues": [dict(value) for value in case.get("original_issues") or []],
        "centers": [
            _immutable_center_view(value)
            for value in case.get("centers") or []
            if isinstance(value, Mapping)
        ],
        "conflict_pairs": [
            dict(value)
            for value in case.get("conflict_pairs") or []
            if isinstance(value, Mapping)
        ],
    }


def _immutable_manifest_digest(cases: Iterable[Mapping[str, Any]]) -> str:
    manifest = [
        _immutable_case_view(case)
        for case in sorted(cases, key=lambda value: str(value.get("case_id")))
    ]
    encoded = json.dumps(
        manifest,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _canonical_review_cases() -> dict[str, dict[str, Any]]:
    """Load the frozen annotation manifest without rerunning production code."""

    payload = _load_json(DEFAULT_REVIEW)
    raw_cases = payload.get("cases")
    if not isinstance(raw_cases, list):
        raise ValueError("frozen annotation manifest cases缺失")
    if _immutable_manifest_digest(raw_cases) != ANNOTATION_IMMUTABLE_MANIFEST_SHA256:
        raise ValueError("frozen annotation immutable manifest不匹配")
    return {
        str(case["case_id"]): _immutable_case_view(case)
        for case in raw_cases
        if isinstance(case, Mapping)
    }


def validate_review_source(
    review: Mapping[str, Any],
    *,
    review_path: Path = DEFAULT_REVIEW,
    manual_source_path: Path = DEFAULT_MANUAL_SOURCE,
    annotation_source_html_path: Path = DEFAULT_ANNOTATION_SOURCE_HTML,
) -> dict[str, Any]:
    """Validate the exported review schema and both immutable source hashes."""

    review_path = Path(review_path)
    manual_source_path = Path(manual_source_path)
    annotation_source_html_path = Path(annotation_source_html_path)
    review_sha256 = _assert_payload_matches_path(
        review,
        review_path,
        label="review",
    )
    if review_sha256 != ANNOTATION_REVIEW_SHA256:
        raise ValueError("review bytes未匹配冻结annotation snapshot")
    if review.get("schema_version") != REVIEW_SCHEMA:
        raise ValueError("review schema_version不匹配")
    source = review.get("source")
    if not isinstance(source, Mapping):
        raise ValueError("review source缺失")
    expected_domain = list(DOMAIN)
    source_domain = source.get("domain")
    if (
        not isinstance(source_domain, list)
        or len(source_domain) != 2
        or not all(_is_strict_integer(value) for value in source_domain)
        or source_domain[0] != expected_domain[0]
        or source_domain[1] != expected_domain[1]
    ):
        raise ValueError(f"review source.domain不匹配: {source.get('domain')!r}")
    if source.get("symbol") != "XAUUSD" or source.get("base_level") != "1M":
        raise ValueError("review source symbol/base_level不匹配")
    if not manual_source_path.exists():
        raise ValueError(f"manual source not found: {manual_source_path}")
    if not annotation_source_html_path.exists():
        raise ValueError(
            f"annotation source HTML not found: {annotation_source_html_path}"
        )
    manual_sha256 = _sha256(manual_source_path)
    html_sha256 = _sha256(annotation_source_html_path)
    if source.get("manual_sha256") != manual_sha256:
        raise ValueError("review source.manual_sha256不匹配")
    if source.get("html_sha256") != html_sha256:
        raise ValueError("review source.html_sha256不匹配")
    fingerprint_material = b"".join(
        (
            manual_sha256.encode(),
            html_sha256.encode(),
            f"{DOMAIN[0]}:{DOMAIN[1]}:{CONTEXT_RADIUS}:center-conflict-v1".encode(),
        )
    )
    expected_fingerprint = hashlib.sha256(fingerprint_material).hexdigest()[:24]
    if source.get("fingerprint") != expected_fingerprint:
        raise ValueError("review source.fingerprint不匹配")

    progress = review.get("progress")
    cases = review.get("cases")
    if not isinstance(progress, Mapping) or not isinstance(cases, list):
        raise ValueError("review progress/cases缺失")
    canonical_cases = _canonical_review_cases()
    if len(cases) != EXPECTED_REVIEW_CASE_COUNT or len(canonical_cases) != EXPECTED_REVIEW_CASE_COUNT:
        raise ValueError("review必须包含规范的62例")
    if progress.get("total_cases") != len(cases):
        raise ValueError("review progress.total_cases不匹配")
    seen: set[str] = set()
    choice_counts: Counter[str] = Counter()
    for case in cases:
        if not isinstance(case, Mapping):
            raise ValueError("review cases包含非对象")
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not case_id or case_id in seen:
            raise ValueError("review case_id缺失或重复")
        seen.add(case_id)
        case_range = case.get("range")
        if (
            not isinstance(case_range, list)
            or len(case_range) != 2
            or not all(_is_strict_integer(value) for value in case_range)
            or not DOMAIN[0] <= case_range[0] <= case_range[1] <= DOMAIN[1]
        ):
            raise ValueError(f"review case {case_id} range无效")
        canonical = canonical_cases.get(case_id)
        if canonical is None:
            raise ValueError(f"review case_id不在规范62例中: {case_id}")
        if list(case_range) != canonical["range"]:
            raise ValueError(f"review case {case_id} range不是规范值")
        choice = case.get("choice")
        if choice not in ALLOWED_CHOICES:
            raise ValueError(f"review case {case_id} choice无效")
        choice_counts[str(choice) if choice is not None else "null"] += 1
        boundaries = case.get("revised_boundary_after_segment_indices")
        if not isinstance(boundaries, list) or not all(
            _is_strict_integer(value) for value in boundaries
        ):
            raise ValueError(f"review case {case_id} revised boundaries无效")
        context_start = max(DOMAIN[0], case_range[0] - CONTEXT_RADIUS)
        context_end = min(DOMAIN[1], case_range[1] + CONTEXT_RADIUS)
        if boundaries != sorted(set(boundaries)):
            raise ValueError(f"review case {case_id} revised boundaries未有序去重")
        if any(value < context_start or value > context_end for value in boundaries):
            raise ValueError(f"review case {case_id} revised boundaries超出context/domain")
        if not isinstance(case.get("centers"), list) or not isinstance(
            case.get("conflict_pairs"), list
        ):
            raise ValueError(f"review case {case_id} center/pair诊断缺失")
        immutable = _immutable_case_view(case)
        if immutable["original_issues"] != canonical["original_issues"]:
            raise ValueError(f"review case {case_id} original_issues被修改")
        if immutable["centers"] != canonical["centers"]:
            raise ValueError(f"review case {case_id} centers被修改")
        if immutable["conflict_pairs"] != canonical["conflict_pairs"]:
            raise ValueError(f"review case {case_id} conflict_pairs被修改")
    if seen != set(canonical_cases):
        raise ValueError("review case id/range集合不完整")
    reviewed = len(cases) - choice_counts["null"]
    if progress.get("reviewed_cases") != reviewed:
        raise ValueError("review progress.reviewed_cases不匹配")
    if progress.get("unreviewed_cases") != choice_counts["null"]:
        raise ValueError("review progress.unreviewed_cases不匹配")
    if progress.get("complete") != (choice_counts["null"] == 0):
        raise ValueError("review progress.complete不匹配")
    return {
        "review_path": str(review_path),
        "review_sha256": review_sha256,
        "review_schema_version": str(review.get("schema_version")),
        "immutable_manifest_sha256": ANNOTATION_IMMUTABLE_MANIFEST_SHA256,
        "manual_source_path": str(manual_source_path),
        "annotation_source_html_path": str(annotation_source_html_path),
        "manual_sha256": manual_sha256,
        "html_sha256": html_sha256,
        "fingerprint": expected_fingerprint,
        "domain": expected_domain,
        "case_count": len(cases),
        "choice_counts": dict(sorted(choice_counts.items())),
    }


def load_review_payload(path: Path = DEFAULT_REVIEW) -> dict[str, Any]:
    """Load and structurally validate the review JSON using default sources."""

    review = _load_json(path)
    validate_review_source(review, review_path=path)
    return review


def _ordered_boundary_matches(
    gold_ends: Sequence[int],
    mechanical_ends: Sequence[int],
    *,
    tolerance: int = 2,
) -> tuple[tuple[int, int, int], ...]:
    """One-to-one monotonic matching: exact, then within tolerance, then distance."""

    gold = tuple(int(value) for value in gold_ends)
    mechanical = tuple(sorted({int(value) for value in mechanical_ends}))
    plan_type = tuple[int, int, int, tuple[tuple[int, int, int], ...]]

    def better(left: plan_type, right: plan_type | None) -> bool:
        if right is None:
            return True
        if left[:3] != right[:3]:
            return left[:3] > right[:3]
        return left[3] < right[3]

    table: list[list[plan_type | None]] = [
        [None for _ in range(len(mechanical) + 1)] for _ in range(len(gold) + 1)
    ]
    for row in range(len(gold) + 1):
        table[row][0] = (0, 0, 0, ())
    for column in range(len(mechanical) + 1):
        table[0][column] = (0, 0, 0, ())
    for row in range(1, len(gold) + 1):
        for column in range(1, len(mechanical) + 1):
            best: plan_type | None = None
            for candidate in (table[row - 1][column], table[row][column - 1]):
                if candidate is not None and better(candidate, best):
                    best = candidate
            distance = abs(gold[row - 1] - mechanical[column - 1])
            previous = table[row - 1][column - 1]
            if distance <= tolerance and previous is not None:
                candidate = (
                    previous[0] + int(distance == 0),
                    previous[1] + 1,
                    previous[2] - distance,
                    previous[3] + ((row - 1, column - 1, distance),),
                )
                if better(candidate, best):
                    best = candidate
            table[row][column] = best
    result = table[-1][-1]
    return () if result is None else result[3]


def _normalize_unit(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    if str(raw.get("unit_type") or "") != "walk":
        return None
    try:
        start = int(raw["global_start"])
        end = int(raw["global_end"])
    except (KeyError, TypeError, ValueError):
        return None
    if end < start:
        return None
    try:
        unit_id = int(raw.get("final_unit_id") or 0)
    except (TypeError, ValueError):
        unit_id = 0
    return {
        "unit_id": unit_id,
        "label": str(raw.get("label") or ""),
        "start": start,
        "end": end,
        "segment_count": int(raw.get("segment_count") or end - start + 1),
        "direction": str(raw.get("direction") or ""),
        "source_layer": str(raw.get("source_layer") or ""),
        "status": str(raw.get("status") or ""),
        "status_reason": str(raw.get("status_reason") or ""),
        "block_reason": str(raw.get("block_reason") or ""),
        "audit_status": str(raw.get("audit_status") or ""),
        "audit_issue_types": [str(value) for value in raw.get("audit_issue_types") or []],
        "projects_to_formal_l1": bool(raw.get("projects_to_formal_l1")),
        "connector_global_indices": [
            int(value) for value in raw.get("connector_global_indices") or []
        ],
        "leave_global_indices": [
            int(value) for value in raw.get("leave_global_indices") or []
        ],
    }


def _normalize_next_segment(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    try:
        return {
            "idx": int(raw["idx"]),
            "global_start": int(raw["global_start"]),
            "global_end": int(raw["global_end"]),
            "direction": str(raw.get("direction") or ""),
            "is_sure": raw.get("is_sure"),
            "confirmation_status": str(raw.get("confirmation_status") or ""),
            "formal": bool(raw.get("formal")),
            "source_blocked": bool(raw.get("source_blocked")),
            "source_final_unit_id": int(raw["source_final_unit_id"]),
            "source_final_unit_label": str(raw.get("source_final_unit_label") or ""),
        }
    except (KeyError, TypeError, ValueError):
        return None


def _contains(unit: Mapping[str, Any], start: int, end: int) -> bool:
    return int(unit["end"]) >= start and int(unit["start"]) <= end


def _unit_detail(
    unit: Mapping[str, Any],
    next_by_unit: Mapping[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    next_core = [dict(item) for item in next_by_unit.get(int(unit["unit_id"]), [])]
    return {
        "unit_id": int(unit["unit_id"]),
        "label": str(unit["label"]),
        "range": [int(unit["start"]), int(unit["end"])],
        "segment_count": int(unit["segment_count"]),
        "direction": str(unit["direction"]),
        "status": str(unit["status"]),
        "status_reason": str(unit["status_reason"]),
        "block_reason": str(unit["block_reason"]),
        "audit_status": str(unit["audit_status"]),
        "audit_issue_types": list(unit["audit_issue_types"]),
        "projects_to_formal_l1": bool(unit["projects_to_formal_l1"]),
        "source_layer": str(unit["source_layer"]),
        "mechanical_boundary": int(unit["end"]),
        "connector_global_indices": sorted(
            {int(value) for value in unit["connector_global_indices"]}
        ),
        "leave_global_indices": sorted(
            {int(value) for value in unit["leave_global_indices"]}
        ),
        "next_core": next_core,
        # The baseline unit schema has no explicit stop/takeover lifecycle
        # fields.  Keep these null instead of inferring them from status.
        "stop_reason": None,
        "takeover_start": None,
        "takeover_side": None,
        "lifecycle_fields_available": False,
    }


def _aggregate_unit_diagnostics(
    units: Sequence[Mapping[str, Any]],
    next_by_unit: Mapping[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    directions = sorted({str(unit["direction"]) for unit in units if unit["direction"]})
    status_reasons = sorted(
        {
            str(unit["status_reason"])
            for unit in units
            if unit["status_reason"]
        }
    )
    stop_reasons = sorted(
        {
            str(unit.get("stop_reason") or "")
            for unit in units
            if unit.get("stop_reason")
        }
    )
    source_layers = sorted(
        {str(unit["source_layer"]) for unit in units if unit["source_layer"]}
    )
    next_core: list[dict[str, Any]] = []
    seen_next: set[int] = set()
    for unit in units:
        for item in next_by_unit.get(int(unit["unit_id"]), []):
            idx = int(item["idx"])
            if idx not in seen_next:
                seen_next.add(idx)
                next_core.append(dict(item))
    next_core.sort(key=lambda item: (item["global_start"], item["global_end"], item["idx"]))
    return {
        "direction": directions[0] if len(directions) == 1 else ("mixed" if directions else None),
        "directions": directions,
        "status_reasons": status_reasons,
        "stop_reason": stop_reasons[0] if len(stop_reasons) == 1 else None,
        "stop_reasons": stop_reasons,
        "next_core": next_core,
        "takeover_start": None,
        "takeover_side": None,
        "lifecycle_fields_available": False,
        "lifecycle_unavailable_reason": (
            "baseline walk unit schema does not emit stop_reason/takeover fields"
        ),
        "source_layers": source_layers,
    }


def _fixed_boundary_detail(
    units: Sequence[Mapping[str, Any]],
    next_by_unit: Mapping[int, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    return [
        _unit_detail(unit, next_by_unit)
        for unit in sorted(units, key=lambda value: (int(value["end"]), int(value["start"])))
    ]


def _case_mechanical_view(
    case: Mapping[str, Any],
    units: Sequence[Mapping[str, Any]],
    next_by_unit: Mapping[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    start, end = (int(value) for value in case["range"])
    context_start = max(DOMAIN[0], start - CONTEXT_RADIUS)
    context_end = min(DOMAIN[1], end + CONTEXT_RADIUS)
    context_units = [
        unit for unit in units if _contains(unit, context_start, context_end)
    ]
    case_units = [unit for unit in units if _contains(unit, start, end)]
    exact_units = [
        unit
        for unit in units
        if int(unit["start"]) == start and int(unit["end"]) == end
    ]
    boundary_units = [
        unit
        for unit in context_units
        if context_start <= int(unit["end"]) <= context_end
    ]
    mechanical_endpoints = sorted({int(unit["end"]) for unit in boundary_units})
    aggregate = _aggregate_unit_diagnostics(case_units, next_by_unit)
    return {
        "context_range": [context_start, context_end],
        "overlapping_units": _fixed_boundary_detail(context_units, next_by_unit),
        "mechanical_boundaries": _fixed_boundary_detail(boundary_units, next_by_unit),
        "mechanical_endpoints": mechanical_endpoints,
        "exact_full_range_units": _fixed_boundary_detail(exact_units, next_by_unit),
        "full_range_exact": bool(exact_units),
        "current_mechanical_retains_original_range": bool(exact_units),
        **aggregate,
    }


def _centre_unit_rows(
    center: Mapping[str, Any],
    units: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    start = int(center.get("start_seg_idx") or 0)
    end = int(center.get("end_seg_idx") or 0)
    return [unit for unit in units if _contains(unit, start, end)]


def _center_detail(
    center: Mapping[str, Any],
    *,
    units: Sequence[Mapping[str, Any]],
    next_by_unit: Mapping[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    center_units = _centre_unit_rows(center, units)
    aggregate = _aggregate_unit_diagnostics(center_units, next_by_unit)
    start = int(center["start_seg_idx"])
    end = int(center["end_seg_idx"])
    return {
        "center_id": int(center["center_id"]),
        "range": [start, end],
        "member_global_indices": [
            int(value) for value in center.get("member_global_indices") or []
        ],
        "connector_global_indices": [
            int(value) for value in center.get("connector_global_indices") or []
        ],
        "leave_global_indices": [
            int(value) for value in center.get("leave_global_indices") or []
        ],
        "count": int(center.get("count") or len(center.get("member_global_indices") or [])),
        "dd": float(center["dd"]),
        "gg": float(center["gg"]),
        "dd_gg": {"dd": float(center["dd"]), "gg": float(center["gg"])},
        "mechanical_boundaries": _fixed_boundary_detail(center_units, next_by_unit),
        "source_layers": aggregate["source_layers"],
        **aggregate,
    }


def _pair_detail(
    pair: Mapping[str, Any],
    *,
    centers_by_id: Mapping[int, Mapping[str, Any]],
    center_details: Mapping[int, Mapping[str, Any]],
    units: Sequence[Mapping[str, Any]],
    next_by_unit: Mapping[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    center_ids = [int(value) for value in pair["center_ids"]]
    left = centers_by_id[center_ids[0]]
    right = centers_by_id[center_ids[1]]
    left_detail = center_details[center_ids[0]]
    right_detail = center_details[center_ids[1]]
    gap_start = int(left["end_seg_idx"]) + 1
    gap_end = int(right["start_seg_idx"]) - 1
    gap_indices = list(range(gap_start, gap_end + 1)) if gap_start <= gap_end else []
    if isinstance(pair.get("gap_global_indices"), list):
        gap_indices = [int(value) for value in pair["gap_global_indices"]]
    connectors = sorted(
        set(gap_indices)
        & (
            set(left_detail.get("connector_global_indices") or [])
            | set(right_detail.get("connector_global_indices") or [])
        )
    )
    leaves = sorted(
        set(gap_indices)
        & (
            set(left_detail.get("leave_global_indices") or [])
            | set(right_detail.get("leave_global_indices") or [])
        )
    )
    span_start = min(int(left["start_seg_idx"]), int(right["start_seg_idx"]))
    span_end = max(int(left["end_seg_idx"]), int(right["end_seg_idx"]))
    pair_units = [unit for unit in units if _contains(unit, span_start, span_end)]
    aggregate = _aggregate_unit_diagnostics(pair_units, next_by_unit)
    left_direction = left_detail.get("direction")
    right_direction = right_detail.get("direction")
    return {
        **dict(pair),
        "gap": {
            "member_gap_count": int(pair.get("member_gap_count") or len(gap_indices)),
            "global_indices": gap_indices,
            "connector_global_indices": connectors,
            "leave_global_indices": leaves,
        },
        "connector_global_indices": connectors,
        "leave_global_indices": leaves,
        "direction": {
            "left": left_direction,
            "right": right_direction,
            "fixed_zd_zg_relation": pair.get("fixed_zd_zg_relation"),
        },
        "dd_gg": {
            "left": {
                "dd": pair.get("left_dd"),
                "gg": pair.get("left_gg"),
            },
            "right": {
                "dd": pair.get("right_dd"),
                "gg": pair.get("right_gg"),
            },
            "overlap": {
                "dd": pair.get("overlap_dd"),
                "gg": pair.get("overlap_gg"),
            },
        },
        "mechanical_boundaries": _fixed_boundary_detail(pair_units, next_by_unit),
        "source_layers": aggregate["source_layers"],
        **aggregate,
    }


def _boundary_match_view(
    gold_boundaries: Sequence[int],
    mechanical_endpoints: Sequence[int],
    *,
    require_exact_cardinality: bool = False,
) -> dict[str, Any]:
    matches = _ordered_boundary_matches(gold_boundaries, mechanical_endpoints)
    match_rows = [
        {
            "gold_position": int(gold_position),
            "mechanical_position": int(mechanical_position),
            "gold_end": int(gold_boundaries[gold_position]),
            "mechanical_end": int(mechanical_endpoints[mechanical_position]),
            "distance": int(distance),
        }
        for gold_position, mechanical_position, distance in matches
    ]
    normalized_gold = sorted({int(value) for value in gold_boundaries})
    normalized_mechanical = sorted({int(value) for value in mechanical_endpoints})
    exact_cardinality = len(normalized_mechanical) == len(normalized_gold)
    exact_endpoint_set = normalized_mechanical == normalized_gold
    # This distance flag summarizes only pairs that the tolerance matcher
    # actually matched; it is not a completeness decision.
    exact_distance = bool(match_rows) and all(
        row["distance"] == 0 for row in match_rows
    )
    if not gold_boundaries:
        exact_distance = not mechanical_endpoints
    complete = (
        exact_endpoint_set
        if require_exact_cardinality
        else len(match_rows) == len(gold_boundaries)
    )
    return {
        "gold_boundaries": [int(value) for value in gold_boundaries],
        "mechanical_endpoints": [int(value) for value in mechanical_endpoints],
        "ordered_matches": match_rows,
        "ordered_match_count": len(match_rows),
        "exact_count": sum(row["distance"] == 0 for row in match_rows),
        "plus_minus_1_count": sum(row["distance"] == 1 for row in match_rows),
        "plus_minus_2_count": sum(row["distance"] == 2 for row in match_rows),
        "within_plus_minus_2_count": len(match_rows),
        "total_distance": sum(row["distance"] for row in match_rows),
        "complete": complete,
        "complete_matching_mode": (
            "exact_endpoint_set"
            if require_exact_cardinality
            else "ordered_within_plus_minus_2"
        ),
        "exact_distance_scope": "matched_pairs_only",
        "exact_cardinality": exact_cardinality,
        "exact_endpoint_set": exact_endpoint_set,
        "exact_distance": exact_distance,
    }


def _resolve_repo_path(value: Any) -> Path:
    path = Path(str(value))
    return path if path.is_absolute() else ROOT / path


def _clean_gold_reference(
    path: Path,
    *,
    annotation_source_html_path: Path,
    candidate_html: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if not path.exists():
        return None
    value = _load_json(path)
    if value.get("schema_version") != CLEAN_GOLD_SCHEMA:
        raise ValueError(f"clean gold schema_version不是{CLEAN_GOLD_SCHEMA}: {path}")
    source = value.get("source")
    if not isinstance(source, Mapping):
        raise ValueError(f"clean gold source缺失: {path}")
    source_domain = source.get("domain")
    if (
        not isinstance(source_domain, list)
        or len(source_domain) != 2
        or not all(_is_strict_integer(item) for item in source_domain)
        or list(source_domain) != list(DOMAIN)
    ):
        raise ValueError(f"clean gold domain不是review domain: {path}")
    annotation_reference = source.get("html_path")
    if annotation_reference is None or _resolve_repo_path(annotation_reference).resolve() != Path(
        annotation_source_html_path
    ).resolve():
        raise ValueError("clean gold html_path未绑定annotation source HTML")
    source_method = source.get("boundary_matching_method")
    source_nearest_role = source.get("nearest_metrics_role")
    metrics = value.get("metrics")
    if not isinstance(metrics, Mapping):
        raise ValueError(f"clean gold metrics缺失: {path}")
    if source_method != BOUNDARY_MATCHING_METHOD or source_nearest_role != NEAREST_METRICS_ROLE:
        raise ValueError("clean gold source matching method/nearest role不匹配")
    if (
        metrics.get("boundary_matching_method") != BOUNDARY_MATCHING_METHOD
        or metrics.get("nearest_metrics_role") != NEAREST_METRICS_ROLE
    ):
        raise ValueError("clean gold metrics matching method/nearest role不匹配")
    comparisons = value.get("comparisons")
    all_scope = comparisons.get("all") if isinstance(comparisons, Mapping) else None
    if not isinstance(all_scope, Mapping):
        raise ValueError(f"clean gold report has no all comparison: {path}")
    if all_scope.get("range") != list(DOMAIN):
        raise ValueError("clean gold all comparison domain不匹配")
    if (
        all_scope.get("boundary_matching_method") != BOUNDARY_MATCHING_METHOD
        or all_scope.get("nearest_metrics_role") != NEAREST_METRICS_ROLE
    ):
        raise ValueError("clean gold all comparison matching method/nearest role不匹配")
    if (
        all_scope.get("manual_hard_compatible_count") != 195
        or all_scope.get("gold_boundary_count") != 195
        or not isinstance(all_scope.get("records"), list)
        or len(all_scope["records"]) != 195
    ):
        raise ValueError("clean gold不是195条clean gold口径")
    required = (
        "exact_boundary_count",
        "within_plus_minus_2_count",
        "full_range_exact_count",
    )
    if not all(_is_strict_integer(all_scope.get(key)) for key in required):
        raise ValueError(f"clean gold report metrics invalid: {path}")
    candidate_hash = source.get("candidate_html_sha256")
    candidate_identity = source.get("candidate_html")
    if isinstance(candidate_identity, Mapping):
        candidate_hash = candidate_hash or candidate_identity.get("sha256")
    if candidate_hash is None:
        identity_status = "baseline_only"
        candidate_bound = False
    else:
        if candidate_html is None or candidate_html.get("sha256") != candidate_hash:
            raise ValueError("clean gold candidate identity无法与candidate HTML绑定")
        identity_status = "candidate_bound"
        candidate_bound = True
    return {
        "path": str(path),
        "report_sha256": _sha256(path),
        "schema_version": value.get("schema_version"),
        "domain": list(source_domain),
        "boundary_matching_method": BOUNDARY_MATCHING_METHOD,
        "nearest_metrics_role": NEAREST_METRICS_ROLE,
        "manual_hard_compatible_count": 195,
        "gold_boundary_count": 195,
        "identity_status": identity_status,
        "candidate_bound": candidate_bound,
        "candidate_html_sha256": candidate_hash,
        "exact_boundary_count": int(all_scope["exact_boundary_count"]),
        "within_plus_minus_2_count": int(all_scope["within_plus_minus_2_count"]),
        "full_range_exact_count": int(all_scope["full_range_exact_count"]),
    }


def _case_report(
    case: Mapping[str, Any],
    *,
    units: Sequence[Mapping[str, Any]],
    next_by_unit: Mapping[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    choice = case.get("choice")
    case_start, case_end = (int(value) for value in case["range"])
    mechanical = _case_mechanical_view(case, units, next_by_unit)
    center_rows = [dict(center) for center in case.get("centers") or []]
    centers_by_id = {int(center["center_id"]): center for center in center_rows}
    center_details = {
        center_id: _center_detail(
            center,
            units=units,
            next_by_unit=next_by_unit,
        )
        for center_id, center in centers_by_id.items()
    }
    pair_details = [
        _pair_detail(
            pair,
            centers_by_id=centers_by_id,
            center_details=center_details,
            units=units,
            next_by_unit=next_by_unit,
        )
        for pair in case.get("conflict_pairs") or []
    ]
    target_boundaries = (
        [int(value) for value in case.get("revised_boundary_after_segment_indices") or []]
        if choice == "C"
        else [case_end]
    )
    boundary_match = _boundary_match_view(
        target_boundaries,
        mechanical["mechanical_endpoints"],
        require_exact_cardinality=choice == "C",
    )
    case_connector = sorted(
        {
            int(value)
            for center in center_rows
            for value in center.get("connector_global_indices") or []
        }
    )
    case_leave = sorted(
        {
            int(value)
            for center in center_rows
            for value in center.get("leave_global_indices") or []
        }
    )
    return {
        "case_id": str(case["case_id"]),
        "range": [case_start, case_end],
        "choice": choice,
        "included_in_metrics": choice is not None,
        "original_issues": [dict(value) for value in case.get("original_issues") or []],
        "revised_boundary_after_segment_indices": [
            int(value) for value in case.get("revised_boundary_after_segment_indices") or []
        ],
        "mechanical": mechanical,
        "boundary_match": {
            "target": "C_revised_boundaries" if choice == "C" else "original_range_end",
            **boundary_match,
        },
        "connector_global_indices": case_connector,
        "leave_global_indices": case_leave,
        "centers": [center_details[key] for key in sorted(center_details)],
        "conflict_pairs": pair_details,
    }


def _choice_metrics(
    cases: Sequence[Mapping[str, Any]],
    choice: str,
) -> dict[str, Any]:
    selected = [case for case in cases if case.get("choice") == choice]
    exact = sum(bool(case["mechanical"]["full_range_exact"]) for case in selected)
    boundary = [case["boundary_match"] for case in selected]
    return {
        "case_count": len(selected),
        "current_mechanical_full_range_exact_count": exact,
        "current_mechanical_full_range_exact_rate": (
            exact / len(selected) if selected else None
        ),
        "boundary_exact_count": sum(int(item["exact_count"]) for item in boundary),
        "boundary_within_plus_minus_2_count": sum(
            int(item["within_plus_minus_2_count"]) for item in boundary
        ),
        "boundary_ordered_match_count": sum(
            int(item["ordered_match_count"]) for item in boundary
        ),
        "boundary_total_distance": sum(int(item["total_distance"]) for item in boundary),
        "boundary_complete_case_count": sum(bool(item["complete"]) for item in boundary),
    }


def evaluate_gold_gate(
    report: Mapping[str, Any],
    *,
    targets: Mapping[str, Mapping[str, int]] = GATE_TARGETS,
) -> dict[str, Any]:
    """Return a non-enforcing gate report for future candidates.

    Denominators are read from the current review/clean-gold payload rather
    than frozen in the target table.  In particular, C is judged by complete
    ordered boundary matching per case, not by a boundary-count aggregate.
    """

    metrics = report.get("metrics") or {}
    clean = metrics.get("clean_gold_reference") or {}
    a_metrics = metrics.get("A") or {}
    b_plus_c = metrics.get("B_plus_C") or {}
    c_metrics = metrics.get("C") or {}
    clean_metric_statuses = clean.get("metric_statuses") or {}
    clean_evaluated = all(
        clean_metric_statuses.get(name, "evaluated") == "evaluated"
        for name in (
            "exact_boundary_count",
            "within_plus_minus_2_count",
            "full_range_exact_count",
        )
    )
    observed = {
        "A_full_range_exact": int(a_metrics.get("current_mechanical_full_range_exact_count", 0)),
        "B_plus_C_old_full_range_not_retained": int(
            b_plus_c.get("old_full_range_not_retained_count", 0)
        ),
        "C_revised_boundary_complete": int(
            c_metrics.get("boundary_complete_case_count", 0)
        ),
        "clean_gold_exact": (
            int(clean.get("exact_boundary_count", 0)) if clean_evaluated else None
        ),
        "clean_gold_within_plus_minus_2": (
            int(clean.get("within_plus_minus_2_count", 0)) if clean_evaluated else None
        ),
        "clean_gold_full_range_exact": (
            int(clean.get("full_range_exact_count", 0)) if clean_evaluated else None
        ),
    }
    denominators = {
        "A_full_range_exact": a_metrics.get("case_count"),
        "B_plus_C_old_full_range_not_retained": b_plus_c.get("case_count"),
        "C_revised_boundary_complete": c_metrics.get("case_count"),
        "clean_gold_exact": clean.get("manual_hard_compatible_count"),
        "clean_gold_within_plus_minus_2": clean.get("manual_hard_compatible_count"),
        "clean_gold_full_range_exact": clean.get("manual_hard_compatible_count"),
    }
    checks = {}
    for name, target in targets.items():
        value = observed.get(name)
        denominator = denominators.get(name)
        reference_observed = (
            {
                "clean_gold_exact": clean.get("exact_boundary_count"),
                "clean_gold_within_plus_minus_2": clean.get(
                    "within_plus_minus_2_count"
                ),
                "clean_gold_full_range_exact": clean.get("full_range_exact_count"),
            }
        ).get(name)
        if name.startswith("clean_gold_") and not clean_evaluated:
            checks[name] = {
                "observed": None,
                "reference_observed": reference_observed,
                "minimum": int(target["minimum"]),
                "minimum_fraction": None,
                "denominator": denominator
                if _is_strict_integer(denominator)
                else None,
                "status": "not evaluated",
                "passed": False,
            }
            continue
        if not _is_strict_integer(denominator) or denominator < 0:
            checks[name] = {
                "observed": value,
                "reference_observed": reference_observed,
                "minimum": None,
                "minimum_fraction": None,
                "denominator": None,
                "status": "not evaluated",
                "passed": False,
            }
            continue
        minimum = target.get("minimum")
        minimum_fraction = target.get("minimum_fraction")
        if minimum is not None:
            threshold = int(minimum)
        elif minimum_fraction is not None:
            threshold = int(denominator * float(minimum_fraction))
        else:
            checks[name] = {
                "observed": value,
                "minimum": None,
                "minimum_fraction": None,
                "denominator": denominator,
                "status": "not evaluated",
                "passed": False,
            }
            continue
        checks[name] = {
            "observed": value,
            "reference_observed": reference_observed,
            "minimum": threshold,
            "minimum_fraction": minimum_fraction,
            "denominator": denominator,
            "status": "evaluated",
            "passed": value is not None and value >= threshold,
        }
    return {
        "enforced": False,
        "status": "diagnostic_only",
        "checks": checks,
        "overall_pass": all(check["passed"] for check in checks.values()),
    }


def analyze(
    review: Mapping[str, Any],
    annotation_source_html_payload: Mapping[str, Any] | None = None,
    *,
    review_path: Path = DEFAULT_REVIEW,
    annotation_source_html_path: Path = DEFAULT_ANNOTATION_SOURCE_HTML,
    manual_source_path: Path = DEFAULT_MANUAL_SOURCE,
    candidate_html_path: Path | None = None,
    candidate_html_payload: Mapping[str, Any] | None = None,
    clean_gold_path: Path = DEFAULT_CLEAN_GOLD,
) -> dict[str, Any]:
    annotation_source_html_path = Path(annotation_source_html_path)
    source_validation = validate_review_source(
        review,
        review_path=review_path,
        manual_source_path=manual_source_path,
        annotation_source_html_path=annotation_source_html_path,
    )
    if annotation_source_html_payload is None:
        annotation_source_html_payload = load_html_payload(annotation_source_html_path)
    annotation_html = _validate_html_binding(
        annotation_source_html_payload,
        annotation_source_html_path,
        role="annotation_source_html",
    )
    if annotation_html["sha256"] != source_validation["html_sha256"]:
        raise ValueError("review source.html_sha256与annotation source HTML不一致")

    if (candidate_html_path is None) != (candidate_html_payload is None):
        raise ValueError("candidate_html_path与candidate_html_payload必须同时提供")
    candidate_html = (
        _validate_html_binding(
            candidate_html_payload,
            Path(candidate_html_path),
            role="candidate_html",
        )
        if candidate_html_path is not None and candidate_html_payload is not None
        else None
    )

    for role, metadata in (
        ("annotation_source_html", annotation_html),
        ("candidate_html", candidate_html),
    ):
        if metadata is not None and (
            metadata["domain"][0] > DOMAIN[0]
            or metadata["domain"][1] < DOMAIN[1]
        ):
            raise ValueError(f"{role} domain未覆盖review domain")

    # The annotation snapshot anchors the review.  When a candidate is
    # supplied, it is the sole mechanical input for units, next segments and
    # all derived case metrics; the annotation snapshot remains provenance.
    mechanical_payload = (
        candidate_html_payload
        if candidate_html_payload is not None
        else annotation_source_html_payload
    )
    mechanical_input_role = "candidate_html" if candidate_html is not None else "annotation_source_html"
    source = mechanical_payload.get("source")
    if not isinstance(source, Mapping):
        raise ValueError(f"{mechanical_input_role} source缺失")
    raw_units = mechanical_payload.get("units")
    raw_next = mechanical_payload.get("next_segments")
    if not isinstance(raw_units, list) or not isinstance(raw_next, list):
        raise ValueError("mechanical HTML units/next_segments缺失")
    units = sorted(
        [unit for raw in raw_units if isinstance(raw, Mapping) for unit in [_normalize_unit(raw)] if unit],
        key=lambda unit: (int(unit["start"]), int(unit["end"]), int(unit["unit_id"])),
    )
    next_by_unit: dict[int, list[dict[str, Any]]] = {}
    for raw in raw_next:
        if not isinstance(raw, Mapping):
            continue
        item = _normalize_next_segment(raw)
        if item is not None:
            next_by_unit.setdefault(int(item["source_final_unit_id"]), []).append(item)
    for values in next_by_unit.values():
        values.sort(key=lambda item: (item["global_start"], item["global_end"], item["idx"]))

    case_reports = [
        _case_report(case, units=units, next_by_unit=next_by_unit)
        for case in review["cases"]
    ]
    included = [case for case in case_reports if case["included_in_metrics"]]
    choice_counts = Counter(str(case["choice"]) for case in included)
    a_metrics = _choice_metrics(case_reports, "A")
    b_metrics = _choice_metrics(case_reports, "B")
    c_metrics = _choice_metrics(case_reports, "C")
    b_plus_c = [case for case in included if case["choice"] in {"B", "C"}]
    old_retained = sum(bool(case["mechanical"]["full_range_exact"]) for case in b_plus_c)
    old_not_retained = len(b_plus_c) - old_retained
    c_boundaries = [case["boundary_match"] for case in case_reports if case["choice"] == "C"]
    clean_gold = _clean_gold_reference(
        Path(clean_gold_path),
        annotation_source_html_path=annotation_source_html_path,
        candidate_html=candidate_html,
    )
    if clean_gold is not None:
        clean_metrics_status = (
            "not evaluated"
            if candidate_html is not None and not clean_gold["candidate_bound"]
            else "evaluated"
        )
        clean_gold["metric_statuses"] = {
            "exact_boundary_count": clean_metrics_status,
            "within_plus_minus_2_count": clean_metrics_status,
            "full_range_exact_count": clean_metrics_status,
        }
    candidate_identity = candidate_html or {
        "role": "candidate_html",
        "status": "not evaluated",
        "path": None,
        "sha256": None,
        "schema_version": None,
        "domain": None,
        "payload_bound": False,
    }
    report = {
        "schema_version": "l0_center_conflict_review_outcomes_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            **source_validation,
            "review_payload_bound": True,
            "annotation_source_html": annotation_html,
            "mechanical_input_role": mechanical_input_role,
            "mechanical_html_schema_version": mechanical_payload.get("schema_version"),
            "mechanical_html_source": dict(source),
            "candidate_html": candidate_identity,
            "clean_gold_report": str(Path(clean_gold_path)),
            "clean_gold_identity_status": (
                clean_gold.get("identity_status") if clean_gold else "not evaluated"
            ),
        },
        "provenance": {
            "mode": "offline_annotation_audit",
            "manual_choice_role": "offline analysis only; never classifier input",
            "future_data_leakage": (
                "the joined HTML is a full-history snapshot; this report does not claim known-at-the-time behavior"
            ),
            "repainting": "not evaluated; no production state is mutated",
            "temporal_alignment": "mechanical ranges retain global segment indices from the source HTML",
            "incremental_vs_full": (
                "not evaluated: this static review outcome has no incremental/full pair"
            ),
            "stop_takeover_policy": (
                "stop_reason/takeover are null when absent from the baseline schema; no values are inferred"
            ),
        },
        "metrics": {
            "total_cases": len(case_reports),
            "reviewed_cases": len(included),
            "excluded_choice_none_cases": len(case_reports) - len(included),
            "choice_counts": dict(sorted(choice_counts.items())),
            "A": a_metrics,
            "B": b_metrics,
            "C": c_metrics,
            "B_plus_C": {
                "case_count": len(b_plus_c),
                "old_full_range_retained_count": old_retained,
                "old_full_range_not_retained_count": old_not_retained,
                "old_full_range_not_retained_rate": (
                    old_not_retained / len(b_plus_c) if b_plus_c else None
                ),
                "C_revised_boundary_exact_count": sum(
                    int(item["exact_count"]) for item in c_boundaries
                ),
                "C_revised_boundary_within_plus_minus_2_count": sum(
                    int(item["within_plus_minus_2_count"]) for item in c_boundaries
                ),
                "C_revised_boundary_complete_case_count": sum(
                    bool(item["complete"]) for item in c_boundaries
                ),
            },
            "clean_gold_reference": clean_gold,
            "gate_targets": GATE_TARGETS,
        },
        "gate": None,
        "cases": case_reports,
    }
    report["gate"] = evaluate_gold_gate(report)
    return report


def _print_summary(report: Mapping[str, Any]) -> None:
    metrics = report["metrics"]
    print("L0 center-conflict review outcomes")
    print(
        f"cases={metrics['total_cases']} reviewed={metrics['reviewed_cases']} "
        f"choice_counts={json.dumps(metrics['choice_counts'], ensure_ascii=False, sort_keys=True)}"
    )
    for choice in ("A", "B", "C"):
        item = metrics[choice]
        print(
            f"{choice}: cases={item['case_count']} "
            f"full_range_exact={item['current_mechanical_full_range_exact_count']} "
            f"boundary_exact={item['boundary_exact_count']} "
            f"boundary_within_±2={item['boundary_within_plus_minus_2_count']}"
        )
    b_plus_c = metrics["B_plus_C"]
    print(
        "B+C old_full_range_not_retained="
        f"{b_plus_c['old_full_range_not_retained_count']}/{b_plus_c['case_count']}"
    )
    print("gate=" + json.dumps(report["gate"], ensure_ascii=False, sort_keys=True))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path, default=DEFAULT_REVIEW)
    parser.add_argument("--manual-source", type=Path, default=DEFAULT_MANUAL_SOURCE)
    parser.add_argument(
        "--annotation-source-html",
        type=Path,
        default=DEFAULT_ANNOTATION_SOURCE_HTML,
        help="the immutable HTML snapshot referenced by review.source.html_sha256",
    )
    parser.add_argument(
        "--candidate-html",
        type=Path,
        help="optional future mechanical candidate; never reused as annotation source",
    )
    parser.add_argument("--clean-gold", type=Path, default=DEFAULT_CLEAN_GOLD)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    review = _load_json(args.review)
    annotation_payload = load_html_payload(args.annotation_source_html)
    candidate_payload = (
        load_html_payload(args.candidate_html) if args.candidate_html is not None else None
    )
    report = analyze(
        review,
        annotation_payload,
        review_path=args.review,
        manual_source_path=args.manual_source,
        annotation_source_html_path=args.annotation_source_html,
        candidate_html_path=args.candidate_html,
        candidate_html_payload=candidate_payload,
        clean_gold_path=args.clean_gold,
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
