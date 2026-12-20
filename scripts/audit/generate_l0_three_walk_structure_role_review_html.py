"""Generate the six-case L0 three-walk structure role-review page.

This is an offline diagnostic artifact.  Candidate selection and every
mechanical fact are frozen before the optional manual seed JSON is read.  The
page can therefore collect semantic roles without becoming a production
partition rule or leaking data after the 1..5020 root prefix.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DELIVERY_SRC = ROOT / "delivery" / "src"
if str(DELIVERY_SRC) not in sys.path:
    sys.path.insert(0, str(DELIVERY_SRC))

from scripts.audit import generate_l0_center_independence_review_html as role_ui  # noqa: E402
from scripts.audit.analyze_l0_manual_gold_current_code import (  # noqa: E402
    _analysis_payload_from_authoritative,
    _load_root_l0,
)
from scripts.audit.analyze_l0_three_walk_rephase import (  # noqa: E402
    _manual_entries,
    _manual_partition_for_window,
    _unit_indices,
    _unit_range,
)


SCHEMA_VERSION = "chan_l0_three_walk_structure_role_review_v1"
EXPORT_SCHEMA = "chan_l0_three_walk_structure_role_annotations_v1"
REPORT_SCHEMA = "l0_three_walk_rephase_audit_v1"
AS_OF_ROOT_IDX = 5020
DOMAIN = (1, AS_OF_ROOT_IDX)
SYMBOL = "XAUUSD"
BASE_LEVEL = "L0"
ALGORITHM_REVISION = "three-walk-structure-role-review-v1"

INPUT_PATH = Path(os.environ.get("MT5_FILES_DIR") or ROOT / "artifacts" / "mt5_sync_v24" / "XAUUSD_KL_TYPE_K_1M") / "XAUUSD_KL_TYPE_K_1M_L0.json"
REPHASE_REPORT_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_rephase_asof5020_20260831.json"
)
MANUAL_SEED_PATH = ROOT / "rengong" / "xauusd_l0_manual_partition (18).json"
OUTPUT_PATH = (
    ROOT
    / "output"
    / "l0_l1_review_current_rules"
    / "xauusd_l0_three_walk_structure_role_review_6_20260831.html"
)

EXPECTED_CANDIDATE_IDS = (
    "w880:7-3-3",
    "w905:5-5-9",
    "w906:5-9-3",
    "w1004:7-3-5",
    "w1135:5-5-9",
    "w1141:3-9-7",
)

STRUCTURE_JUDGEMENTS = (
    "manual_partition_valid_after_role_correction",
    "manual_boundaries_need_adjustment",
    "production_conflict_confirmed",
    "uncertain",
)


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _int(value: Any) -> int:
    return int(value)


def _direction(unit: Mapping[str, Any]) -> str:
    value = str(unit.get("direction", unit.get("dir", "")) or "").strip().lower()
    return value if value in {"up", "down"} else ""


def _low(row: Mapping[str, Any]) -> float:
    value = row.get("low", row.get("l"))
    if value is not None:
        return float(value)
    return min(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))


def _high(row: Mapping[str, Any]) -> float:
    value = row.get("high", row.get("h"))
    if value is not None:
        return float(value)
    return max(float(row.get("p1", 0.0)), float(row.get("p2", 0.0)))


def _normalise_segments(rows: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        value = raw.get("global_idx", raw.get("idx", raw.get("local_idx")))
        if value is None:
            continue
        idx = _int(value)
        if idx in result:
            raise ValueError(f"duplicate authoritative L0 segment {idx}")
        row = dict(raw)
        row["global_idx"] = idx
        row["idx"] = idx
        row["low"] = _low(row)
        row["high"] = _high(row)
        row["direction"] = _direction(row)
        result[idx] = row
    if [*result] != list(range(1, len(result) + 1)):
        raise ValueError("authoritative L0 rows are not one-based continuous")
    return result


def _candidate_ranges(candidate: Mapping[str, Any]) -> list[list[int]]:
    raw = (candidate.get("candidate_partition") or {}).get("ranges")
    if isinstance(raw, Mapping):
        values = [raw.get(role) for role in ("left", "middle", "right")]
    elif isinstance(raw, list):
        values = raw
    else:
        values = []
    ranges: list[list[int]] = []
    for value in values:
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ValueError(f"candidate {candidate.get('candidate_id')} has invalid ranges")
        bounds = [_int(value[0]), _int(value[1])]
        if bounds[1] < bounds[0]:
            raise ValueError("candidate range is reversed")
        ranges.append(bounds)
    if len(ranges) != 3 or any(left[1] + 1 != right[0] for left, right in zip(ranges, ranges[1:])):
        raise ValueError("candidate must contain three continuous blocks")
    return ranges


def _find_authoritative_window(
    units: Sequence[Mapping[str, Any]],
    candidate: Mapping[str, Any],
) -> list[dict[str, Any]]:
    current = (candidate.get("current_partition") or {}).get("ranges") or []
    outer = candidate.get("outer_ranges") or []
    if len(current) != 3 or len(outer) != 2:
        raise ValueError(f"candidate {candidate.get('candidate_id')} current/outer ranges incomplete")
    expected = [
        [_int(outer[0][0]), _int(outer[0][1])],
        *[[_int(value[0]), _int(value[1])] for value in current],
        [_int(outer[1][0]), _int(outer[1][1])],
    ]
    ordered = sorted(
        (dict(unit) for unit in units if isinstance(unit, Mapping)),
        key=lambda unit: (_unit_range(unit) or [10**18, 10**18]),
    )
    ranges = [_unit_range(unit) for unit in ordered]
    for start in range(0, len(ordered) - len(expected) + 1):
        if ranges[start : start + len(expected)] == expected:
            return ordered[start : start + len(expected)]
    raise ValueError(
        f"candidate {candidate.get('candidate_id')} current partition disagrees with authoritative final units"
    )


def _production_walk(
    bounds: Sequence[int],
    *,
    window_start: int,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    from chan_recursive_engine.pipeline.formal_walk_confirmation import (  # noqa: PLC0415
        assess_formal_walk_confirmation,
    )
    from chan_recursive_engine.pipeline.l0_movement_classifier import (  # noqa: PLC0415
        _detect_fixed_overlap_centers_in_rows,
        _legal_simple_walk_candidate,
        _walk_structure_violations,
    )

    start, end = _int(bounds[0]), _int(bounds[1])
    indices = list(range(start, end + 1))
    domain_indices = list(range(window_start, max(indices[-1], window_start) + 1))
    try:
        raw = _legal_simple_walk_candidate(
            {"center_id": -1, "parent_trend_id": -1},
            domain_indices,
            segment_by_idx,
            start - window_start,
            len(indices),
        )
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        return {
            "role": "",
            "range": [start, end],
            "segment_indices": indices,
            "direction": "",
            "legal_status": "unavailable",
            "legal_reason": f"{type(exc).__name__}",
            "structure_violations": None,
            "blocked": True,
            "detector_centers": [],
            "confirmation": {"status": "unavailable", "reason": "legal_candidate_error"},
        }
    if raw is None:
        return {
            "role": "",
            "range": [start, end],
            "segment_indices": indices,
            "direction": "",
            "legal_status": "reject",
            "legal_reason": "production_legal_candidate_rejected",
            "structure_violations": None,
            "blocked": True,
            "detector_centers": [],
            "confirmation": {"status": "reject", "reason": "production_legal_candidate_rejected"},
        }

    block = dict(raw)
    block["unit_type"] = "walk"
    block["segment_indices"] = indices
    block["segment_count"] = len(indices)
    rows = [segment_by_idx[idx] for idx in indices]
    try:
        violations = [
            str(value)
            for value in _walk_structure_violations(indices, segment_by_idx)
        ]
    except (KeyError, TypeError, ValueError, IndexError):
        violations = None
    try:
        detector_centers = _detect_fixed_overlap_centers_in_rows(
            rows,
            honor_connectors=True,
        )
    except (KeyError, TypeError, ValueError, IndexError):
        detector_centers = []
    try:
        confirmation = dict(assess_formal_walk_confirmation(block, rows))
        confirmation["status"] = "pass" if bool(confirmation.get("confirmed")) else "reject"
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        confirmation = {"status": "unavailable", "reason": f"{type(exc).__name__}"}
    return {
        "role": "",
        "range": [start, end],
        "segment_indices": indices,
        "direction": _direction(block),
        "legal_status": "pass",
        "legal_reason": None,
        "structure_violations": violations,
        "blocked": bool(violations),
        "detector_centers": detector_centers,
        "confirmation": confirmation,
        "strict_endpoint_extreme_score": int(block.get("strict_endpoint_extreme_score") or 0),
        "pivot_window_count": int(block.get("pivot_window_count") or 0),
    }


def _center_fact(
    center: Mapping[str, Any],
    *,
    segment_by_idx: Mapping[int, Mapping[str, Any]],
    detector_center_id: str,
) -> dict[str, Any]:
    raw_indices = [
        _int(value)
        for value in center.get("segment_indices") or center.get("core_segment_indices") or []
    ]
    if not raw_indices:
        raise ValueError("detector center has no segment indices")
    core = [_int(value) for value in center.get("core_segment_indices") or raw_indices[:3]]
    core = [idx for idx in core if idx in raw_indices]
    extension = [idx for idx in raw_indices if idx not in core]
    connectors = sorted(
        {
            _int(value)
            for field in ("connector_global_indices", "connector_segment_indices")
            for value in (center.get(field) or [])
        }
    )
    leaves = sorted(
        {
            _int(value)
            for field in ("leave_global_indices", "leave_segment_indices")
            for value in (center.get(field) or [])
        }
    )
    effective = [idx for idx in [*core, *extension] if idx not in set(connectors) | set(leaves)]
    if not effective or any(idx not in segment_by_idx for idx in effective):
        raise ValueError("detector center effective members are unavailable")
    effective_center = dict(center)
    effective_center["member_global_indices"] = effective
    effective_center["extension_global_indices"] = []
    effective_center["connector_global_indices"] = connectors
    effective_center["leave_global_indices"] = leaves
    dd_gg = role_ui._center_dd_gg(effective_center, segment_by_idx) if hasattr(role_ui, "_center_dd_gg") else None
    if dd_gg is None:
        dd_gg = (
            float(min(_low(segment_by_idx[idx]) for idx in effective)),
            float(max(_high(segment_by_idx[idx]) for idx in effective)),
        )
    return {
        "detector_center_id": detector_center_id,
        "center_id": int(center.get("center_id", 0)),
        "start_seg_idx": _int(center.get("start_seg_idx", raw_indices[0])),
        "end_seg_idx": _int(center.get("end_seg_idx", raw_indices[-1])),
        "core_member_global_indices": core,
        "extension_global_indices": extension,
        "effective_member_global_indices": effective,
        "connector_global_indices": connectors,
        "leave_global_indices": leaves,
        "effective_member_count": len(effective),
        "zd": float(center.get("zd", 0.0)),
        "zg": float(center.get("zg", 0.0)),
        "count": len(effective),
        "dd": float(dd_gg[0]),
        "gg": float(dd_gg[1]),
        "member_only_dd_gg": {"dd": float(dd_gg[0]), "gg": float(dd_gg[1])},
    }


def _make_mechanical_case(
    candidate: Mapping[str, Any],
    *,
    authoritative_units: Sequence[Mapping[str, Any]],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    candidate_id = str(candidate.get("candidate_id"))
    main_range = [
        _int((candidate.get("window_range") or [])[0]),
        _int((candidate.get("window_range") or [])[1]),
    ]
    outer_ranges = [
        [_int(value[0]), _int(value[1])]
        for value in (candidate.get("outer_ranges") or [])
    ]
    if len(outer_ranges) != 2:
        raise ValueError(f"candidate {candidate_id} has no two outer ranges")
    selected_units = _find_authoritative_window(authoritative_units, candidate)
    current_units = selected_units[1:4]
    current_ranges = [_unit_range(unit) for unit in current_units]
    report_current = [
        [_int(value[0]), _int(value[1])]
        for value in (candidate.get("current_partition") or {}).get("ranges") or []
    ]
    if current_ranges != report_current:
        raise ValueError(f"candidate {candidate_id} current partition mismatch")
    candidate_ranges = _candidate_ranges(candidate)
    context_range = [outer_ranges[0][0], outer_ranges[1][1]]
    if context_range[0] < DOMAIN[0] or context_range[1] > DOMAIN[1]:
        raise ValueError(f"candidate {candidate_id} context outside authoritative prefix")
    context_segments = [
        dict(segment_by_idx[idx])
        for idx in range(context_range[0], context_range[1] + 1)
        if idx in segment_by_idx
    ]
    if len(context_segments) != context_range[1] - context_range[0] + 1:
        raise ValueError(f"candidate {candidate_id} context source rows are not continuous")

    mechanical_walks: list[dict[str, Any]] = []
    flattened_centers: list[dict[str, Any]] = []
    for role, bounds in zip(("left", "middle", "right"), candidate_ranges):
        walk = _production_walk(
            bounds,
            window_start=main_range[0],
            segment_by_idx=segment_by_idx,
        )
        walk["role"] = role
        detector_centers: list[dict[str, Any]] = []
        for position, center in enumerate(walk.get("detector_centers") or []):
            fact = _center_fact(
                center,
                segment_by_idx=segment_by_idx,
                detector_center_id=f"{role}:{position}",
            )
            detector_centers.append(fact)
            flattened_centers.append(fact)
        walk["detector_centers"] = detector_centers
        mechanical_walks.append(walk)

    first_gate = None
    blocked_walks: list[dict[str, Any]] = []
    for position, walk in enumerate(mechanical_walks):
        if walk.get("legal_status") != "pass":
            first_gate = f"{walk['role']}_legal"
            blocked_walks.append(
                {
                    "position": position,
                    "role": walk["role"],
                    "range": list(walk["range"]),
                    "violations": [str(walk.get("legal_reason") or "legal_rejected")],
                }
            )
            break
        violations = walk.get("structure_violations")
        if violations is None:
            first_gate = f"{walk['role']}_structure"
            blocked_walks.append(
                {
                    "position": position,
                    "role": walk["role"],
                    "range": list(walk["range"]),
                    "violations": ["production_structure_unavailable"],
                }
            )
            break
        if violations:
            if first_gate is None:
                first_gate = f"{walk['role']}_structure"
            blocked_walks.append(
                {
                    "position": position,
                    "role": walk["role"],
                    "range": list(walk["range"]),
                    "violations": list(violations),
                }
            )
            if first_gate == f"{walk['role']}_structure":
                break
    report_first_gate = candidate.get("first_rejection_gate")
    if report_first_gate != first_gate:
        raise ValueError(
            f"candidate {candidate_id} report gate mismatch: {report_first_gate!r} != {first_gate!r}"
        )
    first_block = blocked_walks[0] if blocked_walks else None
    if first_block is not None:
        report_violations = candidate.get(f"{first_block['role']}_structure_violations")
        if isinstance(report_violations, list) and list(report_violations) != first_block["violations"]:
            raise ValueError(f"candidate {candidate_id} report structure facts mismatch")

    current_partition = {
        "ranges": current_ranges,
        "lengths": [bounds[1] - bounds[0] + 1 for bounds in current_ranges],
        "source_layers": [str(unit.get("source_layer") or "") for unit in current_units],
        "directions": [_direction(unit) for unit in current_units],
    }
    candidate_partition = {
        "ranges": candidate_ranges,
        "lengths": [bounds[1] - bounds[0] + 1 for bounds in candidate_ranges],
        "boundary_after_segment_indices": [candidate_ranges[0][1], candidate_ranges[1][1]],
    }
    report_candidate = candidate.get("candidate_partition") or {}
    report_boundaries = report_candidate.get("boundaries")
    if isinstance(report_boundaries, list) and [int(value) for value in report_boundaries] != candidate_partition["boundary_after_segment_indices"]:
        raise ValueError(f"candidate {candidate_id} candidate boundaries mismatch")
    mechanical_boundaries = [
        {
            "endpoint_global_idx": bounds[1],
            "global_start": bounds[0],
            "global_end": bounds[1],
            "source_layer": "authoritative_current_partition",
            "partition": "current",
        }
        for bounds in current_ranges[:2]
    ]
    candidate_boundaries = [
        {
            "endpoint_global_idx": bounds[1],
            "global_start": bounds[0],
            "global_end": bounds[1],
            "partition": "candidate",
        }
        for bounds in candidate_ranges[:2]
    ]
    conflict = {
        "first_rejection_gate": first_gate,
        "violations": list(first_block["violations"] if first_block else []),
        "blocked_walks": blocked_walks,
        "report_candidate_accepted": bool(candidate.get("accepted")),
    }
    segment_views = [
        {
            "global_idx": int(row["global_idx"]),
            "t1": row.get("t1"),
            "t2": row.get("t2"),
            "p1": float(row.get("p1", 0.0)),
            "p2": float(row.get("p2", 0.0)),
            "low": float(row["low"]),
            "high": float(row["high"]),
            "direction": str(row.get("direction") or ""),
        }
        for row in context_segments
    ]
    return {
        "case_id": candidate_id,
        "main_range": main_range,
        "context_range": context_range,
        "outer_ranges": outer_ranges,
        "current_partition": current_partition,
        "candidate_partition": candidate_partition,
        "conflict": conflict,
        "blocked_walks": blocked_walks,
        "mechanical_walks": mechanical_walks,
        "mechanical_boundaries": mechanical_boundaries,
        "candidate_boundaries": candidate_boundaries,
        "detector_centers": flattened_centers,
        "segments": segment_views,
        "overlapping_case_ids": [],
        "annotation_seed": {
            "source": "not_loaded_until_after_mechanical_case_selection",
            "status": "pending_manual_seed",
            "boundary_after_segment_indices": list(candidate_partition["boundary_after_segment_indices"]),
        },
    }


def _detector_annotation(case: Mapping[str, Any]) -> dict[str, Any]:
    segment_ids = [int(row["global_idx"]) for row in case["segments"]]
    roles = {
        idx: {"global_idx": idx, "role": "unmarked", "center_id": None}
        for idx in segment_ids
    }
    manual_centers: list[dict[str, Any]] = []
    for center_id, center in enumerate(case.get("detector_centers") or []):
        core = [int(value) for value in center.get("core_member_global_indices") or []]
        extension = [int(value) for value in center.get("extension_global_indices") or []]
        manual_centers.append(
            {
                "center_id": int(center_id),
                "member_global_indices": sorted(set(core)),
                "extension_global_indices": sorted(set(extension)),
            }
        )
        for idx in core:
            if idx in roles:
                roles[idx] = {"global_idx": idx, "role": "center_member", "center_id": center_id}
        for idx in extension:
            if idx in roles:
                roles[idx] = {"global_idx": idx, "role": "center_extension", "center_id": center_id}
    main_start, main_end = [int(value) for value in case["main_range"]]
    boundaries = [int(value) for value in case["candidate_partition"]["boundary_after_segment_indices"]]
    scope = [main_start, main_end]
    return {
        "case_id": str(case["case_id"]),
        "range": list(scope),
        "scope": list(scope),
        "segment_roles": [roles[idx] for idx in segment_ids],
        "manual_centers": manual_centers,
        "boundary_after_segment_indices": boundaries,
        "walk_ranges": role_ui._derive_walk_ranges(scope, boundaries),
        "structure_judgement": "uncertain",
        "explanation": "",
        "confirmed": False,
        "timestamp": None,
    }


def _immutable_case_view(case: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "case_id": str(case["case_id"]),
        "range": list(case["main_range"]),
        "context_range": list(case["context_range"]),
        "outer_ranges": [list(value) for value in case["outer_ranges"]],
        "current_partition": json.loads(json.dumps(case["current_partition"])),
        "candidate_partition": json.loads(json.dumps(case["candidate_partition"])),
        "conflict": json.loads(json.dumps(case["conflict"])),
        "mechanical_walks": json.loads(json.dumps(case["mechanical_walks"])),
        "segments": json.loads(json.dumps(case["segments"])),
    }


def _validate_selected_report(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    if report.get("schema_version") != REPORT_SCHEMA:
        raise ValueError("rephase report schema不匹配")
    runner = report.get("runner")
    if not isinstance(runner, Mapping):
        raise ValueError("rephase report runner temporal provenance缺失")
    if (
        runner.get("as_of_root_idx") != AS_OF_ROOT_IDX
        or runner.get("classified_input_row_count") != AS_OF_ROOT_IDX
        or runner.get("mode") != "force_full_recompute"
        or runner.get("previous_state_used") is not False
    ):
        raise ValueError("rephase report runner未证明为5020全量无状态计算")
    if (
        runner.get("manual_loaded_after_production_call") is not True
        or runner.get("manual_json_passed_to_production") is not False
    ):
        raise ValueError("rephase report runner人工数据时序或生产隔离无效")
    temporal = report.get("temporal_safety")
    if not isinstance(temporal, Mapping) or (
        temporal.get("future_data_used_for_candidate_generation") is not False
        or temporal.get("manual_labels_attached_after_candidate_generation") is not True
        or temporal.get("production_partition_modified") is not False
    ):
        raise ValueError("rephase report temporal_safety未通过")
    candidates = report.get("candidates")
    if not isinstance(candidates, list):
        raise ValueError("rephase report candidates缺失")
    by_id: dict[str, Mapping[str, Any]] = {}
    for row in candidates:
        if not isinstance(row, Mapping) or row.get("candidate_id") is None:
            raise ValueError("rephase report存在无效candidate_id")
        candidate_id = str(row["candidate_id"])
        if not candidate_id or candidate_id in by_id:
            raise ValueError("rephase report candidate_id必须唯一")
        by_id[candidate_id] = row
    if set(EXPECTED_CANDIDATE_IDS) - set(by_id):
        missing = sorted(set(EXPECTED_CANDIDATE_IDS) - set(by_id))
        raise ValueError(f"rephase report缺少固定候选: {missing}")
    return {candidate_id: by_id[candidate_id] for candidate_id in EXPECTED_CANDIDATE_IDS}


def _build_mechanical_payload(
    report: Mapping[str, Any],
    *,
    analysis_payload: Mapping[str, Any],
    rephase_report_path: Path,
    root_prefix_rows: Sequence[Mapping[str, Any]],
    input_facts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    # Selection is intentionally completed before this function can receive a
    # manual payload.  The six IDs and report rows are immutable evidence.
    selected = _validate_selected_report(report)
    segment_by_idx = _normalise_segments(analysis_payload.get("l0") or [])
    authoritative_units = [
        dict(unit)
        for unit in analysis_payload.get("units") or []
        if isinstance(unit, Mapping)
    ]
    cases = [
        _make_mechanical_case(
            selected[candidate_id],
            authoritative_units=authoritative_units,
            segment_by_idx=segment_by_idx,
        )
        for candidate_id in EXPECTED_CANDIDATE_IDS
    ]
    ranges = [tuple(case["main_range"]) for case in cases]
    for case in cases:
        case["overlapping_case_ids"] = [
            other["case_id"]
            for other in cases
            if other["case_id"] != case["case_id"]
            and tuple(other["main_range"])[0] <= tuple(case["main_range"])[1]
            and tuple(case["main_range"])[0] <= tuple(other["main_range"])[1]
        ]
    for case in cases:
        case["default_annotation"] = _detector_annotation(case)
    manifest = [_immutable_case_view(case) for case in cases]
    manifest_hash = role_ui._manifest_hash(manifest)
    source = {
        "rephase_report": rephase_report_path.relative_to(ROOT).as_posix()
        if rephase_report_path.is_absolute() and str(rephase_report_path).startswith(str(ROOT))
        else str(rephase_report_path),
        "rephase_report_sha256": _sha256(rephase_report_path),
        "root_l0_sha256": hashlib.sha256(role_ui._canonical_json(list(root_prefix_rows))).hexdigest(),
        "manual_seed_json": MANUAL_SEED_PATH.relative_to(ROOT).as_posix(),
        "manual_seed_sha256": None,
        "manual_seed_role": "editable_boundaries_only_after_case_selection",
        "production_detector": {
            "legal": "_legal_simple_walk_candidate",
            "centers": "_detect_fixed_overlap_centers_in_rows(honor_connectors=True)",
            "structure": "_walk_structure_violations",
            "confirmation": "assess_formal_walk_confirmation",
        },
        "authoritative": {
            "entry_point": "chan_recursive_engine.pipeline.same_level_recursive.classify_same_level_authoritative",
            "force_full": True,
            "previous_state_used": False,
            "root_prefix_range": [1, AS_OF_ROOT_IDX],
            "classified_input_row_count": len(root_prefix_rows),
            "current_partition_agreement": True,
            "input_facts": dict(input_facts or {}),
        },
    }
    storage_material = role_ui._canonical_json(
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": manifest_hash,
            "root": source["root_l0_sha256"],
        }
    )
    payload = {
        "schema_version": SCHEMA_VERSION,
        "export_schema_version": EXPORT_SCHEMA,
        "title": "XAUUSD L0 三走势结构角色复核（6例）",
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "as_of_root_idx": AS_OF_ROOT_IDX,
        "domain": list(DOMAIN),
        "source": source,
        "selection": {
            "basis": "frozen_candidate_id_manifest_before_manual_load",
            "candidate_ids": list(EXPECTED_CANDIDATE_IDS),
            "expected_case_count": len(EXPECTED_CANDIDATE_IDS),
            "manual_influenced_selection": False,
        },
        "case_immutable_manifest": manifest,
        "case_immutable_manifest_sha256": manifest_hash,
        "storage_fingerprint": hashlib.sha256(storage_material).hexdigest()[:24],
        "rules": {
            "sample_role": "offline structure role questionnaire only; never a production rule",
            "center_extension": "included in effective member count",
            "connector_leave": "excluded from member-only DD/GG and effective count",
            "blocked_walk": "red background marks the first production structure-blocked candidate walk",
            "overlapping_cases": "each case owns independent annotation state",
        },
        "progress": {
            "total_cases": len(cases),
            "reviewed_cases": 0,
            "unreviewed_cases": len(cases),
            "complete": False,
        },
        "cases": cases,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    _validate_payload(payload)
    return payload


def _apply_manual_seed(payload: dict[str, Any], manual: Mapping[str, Any]) -> None:
    entries = _manual_entries(manual)
    for case in payload["cases"]:
        reconstructed = _manual_partition_for_window(entries, case["main_range"])
        annotation = case["default_annotation"]
        if reconstructed is None:
            case["annotation_seed"] = {
                "source": "manual_seed_json",
                "status": "unavailable_fallback_to_candidate_boundaries",
                "boundary_after_segment_indices": list(
                    case["candidate_partition"]["boundary_after_segment_indices"]
                ),
            }
            continue
        ranges, contributors = reconstructed
        boundaries = [int(ranges[0][1]), int(ranges[1][1])]
        annotation["boundary_after_segment_indices"] = boundaries
        annotation["walk_ranges"] = role_ui._derive_walk_ranges(annotation["scope"], boundaries)
        case["annotation_seed"] = {
            "source": "manual_seed_json",
            "status": "seeded_boundaries_only",
            "boundary_after_segment_indices": boundaries,
            "manual_segment_ids": [
                int(row["manual_segment_id"])
                for row in contributors
                if row.get("manual_segment_id") is not None
            ],
        }


def _validate_payload(payload: Mapping[str, Any]) -> None:
    config = _ui_config()
    role_ui._validate_generic_role_payload(
        payload,
        exact_walk_count=config.exact_walk_count,
        exact_boundary_count=config.exact_boundary_count,
        require_center_within_walks=config.require_center_within_walks,
    )
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("six-case role payload schema不匹配")
    if payload.get("export_schema_version") != EXPORT_SCHEMA:
        raise ValueError("six-case role export schema不匹配")
    if payload.get("as_of_root_idx") != AS_OF_ROOT_IDX or payload.get("domain") != list(DOMAIN):
        raise ValueError("six-case role root domain不匹配")
    selection = payload.get("selection")
    if (
        not isinstance(selection, Mapping)
        or selection.get("candidate_ids") != list(EXPECTED_CANDIDATE_IDS)
        or selection.get("expected_case_count") != len(EXPECTED_CANDIDATE_IDS)
        or selection.get("manual_influenced_selection") is not False
    ):
        raise ValueError("six-case fixed selection manifest无效")
    cases = payload.get("cases")
    if not isinstance(cases, list) or [case.get("case_id") for case in cases] != list(EXPECTED_CANDIDATE_IDS):
        raise ValueError("six-case role case集合不匹配")
    for case in cases:
        if not isinstance(case, Mapping):
            raise ValueError("six-case role case无效")
        if len(case.get("mechanical_walks") or []) != 3:
            raise ValueError("six-case role mechanical walks必须为三段")
        annotation = case.get("default_annotation")
        if not isinstance(annotation, Mapping) or "structure_judgement" not in annotation:
            raise ValueError("six-case role default annotation缺少structure_judgement")
    manifest = payload.get("case_immutable_manifest") or []
    if [item.get("case_id") for item in manifest] != list(EXPECTED_CANDIDATE_IDS):
        raise ValueError("six-case immutable manifest顺序或集合不匹配")


def _ui_config() -> role_ui.RoleReviewUiConfig:
    control = (
        '<label>结构判断 <select id="structureJudgement">'
        '<option value="uncertain">uncertain</option>'
        '<option value="manual_partition_valid_after_role_correction">'
        "manual_partition_valid_after_role_correction</option>"
        '<option value="manual_boundaries_need_adjustment">manual_boundaries_need_adjustment</option>'
        '<option value="production_conflict_confirmed">production_conflict_confirmed</option>'
        "</select></label>"
    )
    return role_ui.RoleReviewUiConfig(
        title="XAUUSD L0 三走势结构角色复核（6例）",
        payload_schema=SCHEMA_VERSION,
        export_schema=EXPORT_SCHEMA,
        domain=DOMAIN,
        case_count=len(EXPECTED_CANDIDATE_IDS),
        storage_namespace="chan_l0_three_walk_structure_role_v1_",
        download_filename="xauusd_l0_three_walk_structure_role_annotations_6.json",
        source_sha_field="rephase_report_sha256",
        source_display_field="rephase_report_sha256",
        annotation_keys=(
            "case_id",
            "range",
            "scope",
            "segment_roles",
            "manual_centers",
            "boundary_after_segment_indices",
            "walk_ranges",
            "structure_judgement",
            "explanation",
            "timestamp",
        ),
        structure_judgements=STRUCTURE_JUDGEMENTS,
        require_valid_walks=True,
        exact_walk_count=3,
        exact_boundary_count=2,
        require_center_within_walks=True,
        full_confirmation_validation=True,
        structure_judgement_control=control,
        payload_validator=_validate_payload,
        document_validator=validate_role_annotation_document,
    )


def make_role_annotation_document(
    payload: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    _validate_payload(payload)
    config = _ui_config()
    return role_ui.make_role_annotation_document_generic(
        payload,
        rows,
        exact_walk_count=config.exact_walk_count,
        exact_boundary_count=config.exact_boundary_count,
        require_center_within_walks=config.require_center_within_walks,
    )


def validate_role_annotation_document(
    document: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    _validate_payload(payload)
    config = _ui_config()
    return role_ui.validate_role_annotation_document_generic(
        document,
        payload,
        exact_walk_count=config.exact_walk_count,
        exact_boundary_count=config.exact_boundary_count,
        require_center_within_walks=config.require_center_within_walks,
    )


def render_role_annotation_html(payload: Mapping[str, Any]) -> str:
    return role_ui.render_role_annotation_html(payload, _ui_config())


def _build_payload(
    *,
    input_path: Path = INPUT_PATH,
    rephase_report_path: Path = REPHASE_REPORT_PATH,
    manual_path: Path | None = MANUAL_SEED_PATH,
    domain_end: int = AS_OF_ROOT_IDX,
) -> dict[str, Any]:
    if int(domain_end) != AS_OF_ROOT_IDX:
        raise ValueError("six-case review is frozen to root prefix 1..5020")

    # Fixed report selection occurs before any manual JSON read.
    report = _load_json(rephase_report_path)
    _validate_selected_report(report)

    root_rows, input_facts = _load_root_l0(input_path)
    classified_rows = root_rows[:AS_OF_ROOT_IDX]
    if len(classified_rows) != AS_OF_ROOT_IDX:
        raise ValueError("root L0 is shorter than the frozen 1..5020 prefix")
    from chan_recursive_engine.pipeline.same_level_recursive import (  # noqa: PLC0415
        classify_same_level_authoritative,
    )

    authoritative = classify_same_level_authoritative(
        classified_rows,
        symbol=SYMBOL,
        base_level="1M",
        algorithm_revision=ALGORITHM_REVISION,
        force_full=True,
    )
    production_report = authoritative.get("report") if isinstance(authoritative, Mapping) else None
    if not isinstance(production_report, Mapping):
        raise ValueError("authoritative classifier returned no report")
    analysis_payload, production_facts = _analysis_payload_from_authoritative(
        production_report,
        expected_input_count=len(classified_rows),
    )
    payload = _build_mechanical_payload(
        report,
        analysis_payload=analysis_payload,
        rephase_report_path=rephase_report_path,
        root_prefix_rows=classified_rows,
        input_facts={**input_facts, "production_facts": production_facts},
    )

    # Manual content is loaded only after the fixed six mechanical cases and
    # their immutable manifest have been built.
    if manual_path is not None:
        manual = _load_json(manual_path)
        _apply_manual_seed(payload, manual)
        payload["source"]["manual_seed_json"] = (
            manual_path.relative_to(ROOT).as_posix()
            if manual_path.is_absolute() and str(manual_path).startswith(str(ROOT))
            else str(manual_path)
        )
        payload["source"]["manual_seed_sha256"] = _sha256(manual_path)
    else:
        payload["source"]["manual_seed_json"] = None
        payload["source"]["manual_seed_sha256"] = None
    storage_material = role_ui._canonical_json(
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": payload["case_immutable_manifest_sha256"],
            "root": payload["source"]["root_l0_sha256"],
            "manual": payload["source"]["manual_seed_sha256"],
        }
    )
    payload["storage_fingerprint"] = hashlib.sha256(storage_material).hexdigest()[:24]
    _validate_payload(payload)
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, default=INPUT_PATH)
    parser.add_argument("--rephase-report", type=Path, default=REPHASE_REPORT_PATH)
    parser.add_argument("--manual", type=Path, default=MANUAL_SEED_PATH)
    parser.add_argument("--html-out", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args(argv)
    payload = _build_payload(
        input_path=args.input_json,
        rephase_report_path=args.rephase_report,
        manual_path=args.manual,
    )
    args.html_out.parent.mkdir(parents=True, exist_ok=True)
    args.html_out.write_text(render_role_annotation_html(payload), encoding="utf-8")
    print(
        f"output={args.html_out} schema={payload['schema_version']} cases={len(payload['cases'])} "
        f"manifest={payload['case_immutable_manifest_sha256']} bytes={args.html_out.stat().st_size}"
    )
    return 0


# ---------------------------------------------------------------------------
# Dispute decision v2
# ---------------------------------------------------------------------------
#
# The first implementation above used the generic role questionnaire.  The
# v2 page is deliberately independent: the production three-walk window and
# its single red disputed range are read-only, while the reviewer chooses one
# of four mutually exclusive decisions.  Keeping this implementation local to
# this diagnostic module also leaves the frozen nine-case renderer untouched.

SCHEMA_VERSION = "chan_l0_three_walk_dispute_review_v2"
EXPORT_SCHEMA = "chan_l0_three_walk_dispute_annotations_v2"
DISPUTE_SCHEMA_VERSION = SCHEMA_VERSION
DISPUTE_EXPORT_SCHEMA = EXPORT_SCHEMA
DISPUTE_CONDITIONS = ("A", "B", "C", "D")
CONDITIONS = DISPUTE_CONDITIONS
DISPUTE_DOWNLOAD_FILENAME = "xauusd_l0_three_walk_dispute_annotations_v2.json"
DISPUTE_STORAGE_NAMESPACE = "chan_l0_three_walk_dispute_v2_"

_DISPUTE_ANNOTATION_KEYS = (
    "case_id",
    "disputed_range",
    "decision",
    "split_after_segment_indices",
    "derived_split_ranges",
    "corrected_range",
    "segment_roles",
    "manual_centers",
    "explanation",
    "confirmed",
    "timestamp",
)
_DISPUTE_ROLE_VALUES = frozenset(
    {"center_member", "center_extension", "connector", "leave", "other", "uncertain", "unmarked"}
)
_DISPUTE_CENTER_ROLES = frozenset({"center_member", "center_extension"})


def _v2_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _v2_pair(value: Any, name: str) -> list[int]:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or any(isinstance(item, bool) or not isinstance(item, int) for item in value)
        or int(value[0]) > int(value[1])
    ):
        raise ValueError(f"{name}必须是有序整数范围")
    return [int(value[0]), int(value[1])]


def _v2_derived_walks(
    scope: Sequence[int],
    boundaries: Any,
    *,
    name: str,
) -> list[list[int]]:
    scope_pair = _v2_pair(scope, f"{name} scope")
    if not isinstance(boundaries, list) or boundaries != sorted(set(boundaries)):
        raise ValueError(f"{name}边界必须是有序去重数组")
    if any(
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < scope_pair[0]
        or value >= scope_pair[1]
        for value in boundaries
    ):
        raise ValueError(f"{name}边界超出范围")
    output: list[list[int]] = []
    cursor = scope_pair[0]
    for boundary in boundaries:
        output.append([cursor, int(boundary)])
        cursor = int(boundary) + 1
    output.append([cursor, scope_pair[1]])
    if any(
        end - start + 1 < 3 or (end - start + 1) % 2 == 0
        for start, end in output
    ):
        raise ValueError(f"{name}走势必须连续、奇数且不少于3段")
    return output


def _v2_empty_branch(annotation: Mapping[str, Any], branch: str) -> bool:
    if branch == "B":
        return (
            annotation.get("b_boundary_after_segment_indices") == []
            and annotation.get("b_walk_ranges") == []
        )
    if branch == "C":
        return (
            annotation.get("c_scope") is None
            and annotation.get("c_boundary_after_segment_indices") == []
            and annotation.get("c_walk_ranges") == []
        )
    raise ValueError(f"unknown dispute branch: {branch}")


def _v2_validate_centers_within_walks(
    centers: Mapping[int, Mapping[str, Any]],
    walks: Sequence[Sequence[int]],
) -> None:
    for center in centers.values():
        indices = [
            *center.get("member_global_indices", []),
            *center.get("extension_global_indices", []),
        ]
        if not indices:
            continue
        lower, upper = min(indices), max(indices)
        if not any(
            int(walk[0]) <= lower and upper <= int(walk[1])
            for walk in walks
        ):
            raise ValueError("center members must be contained in one editable walk")


def _v2_mechanical_ranges(case: Mapping[str, Any]) -> list[list[int]]:
    walks = case.get("mechanical_walks")
    if not isinstance(walks, list) or len(walks) != 3:
        raise ValueError("整窗机械走势必须恰好为3段")
    ranges = [_v2_pair(walk.get("range"), "mechanical walk range") for walk in walks]
    if ranges[0][0] != case["main_range"][0] or ranges[-1][1] != case["main_range"][1]:
        raise ValueError("机械三走势未覆盖完整main range")
    if any(left[1] + 1 != right[0] for left, right in zip(ranges, ranges[1:])):
        raise ValueError("机械三走势存在间隙或重叠")
    for bounds in ranges:
        length = bounds[1] - bounds[0] + 1
        if length < 3 or length % 2 == 0:
            raise ValueError("机械走势必须连续奇数且不少于3段")
    return ranges


def _v2_validate_annotation(annotation: Mapping[str, Any], case: Mapping[str, Any]) -> None:
    if not isinstance(annotation, Mapping) or set(annotation) != set(_DISPUTE_ANNOTATION_KEYS):
        raise ValueError("dispute annotation字段不匹配")
    case_id = case.get("case_id")
    if annotation.get("case_id") != case_id:
        raise ValueError("dispute annotation case_id不匹配")
    red_range = _v2_pair(case.get("disputed_red_range"), "case disputed_red_range")
    if annotation.get("red_range") != red_range:
        raise ValueError("dispute annotation red_range不匹配")
    main_range = _v2_pair(case.get("main_range"), "case main_range")
    context_range = _v2_pair(case.get("context_range"), "case context_range")
    if red_range[0] < main_range[0] or red_range[1] > main_range[1]:
        raise ValueError("disputed red range必须处在main range内")

    red_ids = set(range(red_range[0], red_range[1] + 1))
    role_rows = annotation.get("red_segment_roles")
    if not isinstance(role_rows, list) or [row.get("global_idx") for row in role_rows] != sorted(red_ids):
        raise ValueError("red_segment_roles必须只覆盖红色争议范围且保持顺序")
    role_by_index: dict[int, Mapping[str, Any]] = {}
    for row in role_rows:
        if not isinstance(row, Mapping) or set(row) != {"global_idx", "role", "center_id"}:
            raise ValueError("red segment role字段不匹配")
        index = row.get("global_idx")
        if isinstance(index, bool) or not isinstance(index, int) or index not in red_ids or index in role_by_index:
            raise ValueError("red segment role索引无效")
        if row.get("role") not in _DISPUTE_ROLE_VALUES:
            raise ValueError("red segment role值无效")
        role_by_index[index] = row

    centers = annotation.get("red_centers")
    if not isinstance(centers, list):
        raise ValueError("red_centers必须是数组")
    center_by_id: dict[int, Mapping[str, Any]] = {}
    for center in centers:
        if not isinstance(center, Mapping) or set(center) != {
            "center_id",
            "member_global_indices",
            "extension_global_indices",
        }:
            raise ValueError("red center字段不匹配")
        center_id = center.get("center_id")
        if isinstance(center_id, bool) or not isinstance(center_id, int) or center_id in center_by_id:
            raise ValueError("red center id无效")
        center_by_id[center_id] = center
        for field in ("member_global_indices", "extension_global_indices"):
            values = center.get(field)
            if (
                not isinstance(values, list)
                or values != sorted(set(values))
                or any(
                    isinstance(value, bool) or not isinstance(value, int) or value not in red_ids
                    for value in values
                )
            ):
                raise ValueError("red center成员索引无效")
        if set(center["member_global_indices"]) & set(center["extension_global_indices"]):
            raise ValueError("red center member与extension重叠")
    for index, row in role_by_index.items():
        role = row["role"]
        center_id = row["center_id"]
        if role in _DISPUTE_CENTER_ROLES:
            if isinstance(center_id, bool) or not isinstance(center_id, int) or center_id not in center_by_id:
                raise ValueError("red center role未绑定center")
        elif center_id is not None:
            raise ValueError("非center角色不能绑定center")
    for center_id, center in center_by_id.items():
        expected_member = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_member" and row["center_id"] == center_id
        )
        expected_extension = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_extension" and row["center_id"] == center_id
        )
        if center["member_global_indices"] != expected_member or center["extension_global_indices"] != expected_extension:
            raise ValueError("red center与segment role不一致")

    condition = annotation.get("condition")
    if condition not in DISPUTE_CONDITIONS:
        raise ValueError("dispute condition必须是A/B/C/D")
    b_boundaries = annotation.get("b_boundary_after_segment_indices")
    b_walks = annotation.get("b_walk_ranges")
    c_scope = annotation.get("c_scope")
    c_boundaries = annotation.get("c_boundary_after_segment_indices")
    c_walks = annotation.get("c_walk_ranges")
    if not isinstance(b_boundaries, list) or not isinstance(b_walks, list):
        raise ValueError("B条件字段必须是数组")
    if not isinstance(c_boundaries, list) or not isinstance(c_walks, list):
        raise ValueError("C条件字段必须是数组")
    if condition == "A":
        if not _v2_empty_branch(annotation, "B") or not _v2_empty_branch(annotation, "C"):
            raise ValueError("A与B/C条件字段互斥")
    elif condition == "B":
        if not b_boundaries or _v2_empty_branch(annotation, "B") or not _v2_empty_branch(annotation, "C"):
            raise ValueError("B条件字段不完整或与C互斥")
        expected = _v2_derived_walks(red_range, b_boundaries, name="B")
        _v2_validate_centers_within_walks(center_by_id, expected)
        if b_walks != expected:
            raise ValueError("B walk_ranges必须由红区切点派生")
    elif condition == "C":
        if not _v2_empty_branch(annotation, "B") or c_scope is None:
            raise ValueError("C条件字段不完整或与B互斥")
        c_scope_pair = _v2_pair(c_scope, "C scope")
        if c_scope_pair[0] < context_range[0] or c_scope_pair[1] > context_range[1]:
            raise ValueError("C scope必须落在context内")
        expected = _v2_derived_walks(c_scope_pair, c_boundaries, name="C")
        _v2_validate_centers_within_walks(center_by_id, expected)
        if c_walks != expected:
            raise ValueError("C walk_ranges必须由scope与切点派生")
        if c_scope_pair == red_range or c_walks == _v2_mechanical_ranges(case):
            raise ValueError("C范围必须与红区/机械三走势不同")
        if c_scope_pair[1] < red_range[0] or c_scope_pair[0] > red_range[1]:
            raise ValueError("C范围必须与红色争议范围交叠")
    else:  # D
        if not _v2_empty_branch(annotation, "B") or not _v2_empty_branch(annotation, "C"):
            raise ValueError("D与B/C条件字段互斥")

    if not isinstance(annotation.get("explanation"), str) or len(annotation["explanation"]) > 4000:
        raise ValueError("dispute explanation无效")
    if not isinstance(annotation.get("confirmed"), bool):
        raise ValueError("dispute confirmed必须是布尔值")
    if annotation["confirmed"] and condition != "D" and any(
        row["role"] == "unmarked" for row in role_rows
    ):
        raise ValueError("确认A/B/C前必须完成红区角色标注")
    timestamp = annotation.get("timestamp")
    if timestamp is not None and not isinstance(timestamp, str):
        raise ValueError("dispute timestamp无效")


def _v2_validate_payload(payload: Mapping[str, Any]) -> None:
    if not isinstance(payload, Mapping):
        raise ValueError("dispute payload必须是对象")
    if payload.get("schema_version") != SCHEMA_VERSION or payload.get("export_schema_version") != EXPORT_SCHEMA:
        raise ValueError("dispute payload schema不匹配")
    if payload.get("as_of_root_idx") != AS_OF_ROOT_IDX or payload.get("domain") != list(DOMAIN):
        raise ValueError("dispute payload必须冻结在root 1..5020")
    selection = payload.get("selection")
    if (
        not isinstance(selection, Mapping)
        or selection.get("candidate_ids") != list(EXPECTED_CANDIDATE_IDS)
        or selection.get("expected_case_count") != len(EXPECTED_CANDIDATE_IDS)
        or selection.get("manual_influenced_selection") is not False
    ):
        raise ValueError("dispute fixed selection manifest无效")
    runner = payload.get("runner")
    if (
        not isinstance(runner, Mapping)
        or runner.get("as_of_root_idx") != AS_OF_ROOT_IDX
        or runner.get("classified_input_row_count") != AS_OF_ROOT_IDX
        or runner.get("mode") != "force_full_recompute"
        or runner.get("previous_state_used") is not False
    ):
        raise ValueError("dispute runner必须是5020全量无状态")
    temporal = payload.get("temporal_safety")
    if (
        not isinstance(temporal, Mapping)
        or temporal.get("future_data_used_for_candidate_generation") is not False
        or temporal.get("manual_labels_attached_after_candidate_generation") is not True
        or temporal.get("production_partition_modified") is not False
    ):
        raise ValueError("dispute temporal_safety无效")
    cases = payload.get("cases")
    if not isinstance(cases, list) or [case.get("case_id") for case in cases] != list(EXPECTED_CANDIDATE_IDS):
        raise ValueError("dispute必须按固定顺序包含6例")
    manifest = payload.get("case_immutable_manifest")
    if not isinstance(manifest, list) or [item.get("case_id") for item in manifest] != list(EXPECTED_CANDIDATE_IDS):
        raise ValueError("dispute immutable manifest不完整")
    if payload.get("case_immutable_manifest_sha256") != role_ui._manifest_hash(manifest):
        raise ValueError("dispute immutable manifest hash无效")
    manifest_by_id = {item.get("case_id"): item for item in manifest}
    for case in cases:
        if not isinstance(case, Mapping):
            raise ValueError("dispute case无效")
        case_id = case.get("case_id")
        main_range = _v2_pair(case.get("main_range"), "case main_range")
        context_range = _v2_pair(case.get("context_range"), "case context_range")
        if manifest_by_id.get(case_id, {}).get("range") != main_range:
            raise ValueError("dispute case range与manifest不一致")
        if case.get("disputed_red_range") != case.get("red_range"):
            raise ValueError("dispute red range字段不一致")
        red_range = _v2_pair(case.get("disputed_red_range"), "case disputed_red_range")
        blocked_walks = case.get("blocked_walks")
        if (
            not isinstance(blocked_walks, list)
            or len(blocked_walks) != 1
            or not isinstance(blocked_walks[0], Mapping)
            or _v2_pair(blocked_walks[0].get("range"), "blocked walk range") != red_range
        ):
            raise ValueError("dispute red range must equal the unique blocked walk")
        if red_range[0] < main_range[0] or red_range[1] > main_range[1] or context_range[0] > main_range[0] or context_range[1] < main_range[1]:
            raise ValueError("dispute case范围层级无效")
        _v2_mechanical_ranges(case)
        window = case.get("mechanical_window")
        if not isinstance(window, Mapping) or window.get("read_only") is not True or window.get("range") != main_range:
            raise ValueError("dispute mechanical window必须只读")
        if window.get("walks") != case.get("mechanical_walks"):
            raise ValueError("dispute mechanical window与机械走势不一致")
        segments = case.get("segments")
        if not isinstance(segments, list) or [row.get("global_idx") for row in segments] != list(range(context_range[0], context_range[1] + 1)):
            raise ValueError("dispute case segments必须连续覆盖context")
        _v2_validate_annotation(case.get("default_annotation"), case)


def _validate_payload(payload: Mapping[str, Any]) -> None:
    """Public six-case entry point; keep it on the v2 strict contract."""
    _v2_validate_payload(payload)


def _v2_reviewed(annotation: Mapping[str, Any], case: Mapping[str, Any]) -> bool:
    try:
        _v2_validate_annotation(annotation, case)
    except (TypeError, ValueError, KeyError):
        return False
    return annotation.get("confirmed") is True


def _v2_make_document(
    payload: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    _v2_validate_payload(payload)
    cases = payload["cases"]
    expected_by_id = {case["case_id"]: case for case in cases}
    supplied: dict[str, Mapping[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, Mapping) or row.get("case_id") not in expected_by_id or row["case_id"] in supplied:
            raise ValueError("dispute export case未知或重复")
        supplied[row["case_id"]] = row
    output_cases: list[dict[str, Any]] = []
    for case in cases:
        annotation = supplied.get(case["case_id"], case["default_annotation"])
        _v2_validate_annotation(annotation, case)
        output_cases.append(_v2_copy(annotation))
    reviewed = sum(_v2_reviewed(annotation, case) for annotation, case in zip(output_cases, cases))
    return {
        "schema_version": EXPORT_SCHEMA,
        "source": _v2_copy(payload["source"]),
        "case_immutable_manifest": _v2_copy(payload["case_immutable_manifest"]),
        "case_immutable_manifest_sha256": payload["case_immutable_manifest_sha256"],
        "progress": {
            "total_cases": len(output_cases),
            "reviewed_cases": reviewed,
            "unreviewed_cases": len(output_cases) - reviewed,
            "complete": reviewed == len(output_cases),
        },
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "cases": output_cases,
    }


def _v2_validate_document(document: Mapping[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
    _v2_validate_payload(payload)
    expected_keys = {
        "schema_version",
        "source",
        "case_immutable_manifest",
        "case_immutable_manifest_sha256",
        "progress",
        "exported_at",
        "cases",
    }
    if set(document) != expected_keys or document.get("schema_version") != EXPORT_SCHEMA:
        raise ValueError("dispute export顶层或schema不匹配")
    if document.get("source") != payload.get("source") or document.get("case_immutable_manifest") != payload.get("case_immutable_manifest") or document.get("case_immutable_manifest_sha256") != payload.get("case_immutable_manifest_sha256"):
        raise ValueError("dispute export冻结源或manifest被修改")
    if not isinstance(document.get("exported_at"), str):
        raise ValueError("dispute export exported_at无效")
    cases = document.get("cases")
    expected_cases = payload["cases"]
    if not isinstance(cases, list) or [row.get("case_id") for row in cases] != [case["case_id"] for case in expected_cases]:
        raise ValueError("dispute export case集合不完整或顺序错误")
    for annotation, case in zip(cases, expected_cases):
        _v2_validate_annotation(annotation, case)
    progress = document.get("progress")
    reviewed = sum(_v2_reviewed(annotation, case) for annotation, case in zip(cases, expected_cases))
    if (
        not isinstance(progress, Mapping)
        or set(progress) != {"total_cases", "reviewed_cases", "unreviewed_cases", "complete"}
        or progress.get("total_cases") != len(cases)
        or progress.get("reviewed_cases") != reviewed
        or progress.get("unreviewed_cases") != len(cases) - reviewed
        or progress.get("complete") is not (reviewed == len(cases))
    ):
        raise ValueError("dispute export progress无效")
    return dict(document)


def _v2_segment_map(case: Mapping[str, Any]) -> dict[int, Mapping[str, Any]]:
    rows = case.get("segments")
    if not isinstance(rows, list):
        raise ValueError("case segments must be a list")
    output: dict[int, Mapping[str, Any]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("case segment row is invalid")
        index = row.get("global_idx")
        if isinstance(index, bool) or not isinstance(index, int) or index in output:
            raise ValueError("case segment indices must be unique integers")
        output[index] = row
    return output


def _v2_center_envelope(
    center: Mapping[str, Any],
    segment_by_idx: Mapping[int, Mapping[str, Any]],
) -> tuple[float, float]:
    indices = [
        *center.get("member_global_indices", []),
        *center.get("extension_global_indices", []),
    ]
    if not 3 <= len(indices) <= 8:
        raise ValueError("A center must contain 3..8 member+extension segments")
    rows = [segment_by_idx.get(index) for index in indices]
    if any(row is None for row in rows):
        raise ValueError("A center segment is outside the case")
    try:
        lows = [float(row["low"]) for row in rows if row is not None]
        highs = [float(row["high"]) for row in rows if row is not None]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("A center segment low/high is unavailable") from exc
    if not lows or not highs or any(not math.isfinite(value) for value in [*lows, *highs]):
        raise ValueError("A center segment low/high is unavailable")
    return min(lows), max(highs)


def _v2_validate_annotation(
    annotation: Mapping[str, Any],
    case: Mapping[str, Any],
) -> None:
    if not isinstance(annotation, Mapping) or set(annotation) != set(_DISPUTE_ANNOTATION_KEYS):
        raise ValueError("dispute annotation keys do not match v2 contract")
    if annotation.get("case_id") != case.get("case_id"):
        raise ValueError("dispute annotation case_id does not match")
    disputed = _v2_pair(case.get("disputed_red_range"), "case disputed range")
    if annotation.get("disputed_range") != disputed:
        raise ValueError("dispute annotation disputed_range does not match")
    context = _v2_pair(case.get("context_range"), "case context range")
    if disputed[0] < context[0] or disputed[1] > context[1]:
        raise ValueError("dispute range must be inside context")

    segment_by_idx = _v2_segment_map(case)
    expected_indices = list(range(disputed[0], disputed[1] + 1))
    roles = annotation.get("segment_roles")
    if not isinstance(roles, list) or [row.get("global_idx") for row in roles] != expected_indices:
        raise ValueError("segment_roles must cover disputed_range in order")
    role_by_index: dict[int, Mapping[str, Any]] = {}
    for row in roles:
        if not isinstance(row, Mapping) or set(row) != {"global_idx", "role", "center_id"}:
            raise ValueError("segment role keys are invalid")
        index = row.get("global_idx")
        if (
            isinstance(index, bool)
            or not isinstance(index, int)
            or index not in expected_indices
            or index in role_by_index
            or row.get("role") not in _DISPUTE_ROLE_VALUES
        ):
            raise ValueError("segment role is invalid")
        role_by_index[index] = row

    centers = annotation.get("manual_centers")
    if not isinstance(centers, list):
        raise ValueError("manual_centers must be a list")
    center_by_id: dict[int, Mapping[str, Any]] = {}
    assigned: set[int] = set()
    for center in centers:
        if not isinstance(center, Mapping) or set(center) != {
            "center_id",
            "member_global_indices",
            "extension_global_indices",
        }:
            raise ValueError("manual center keys are invalid")
        center_id = center.get("center_id")
        if isinstance(center_id, bool) or not isinstance(center_id, int) or center_id in center_by_id:
            raise ValueError("manual center id is invalid")
        center_by_id[center_id] = center
        for field in ("member_global_indices", "extension_global_indices"):
            values = center.get(field)
            if (
                not isinstance(values, list)
                or any(isinstance(value, bool) or not isinstance(value, int) for value in values)
                or values != sorted(values)
                or len(values) != len(set(values))
                or any(value not in expected_indices for value in values)
            ):
                raise ValueError("manual center members are invalid")
        member = set(center["member_global_indices"])
        extension = set(center["extension_global_indices"])
        if member & extension or (member | extension) & assigned:
            raise ValueError("manual center members overlap")
        assigned.update(member | extension)

    for index, row in role_by_index.items():
        role = row["role"]
        center_id = row["center_id"]
        if role in _DISPUTE_CENTER_ROLES:
            if isinstance(center_id, bool) or not isinstance(center_id, int) or center_id not in center_by_id:
                raise ValueError("center role must bind a manual center")
        elif center_id is not None:
            raise ValueError("non-center role cannot bind a manual center")
    for center_id, center in center_by_id.items():
        expected_member = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_member" and row["center_id"] == center_id
        )
        expected_extension = sorted(
            index
            for index, row in role_by_index.items()
            if row["role"] == "center_extension" and row["center_id"] == center_id
        )
        if center["member_global_indices"] != expected_member or center["extension_global_indices"] != expected_extension:
            raise ValueError("manual center does not match segment_roles")

    decision = annotation.get("decision")
    if decision not in DISPUTE_CONDITIONS:
        raise ValueError("decision must be A/B/C/D")
    split_points = annotation.get("split_after_segment_indices")
    split_ranges = annotation.get("derived_split_ranges")
    if (
        not isinstance(split_points, list)
        or any(isinstance(value, bool) or not isinstance(value, int) for value in split_points)
        or split_points != sorted(split_points)
        or len(split_points) != len(set(split_points))
        or any(value < disputed[0] or value >= disputed[1] for value in split_points)
        or not isinstance(split_ranges, list)
    ):
        raise ValueError("split fields are invalid")
    if split_points:
        try:
            expected_split_ranges = _v2_derived_walks(disputed, split_points, name="B")
        except ValueError:
            if annotation.get("confirmed") is True or split_ranges:
                raise
            expected_split_ranges = []
        if split_ranges not in ([], expected_split_ranges):
            raise ValueError("derived_split_ranges must be derived from split points")
    elif split_ranges:
        raise ValueError("derived_split_ranges requires split points")

    corrected = annotation.get("corrected_range")
    if corrected is not None:
        corrected = _v2_pair(corrected, "corrected range")
        if corrected[0] < context[0] or corrected[1] > context[1]:
            raise ValueError("corrected range must be inside context")
        if corrected[1] < disputed[0] or corrected[0] > disputed[1] or corrected == disputed:
            raise ValueError("corrected range must overlap and differ from disputed range")

    if decision == "A":
        if split_points or split_ranges or corrected is not None:
            raise ValueError("A cannot contain B/C fields")
        if annotation.get("confirmed") is True:
            if any(row["role"] == "unmarked" for row in roles):
                raise ValueError("A confirmation requires every disputed segment to be marked")
            if not center_by_id:
                raise ValueError("A confirmation requires at least one manual center")
            envelopes = []
            for center in center_by_id.values():
                envelopes.append(_v2_center_envelope(center, segment_by_idx))
            for left_index, left in enumerate(envelopes):
                for right in envelopes[left_index + 1 :]:
                    if max(left[0], right[0]) <= min(left[1], right[1]):
                        raise ValueError("A manual center DD/GG ranges overlap")
    elif decision == "B":
        if corrected is not None or any(row["role"] != "unmarked" for row in roles) or center_by_id:
            raise ValueError("B permits only split fields and unmarked roles")
        if annotation.get("confirmed") is True:
            if not split_points:
                raise ValueError("B confirmation requires at least one split point")
            if not split_ranges:
                raise ValueError("B confirmation requires valid derived split ranges")
    elif decision == "C":
        if split_points or split_ranges or any(row["role"] != "unmarked" for row in roles) or center_by_id:
            raise ValueError("C permits only corrected_range and unmarked roles")
        if annotation.get("confirmed") is True:
            if corrected is None:
                raise ValueError("C confirmation requires corrected_range")
            length = corrected[1] - corrected[0] + 1
            if length < 3 or length % 2 == 0:
                raise ValueError("C corrected_range must be an odd range of at least 3 segments")
    else:
        if split_points or split_ranges or corrected is not None or any(row["role"] != "unmarked" for row in roles) or center_by_id:
            raise ValueError("D cannot contain A/B/C fields")

    if not isinstance(annotation.get("explanation"), str) or len(annotation["explanation"]) > 4000:
        raise ValueError("dispute explanation is invalid")
    if not isinstance(annotation.get("confirmed"), bool):
        raise ValueError("dispute confirmed must be boolean")
    timestamp = annotation.get("timestamp")
    if timestamp is not None and not isinstance(timestamp, str):
        raise ValueError("dispute timestamp is invalid")


def _v2_apply_manual_seed(payload: dict[str, Any], manual: Mapping[str, Any]) -> None:
    entries = _manual_entries(manual)
    for case in payload["cases"]:
        annotation = case["default_annotation"]
        reconstructed = _manual_partition_for_window(entries, case["main_range"])
        red_start, red_end = case["disputed_red_range"]
        if reconstructed is None:
            case["annotation_seed"] = {
                "source": "manual_seed_json",
                "status": "unavailable_no_exact_window",
                "red_range": [red_start, red_end],
            }
            continue
        ranges, contributors = reconstructed
        boundaries = [int(row[1]) for row in ranges[:-1] if red_start <= int(row[1]) < red_end]
        try:
            red_walks = _v2_derived_walks([red_start, red_end], boundaries, name="manual B")
        except ValueError:
            boundaries = []
            red_walks = []
        if red_walks and boundaries:
            annotation["decision"] = "B"
            annotation["split_after_segment_indices"] = boundaries
            annotation["derived_split_ranges"] = red_walks
            status = "seeded_red_range_boundaries"
        else:
            annotation["decision"] = "D"
            annotation["split_after_segment_indices"] = []
            annotation["derived_split_ranges"] = []
            status = "unavailable_red_range_boundary_fallback_to_D"
        case["annotation_seed"] = {
            "source": "manual_seed_json",
            "status": status,
            "red_range": [red_start, red_end],
            "split_after_segment_indices": list(boundaries),
            "manual_segment_ids": [
                int(row["manual_segment_id"])
                for row in contributors
                if row.get("manual_segment_id") is not None
            ],
        }


def _apply_manual_seed(payload: dict[str, Any], manual: Mapping[str, Any]) -> None:
    """Keep the established diagnostic hook name on the v2 payload."""
    _v2_apply_manual_seed(payload, manual)


def _v2_immutable_case_view(case: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "case_id": str(case["case_id"]),
        "range": list(case["main_range"]),
        "context_range": list(case["context_range"]),
        "outer_ranges": _v2_copy(case["outer_ranges"]),
        "disputed_red_range": list(case["disputed_red_range"]),
        "mechanical_window": _v2_copy(case["mechanical_window"]),
        "current_partition": _v2_copy(case["current_partition"]),
        "candidate_partition": _v2_copy(case["candidate_partition"]),
        "conflict": _v2_copy(case["conflict"]),
        "mechanical_walks": _v2_copy(case["mechanical_walks"]),
        "segments": _v2_copy(case["segments"]),
    }


def _v2_build_mechanical_payload(
    report: Mapping[str, Any],
    *,
    analysis_payload: Mapping[str, Any],
    rephase_report_path: Path,
    root_prefix_rows: Sequence[Mapping[str, Any]],
    input_facts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    selected = _validate_selected_report(report)
    segment_by_idx = _normalise_segments(analysis_payload.get("l0") or [])
    authoritative_units = [dict(unit) for unit in analysis_payload.get("units") or [] if isinstance(unit, Mapping)]
    cases: list[dict[str, Any]] = []
    for candidate_id in EXPECTED_CANDIDATE_IDS:
        case = _make_mechanical_case(
            selected[candidate_id],
            authoritative_units=authoritative_units,
            segment_by_idx=segment_by_idx,
        )
        blocked = case.get("blocked_walks") or []
        if len(blocked) != 1:
            raise ValueError(f"candidate {candidate_id}必须有唯一disputed red range")
        red_range = _v2_pair(blocked[0].get("range"), f"candidate {candidate_id} red range")
        case["disputed_red_range"] = red_range
        case["red_range"] = list(red_range)
        case["mechanical_window"] = {
            "range": list(case["main_range"]),
            "walks": _v2_copy(case["mechanical_walks"]),
            "read_only": True,
        }
        cases.append(case)
    for case in cases:
        case["overlapping_case_ids"] = [
            other["case_id"]
            for other in cases
            if other["case_id"] != case["case_id"]
            and tuple(other["main_range"])[0] <= tuple(case["main_range"])[1]
            and tuple(case["main_range"])[0] <= tuple(other["main_range"])[1]
        ]
        red_start, red_end = case["disputed_red_range"]
        case["default_annotation"] = {
            "case_id": str(case["case_id"]),
            "disputed_range": [red_start, red_end],
            "decision": "D",
            "split_after_segment_indices": [],
            "derived_split_ranges": [],
            "corrected_range": None,
            "segment_roles": [
                {"global_idx": idx, "role": "unmarked", "center_id": None}
                for idx in range(red_start, red_end + 1)
            ],
            "manual_centers": [],
            "explanation": "",
            "confirmed": False,
            "timestamp": None,
        }
    manifest = [_v2_immutable_case_view(case) for case in cases]
    manifest_hash = role_ui._manifest_hash(manifest)
    report_path = (
        rephase_report_path.relative_to(ROOT).as_posix()
        if rephase_report_path.is_absolute() and str(rephase_report_path).startswith(str(ROOT))
        else str(rephase_report_path)
    )
    source = {
        "rephase_report": report_path,
        "rephase_report_sha256": _sha256(rephase_report_path),
        "root_l0_sha256": hashlib.sha256(role_ui._canonical_json(list(root_prefix_rows))).hexdigest(),
        "manual_seed_json": MANUAL_SEED_PATH.relative_to(ROOT).as_posix(),
        "manual_seed_sha256": None,
        "manual_seed_role": "editable_dispute_fields_only_after_case_selection",
        "production_detector": {
            "legal": "_legal_simple_walk_candidate",
            "centers": "_detect_fixed_overlap_centers_in_rows(honor_connectors=True)",
            "structure": "_walk_structure_violations",
            "confirmation": "assess_formal_walk_confirmation",
        },
        "authoritative": {
            "entry_point": "chan_recursive_engine.pipeline.same_level_recursive.classify_same_level_authoritative",
            "force_full": True,
            "previous_state_used": False,
            "root_prefix_range": [1, AS_OF_ROOT_IDX],
            "classified_input_row_count": len(root_prefix_rows),
            "current_partition_agreement": True,
            "input_facts": dict(input_facts or {}),
        },
    }
    storage_material = role_ui._canonical_json(
        {"schema_version": SCHEMA_VERSION, "manifest": manifest_hash, "root": source["root_l0_sha256"]}
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "export_schema_version": EXPORT_SCHEMA,
        "title": "XAUUSD L0 红色争议走势裁决（6例）",
        "symbol": SYMBOL,
        "base_level": BASE_LEVEL,
        "as_of_root_idx": AS_OF_ROOT_IDX,
        "domain": list(DOMAIN),
        "source": source,
        "selection": {
            "basis": "frozen_candidate_id_manifest_before_manual_load",
            "candidate_ids": list(EXPECTED_CANDIDATE_IDS),
            "expected_case_count": len(EXPECTED_CANDIDATE_IDS),
            "manual_influenced_selection": False,
        },
        "runner": {
            "as_of_root_idx": AS_OF_ROOT_IDX,
            "classified_input_row_count": len(root_prefix_rows),
            "mode": "force_full_recompute",
            "previous_state_used": False,
            "manual_loaded_after_production_call": True,
            "manual_json_passed_to_production": False,
        },
        "temporal_safety": {
            "future_data_used_for_candidate_generation": False,
            "manual_labels_attached_after_candidate_generation": True,
            "production_partition_modified": False,
        },
        "case_immutable_manifest": manifest,
        "case_immutable_manifest_sha256": manifest_hash,
        "storage_fingerprint": hashlib.sha256(storage_material).hexdigest()[:24],
        "rules": {
            "mechanical_window": "the entire three-walk candidate is read-only",
            "disputed_red_range": "exactly one production-blocked walk per case",
            "A": "disputed red range is one complete legal L0; roles/centers are editable",
            "B": "red-range split points derive continuous odd walks of at least 3 segments",
            "C": "one context-contained odd corrected range overlaps and differs from red range",
            "D": "uncertain; no decision-specific fields",
            "conditions": "A/B/C/D are mutually exclusive",
        },
        "progress": {
            "total_cases": len(cases),
            "reviewed_cases": 0,
            "unreviewed_cases": len(cases),
            "complete": False,
        },
        "cases": cases,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _build_payload(
    *,
    input_path: Path = INPUT_PATH,
    rephase_report_path: Path = REPHASE_REPORT_PATH,
    manual_path: Path | None = MANUAL_SEED_PATH,
    domain_end: int = AS_OF_ROOT_IDX,
) -> dict[str, Any]:
    if int(domain_end) != AS_OF_ROOT_IDX:
        raise ValueError("dispute review is frozen to root prefix 1..5020")
    report = _load_json(rephase_report_path)
    _validate_selected_report(report)
    root_rows, input_facts = _load_root_l0(input_path)
    classified_rows = root_rows[:AS_OF_ROOT_IDX]
    if len(classified_rows) != AS_OF_ROOT_IDX:
        raise ValueError("root L0 is shorter than the frozen 1..5020 prefix")
    from chan_recursive_engine.pipeline.same_level_recursive import classify_same_level_authoritative

    authoritative = classify_same_level_authoritative(
        classified_rows,
        symbol=SYMBOL,
        base_level="1M",
        algorithm_revision=ALGORITHM_REVISION,
        force_full=True,
    )
    production_report = authoritative.get("report") if isinstance(authoritative, Mapping) else None
    if not isinstance(production_report, Mapping):
        raise ValueError("authoritative classifier returned no report")
    analysis_payload, production_facts = _analysis_payload_from_authoritative(
        production_report,
        expected_input_count=len(classified_rows),
    )
    payload = _v2_build_mechanical_payload(
        report,
        analysis_payload=analysis_payload,
        rephase_report_path=rephase_report_path,
        root_prefix_rows=classified_rows,
        input_facts={**input_facts, "production_facts": production_facts},
    )
    if manual_path is not None:
        manual = _load_json(manual_path)
        _v2_apply_manual_seed(payload, manual)
        payload["source"]["manual_seed_json"] = (
            manual_path.relative_to(ROOT).as_posix()
            if manual_path.is_absolute() and str(manual_path).startswith(str(ROOT))
            else str(manual_path)
        )
        payload["source"]["manual_seed_sha256"] = _sha256(manual_path)
    else:
        payload["source"]["manual_seed_json"] = None
        payload["source"]["manual_seed_sha256"] = None
    storage_material = role_ui._canonical_json(
        {
            "schema_version": SCHEMA_VERSION,
            "manifest": payload["case_immutable_manifest_sha256"],
            "root": payload["source"]["root_l0_sha256"],
            "manual": payload["source"]["manual_seed_sha256"],
        }
    )
    payload["storage_fingerprint"] = hashlib.sha256(storage_material).hexdigest()[:24]
    _v2_validate_payload(payload)
    return payload


def _v2_replace_once(text: str, target: str, replacement: str) -> str:
    count = text.count(target)
    if count != 1:
        raise ValueError(f"dispute HTML placeholder {target!r} expected once, got {count}")
    return text.replace(target, replacement, 1)


DISPUTE_HTML_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__DISPUTE_TITLE__</title>
<style>
:root{--bg:#07111d;--panel:#0d1b2a;--line:#2a4861;--text:#e7f0f8;--muted:#9db2c4;--red:#ef4444;--blue:#60a5fa;--green:#67e8a4;--pink:#f472b6;--manual:#fbbf24;--bad:#ff8d9c;--ok:#67e8a4}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:"Times New Roman",KaiTi,"楷体",serif}button,input,select,textarea{font:14px "Times New Roman",KaiTi,"楷体",serif;background:#102438;color:var(--text);border:1px solid #365a76;border-radius:7px;padding:6px 8px}button{cursor:pointer}header{position:sticky;top:0;z-index:10;background:#081522f2;border-bottom:1px solid var(--line);padding:10px 14px}h1{font-size:20px;margin:0 0 8px}.toolbar,.conditionbar,.rolebar,.branchbar{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.grow{flex:1}.saved,.hint{color:var(--muted);font-size:12px;line-height:1.55}.primary{border-color:var(--manual);color:var(--manual)}main{padding:12px 14px}.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px;margin-bottom:10px}.casebar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.numeric,svg text{font-family:"Times New Roman",serif}#viewport{width:100%;height:min(62vh,650px);min-height:400px;overflow-x:auto;overflow-y:hidden;background:#06131f;border-radius:8px;cursor:grab}#viewport.dragging{cursor:grabbing}#chart{display:block;height:100%;min-height:400px}.bottom{display:grid;grid-template-columns:minmax(300px,450px) 1fr;gap:10px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}.field{display:flex;align-items:center;gap:6px}.field input{min-width:0;width:100%}.taglist{display:flex;gap:5px;flex-wrap:wrap;margin-top:7px}.tag{border:1px solid #28455d;border-radius:6px;padding:4px 6px;font-size:12px}.tag button{padding:1px 5px;margin-left:4px}.rolebar button.active{border-color:var(--manual);color:var(--manual)}textarea{width:100%;min-height:68px;resize:vertical}.status-ok{color:var(--ok)}.status-bad{color:var(--bad)}#selectionInfo,#roleCounts{font-size:12px;color:var(--muted);line-height:1.5}@media(max-width:980px){.bottom{grid-template-columns:1fr}.grid{grid-template-columns:1fr}#viewport{height:56vh}}
</style></head>
<body><header><h1>__DISPUTE_HEADING__</h1><div class="toolbar"><button id="prevCase">上一例</button><button id="nextCase">下一例</button><label>跳转 <input id="caseJump" size="16" placeholder="case id / 范围"></label><button id="jumpCase">跳转</button><label>缩放 <input id="zoom" type="range" min="8" max="90" value="28"></label><button id="zoomOut">缩小</button><button id="zoomIn">放大</button><button id="fit">适合窗口</button><label><input id="prices" type="checkbox" checked> 显示端点价格</label><label><input id="segIds" type="checkbox" checked> 显示 seg 序号</label><span class="grow"></span><span id="progress" class="numeric">已完成 0/__DISPUTE_CASE_COUNT__</span><span id="saved" class="saved"></span><button id="exportDispute" class="primary">导出 dispute 标注</button><label>导入结果<input id="importDispute" type="file" accept="application/json" hidden></label></div></header>
<main><section class="panel"><div id="casebar" class="casebar"></div><div id="viewport"><svg id="chart" aria-label="L0 红色争议走势裁决图"></svg></div><div class="hint">蓝色虚线是整窗三走势的生产划分（只读）；红色半透明区是本例唯一 disputed red range，只允许在该红区标注角色/center。绿色是B红区内切点，粉色是C context切点。</div><div class="hint">A：整窗合法，只标红区角色/center；B：红区内重新切分；C：context内不同且与红区交叠的奇数走势；D：不确定。</div></section>
<section class="panel"><div class="conditionbar"><label>裁决条件 <select id="condition"><option value="D">D · 不确定</option><option value="A">A · 整窗合法</option><option value="B">B · 红区内切分</option><option value="C">C · context重划</option></select></label><span id="conditionHint" class="hint"></span></div><div class="rolebar"><span>红区角色：</span><button data-role="center_member">center_member</button><button data-role="center_extension">center_extension</button><button data-role="connector">connector</button><button data-role="leave">leave</button><button data-role="other">other</button><button data-role="uncertain">uncertain</button><button data-role="unmarked">未标</button><label>绑定 center <select id="centerSelect"></select></label><button id="addCenter">新增 center</button><button id="deleteCenter">删除 center</button></div><div id="selectionInfo"></div><div id="roleCounts"></div><div id="centerList" class="taglist"></div><button id="confirmCase" class="primary">确认本例</button><span id="confirmationStatus" class="hint"></span></section>
<section class="bottom"><div class="panel"><div class="branchbar"><b>B 红区内切点</b><input id="bBoundaryInput" inputmode="numeric" size="10" placeholder="after seg"><button id="addBBoundary">添加B切点</button></div><div id="bBoundaryList" class="taglist"></div><div id="bWalkRanges" class="hint"></div><div class="branchbar"><b>C context范围</b><label>起 <input id="cScopeStart" inputmode="numeric"></label><label>止 <input id="cScopeEnd" inputmode="numeric"></label></div><div class="branchbar"><input id="cBoundaryInput" inputmode="numeric" size="10" placeholder="after seg"><button id="addCBoundary">添加C切点</button></div><div id="cBoundaryList" class="taglist"></div><div id="cWalkRanges" class="hint"></div></div><div class="panel"><div id="summary"></div><label>裁决说明<textarea id="explanation" maxlength="4000" placeholder="记录为什么选择A/B/C/D以及红区角色依据"></textarea></label><div id="annotationStatus" class="hint"></div></div></section></main>
<script id="role-data" type="application/json">__DISPUTE_PAYLOAD__</script><script>
const data=JSON.parse(document.getElementById('role-data').textContent);const PAYLOAD_SCHEMA='__DISPUTE_SCHEMA__';const EXPORT_SCHEMA='__DISPUTE_EXPORT_SCHEMA__';const FROZEN_REPORT_SHA='__DISPUTE_REPORT_SHA__';const FROZEN_MANIFEST_SHA='__DISPUTE_MANIFEST_SHA__';const STORAGE_NAMESPACE='__DISPUTE_STORAGE_NAMESPACE__';const DOWNLOAD_FILENAME='__DISPUTE_DOWNLOAD_FILENAME__';const CASE_COUNT=__DISPUTE_CASE_COUNT__;const CONDITIONS=new Set(__DISPUTE_CONDITIONS__);const ROLE_VALUES=new Set(__DISPUTE_ROLE_VALUES__);const CENTER_ROLES=new Set(['center_member','center_extension']);const ANNOTATION_KEYS=__DISPUTE_ANNOTATION_KEYS__;const cases=data.cases||[];const caseById=new Map(cases.map(item=>[item.case_id,item]));const storageKey=STORAGE_NAMESPACE+data.storage_fingerprint;let currentIndex=0;let zoomPx=28;let dragging=false;let dragX=0;let scrollStart=0;let selected=new Set();
function $(id){return document.getElementById(id)}function isRecord(value){return value!==null&&typeof value==='object'&&!Array.isArray(value)}function strictInteger(value){return typeof value==='number'&&Number.isSafeInteger(value)}function clone(value){return JSON.parse(JSON.stringify(value))}function same(a,b){if(a===b)return true;if(typeof a!==typeof b||a===null||b===null)return false;if(Array.isArray(a))return Array.isArray(b)&&a.length===b.length&&a.every((v,i)=>same(v,b[i]));if(isRecord(a)&&isRecord(b)){const ak=Object.keys(a).sort(),bk=Object.keys(b).sort();return same(ak,bk)&&ak.every(key=>same(a[key],b[key]))}return false}function exactKeys(object,keys){return isRecord(object)&&same(Object.keys(object).sort(),keys.slice().sort())}function pair(value,name){if(!Array.isArray(value)||value.length!==2||!strictInteger(value[0])||!strictInteger(value[1])||value[0]>value[1])throw new Error(name+'范围无效');return [value[0],value[1]]}function rangesFrom(scope,boundaries,name){const s=pair(scope,name+' scope');if(!Array.isArray(boundaries)||!same(boundaries,[...boundaries].sort((a,b)=>a-b).filter((v,i,a)=>i===0||v!==a[i-1]))||boundaries.some(v=>!strictInteger(v)||v<s[0]||v>=s[1]))throw new Error(name+'切点无效');const out=[];let cursor=s[0];for(const cut of boundaries){out.push([cursor,cut]);cursor=cut+1}out.push([cursor,s[1]]);for(const walk of out){const n=walk[1]-walk[0]+1;if(n<3||n%2===0)throw new Error(name+'走势必须连续奇数且不少于3段')}return out}function redIds(item){const red=pair(item.disputed_red_range,'red');return Array.from({length:red[1]-red[0]+1},(_,i)=>red[0]+i)}function mechanicalRanges(item){if(!Array.isArray(item.mechanical_walks)||item.mechanical_walks.length!==3)throw new Error('mechanical walks必须3段');const out=item.mechanical_walks.map(w=>pair(w.range,'mechanical'));if(out[0][0]!==item.main_range[0]||out[2][1]!==item.main_range[1]||out[0][1]+1!==out[1][0]||out[1][1]+1!==out[2][0])throw new Error('mechanical window不连续');return out}
function validateAnnotation(annotation,item){if(!isRecord(annotation)||!exactKeys(annotation,ANNOTATION_KEYS))throw new Error('dispute annotation字段不完整');if(annotation.case_id!==item.case_id||!same(annotation.red_range,item.disputed_red_range))throw new Error('dispute annotation身份或red range不匹配');const red=pair(item.disputed_red_range,'red'),ids=redIds(item),rows=annotation.red_segment_roles;if(!Array.isArray(rows)||rows.length!==ids.length||!same(rows.map(row=>row.global_idx),ids))throw new Error('红区角色必须完整覆盖red range');const roleMap=new Map();for(const row of rows){if(!exactKeys(row,['global_idx','role','center_id'])||!strictInteger(row.global_idx)||!ids.includes(row.global_idx)||roleMap.has(row.global_idx)||!ROLE_VALUES.has(row.role))throw new Error('red role无效');roleMap.set(row.global_idx,row)}const centers=annotation.red_centers;if(!Array.isArray(centers))throw new Error('red centers无效');const centerMap=new Map();for(const center of centers){if(!exactKeys(center,['center_id','member_global_indices','extension_global_indices'])||!strictInteger(center.center_id)||centerMap.has(center.center_id))throw new Error('red center无效');for(const field of ['member_global_indices','extension_global_indices'])if(!Array.isArray(center[field])||!same(center[field],[...center[field]].sort((a,b)=>a-b).filter((v,i,a)=>i===0||v!==a[i-1]))||center[field].some(v=>!strictInteger(v)||!ids.includes(v)))throw new Error('red center成员无效');if(center.member_global_indices.some(v=>center.extension_global_indices.includes(v)))throw new Error('red center member/extension重叠');centerMap.set(center.center_id,center)}for(const row of rows)if(CENTER_ROLES.has(row.role)){if(!strictInteger(row.center_id)||!centerMap.has(row.center_id))throw new Error('center role未绑定')}else if(row.center_id!==null)throw new Error('非center role不能绑定')}for(const [centerId,center] of centerMap){const members=rows.filter(row=>row.role==='center_member'&&row.center_id===centerId).map(row=>row.global_idx).sort((a,b)=>a-b),extensions=rows.filter(row=>row.role==='center_extension'&&row.center_id===centerId).map(row=>row.global_idx).sort((a,b)=>a-b);if(!same(center.member_global_indices,members)||!same(center.extension_global_indices,extensions))throw new Error('center与red role不一致')}if(!CONDITIONS.has(annotation.condition))throw new Error('condition必须是A/B/C/D');const emptyB=annotation.b_boundary_after_segment_indices.length===0&&annotation.b_walk_ranges.length===0,emptyC=annotation.c_scope===null&&annotation.c_boundary_after_segment_indices.length===0&&annotation.c_walk_ranges.length===0;if(annotation.condition==='A'||annotation.condition==='D'){if(!emptyB||!emptyC)throw new Error('条件字段互斥')}else if(annotation.condition==='B'){if(emptyB||!emptyC||!same(annotation.b_walk_ranges,rangesFrom(red,annotation.b_boundary_after_segment_indices,'B')))throw new Error('B条件字段无效')}else{if(!emptyB||annotation.c_scope===null)throw new Error('C条件字段无效');const scope=pair(annotation.c_scope,'C');if(scope[0]<item.context_range[0]||scope[1]>item.context_range[1]||!same(annotation.c_walk_ranges,rangesFrom(scope,annotation.c_boundary_after_segment_indices,'C')))throw new Error('C走势无效');if(scope[0]>red[1]||scope[1]<red[0]||same(scope,red)||same(annotation.c_walk_ranges,mechanicalRanges(item)))throw new Error('C必须与red交叠且不同')}if(typeof annotation.explanation!=='string'||annotation.explanation.length>4000||typeof annotation.confirmed!=='boolean'||(annotation.confirmed&&annotation.condition!=='D'&&rows.some(row=>row.role==='unmarked'))||(annotation.timestamp!==null&&typeof annotation.timestamp!=='string'))throw new Error('dispute annotation值无效')}
function validateConfirmedCase(annotation,item){validateAnnotation(annotation,item)}function validatePayload(){if(data.schema_version!==PAYLOAD_SCHEMA||data.export_schema_version!==EXPORT_SCHEMA||!same(data.domain,[1,5020])||data.source.rephase_report_sha256!==FROZEN_REPORT_SHA||data.case_immutable_manifest_sha256!==FROZEN_MANIFEST_SHA||!Array.isArray(data.cases)||data.cases.length!==CASE_COUNT)throw new Error('冻结dispute payload无效');const ids=new Set();for(const item of data.cases){if(!isRecord(item)||ids.has(item.case_id)||!same(item.red_range,item.disputed_red_range)||item.mechanical_window.read_only!==true)throw new Error('dispute case机械事实无效');ids.add(item.case_id);mechanicalRanges(item);validateConfirmedCase(item.default_annotation,item)}if(ids.size!==CASE_COUNT)throw new Error('dispute case数量不完整')}
let states=new Map(cases.map(item=>[item.case_id,clone(item.default_annotation)]));function currentCase(){return cases[currentIndex]||null}function currentState(){const item=currentCase();return item?states.get(item.case_id):null}function reviewed(annotation){if(!annotation||annotation.confirmed!==true)return false;const item=caseById.get(annotation.case_id);if(!item)return false;try{validateConfirmedCase(annotation,item);return annotation.condition==='D'||annotation.red_segment_roles.every(row=>row.role!=='unmarked')}catch(error){return false}}function makeDocument(){const output=cases.map(item=>clone(states.get(item.case_id)));const done=output.filter(reviewed).length;return {schema_version:EXPORT_SCHEMA,source:clone(data.source),case_immutable_manifest:clone(data.case_immutable_manifest),case_immutable_manifest_sha256:data.case_immutable_manifest_sha256,progress:{total_cases:output.length,reviewed_cases:done,unreviewed_cases:output.length-done,complete:done===output.length},exported_at:new Date().toISOString(),cases:output}}function validateDocument(object){if(!isRecord(object)||!exactKeys(object,['schema_version','source','case_immutable_manifest','case_immutable_manifest_sha256','progress','exported_at','cases'])||object.schema_version!==EXPORT_SCHEMA||!same(object.source,data.source)||!same(object.case_immutable_manifest,data.case_immutable_manifest)||object.case_immutable_manifest_sha256!==FROZEN_MANIFEST_SHA||!Array.isArray(object.cases)||object.cases.length!==cases.length)throw new Error('导入dispute JSON顶层或冻结源无效');const seen=new Set();for(const annotation of object.cases){if(!isRecord(annotation)||seen.has(annotation.case_id)||!caseById.has(annotation.case_id))throw new Error('导入case集合不完整');seen.add(annotation.case_id);validateConfirmedCase(annotation,caseById.get(annotation.case_id))}if(seen.size!==cases.length)throw new Error('导入case集合不完整');const progress=object.progress,done=object.cases.filter(reviewed).length;if(!isRecord(progress)||!exactKeys(progress,['total_cases','reviewed_cases','unreviewed_cases','complete'])||progress.total_cases!==cases.length||progress.reviewed_cases!==done||progress.unreviewed_cases!==cases.length-done||progress.complete!==(done===cases.length))throw new Error('导入progress无效');return object}
function showError(message){$('annotationStatus').textContent=message;$('saved').textContent='结果已拒绝';$('annotationStatus').className='hint status-bad'}function touch(annotation){annotation.confirmed=false;annotation.timestamp=new Date().toISOString()}function syncCenters(annotation){for(const center of annotation.red_centers){center.member_global_indices=annotation.red_segment_roles.filter(row=>row.role==='center_member'&&row.center_id===center.center_id).map(row=>row.global_idx).sort((a,b)=>a-b);center.extension_global_indices=annotation.red_segment_roles.filter(row=>row.role==='center_extension'&&row.center_id===center.center_id).map(row=>row.global_idx).sort((a,b)=>a-b)}}function addLine(parent,label,value){const line=document.createElement('div'),b=document.createElement('b'),span=document.createElement('span');b.textContent=label+'：';span.textContent=String(value);line.append(b,span);parent.append(line)}function roleOf(annotation,index){return annotation.red_segment_roles.find(row=>row.global_idx===index)||{role:'unmarked',center_id:null}}function roleColor(role){return ({center_member:'#68e8f9',center_extension:'#34d399',connector:'#f59e0b',leave:'#c084fc',other:'#8aa5bb',uncertain:'#fb7185',unmarked:'#526b7e'})[role]||'#8aa5bb'}
function draw(){const item=currentCase(),annotation=currentState();if(!item||!annotation)return;const viewport=$('viewport'),svg=$('chart'),rows=item.segments,start=item.context_range[0],end=item.context_range[1],x0=60,width=Math.max(viewport.clientWidth-12,Math.round((end-start+1)*zoomPx+140)),height=Math.max(400,viewport.clientHeight||520),values=rows.flatMap(row=>[row.p1,row.p2,row.low,row.high]).filter(value=>typeof value==='number'&&Number.isFinite(value));let lo=Math.min(...values),hi=Math.max(...values);if(!Number.isFinite(lo)||!Number.isFinite(hi)){lo=0;hi=1}const pad=(hi-lo)*.08||1;lo-=pad;hi+=pad;const top=34,bottom=74,x=index=>x0+(index-start)*zoomPx,y=price=>top+(hi-price)/(hi-lo)*(height-top-bottom);svg.setAttribute('width',width);svg.setAttribute('height',height);svg.style.width=width+'px';svg.style.height=height+'px';svg.replaceChildren();const red=item.disputed_red_range;svg.append(svgEl('rect',{x:x(red[0]),y:top,width:Math.max(1,x(red[1]+1)-x(red[0])),height:height-top-bottom,fill:'#ef4444',opacity:.16}));for(const row of rows){const role=roleOf(annotation,row.global_idx),line=svgEl('line',{x1:x(row.global_idx),y1:y(row.p1),x2:x(row.global_idx+1),y2:y(row.p2),stroke:roleColor(role.role),'stroke-width':selected.has(row.global_idx)?6:role.role==='unmarked'?2.2:4,opacity:row.global_idx>=red[0]&&row.global_idx<=red[1]?1:.55});line.dataset.segIndex=String(row.global_idx);line.addEventListener('click',event=>{if(row.global_idx<red[0]||row.global_idx>red[1]){showError('只允许选择红色争议范围内的seg');return}if(event.shiftKey){if(selected.has(row.global_idx))selected.delete(row.global_idx);else selected.add(row.global_idx)}else selected=new Set([row.global_idx]);updateSelection();draw()});svg.append(line)}for(const walk of item.mechanical_walks){const bx=x(walk.range[1]+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#60a5fa','stroke-width':1.2,'stroke-dasharray':'4 4'}))}for(const cut of annotation.b_boundary_after_segment_indices){const bx=x(cut+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#67e8a4','stroke-width':2,'stroke-dasharray':'7 3'}))}for(const cut of annotation.c_boundary_after_segment_indices){const bx=x(cut+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#f472b6','stroke-width':2,'stroke-dasharray':'2 3'}))}const labels=document.createElementNS('http://www.w3.org/2000/svg','g');if($('segIds').checked)for(const row of rows)labels.append(svgEl('text',{x:x(row.global_idx+.5),y:height-20,fill:'#e5f1fb','font-size':zoomPx>=20?11:9,'text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},row.global_idx));if($('prices').checked&&rows.length){labels.append(svgEl('text',{x:x(rows[0].global_idx),y:y(rows[0].p1)-8,fill:'#ffe0a3','font-size':10,'text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(rows[0].p1).toFixed(2)));for(const row of rows)labels.append(svgEl('text',{x:x(row.global_idx+1),y:y(row.p2)+(row.p2>=row.p1?-8:16),fill:row.p2>=row.p1?'#baf8d3':'#ffc7cf','font-size':10,'text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(row.p2).toFixed(2)))}svg.append(labels)}
function svgEl(name,attrs,text){const node=document.createElementNS('http://www.w3.org/2000/svg',name);for(const [key,value] of Object.entries(attrs||{}))node.setAttribute(key,String(value));if(text!==undefined)node.textContent=String(text);return node}function updateSelection(){const values=Array.from(selected).sort((a,b)=>a-b);$('selectionInfo').textContent=values.length?'已选择红区seg：'+values.join(', '):'尚未选择红区seg；点击线段，Shift+点击多选'}function updateRoleCounts(){const counts={center_member:0,center_extension:0,connector:0,leave:0,other:0,uncertain:0,unmarked:0};for(const row of currentState().red_segment_roles)counts[row.role]+=1;$('roleCounts').textContent='红区角色计数：'+Object.entries(counts).map(([key,value])=>key+' '+value).join(' · ')}function renderCenters(){const annotation=currentState(),select=$('centerSelect');select.replaceChildren();const empty=document.createElement('option');empty.value='';empty.textContent='请选择center';select.append(empty);for(const center of annotation.red_centers){const option=document.createElement('option');option.value=String(center.center_id);option.textContent='C'+center.center_id+'（成员 '+center.member_global_indices.length+' / 延伸 '+center.extension_global_indices.length+'）';select.append(option)}const list=$('centerList');list.replaceChildren();for(const center of annotation.red_centers){const tag=document.createElement('span');tag.className='tag';tag.textContent='C'+center.center_id+' member['+center.member_global_indices.join(',')+'] extension['+center.extension_global_indices.join(',')+']';list.append(tag)}}function renderBranches(){const annotation=currentState();$('condition').value=annotation.condition;$('bWalkRanges').textContent='B walks：'+annotation.b_walk_ranges.map(v=>v[0]+'–'+v[1]).join('，');$('cScopeStart').value=annotation.c_scope?annotation.c_scope[0]:'';$('cScopeEnd').value=annotation.c_scope?annotation.c_scope[1]:'';$('cWalkRanges').textContent='C walks：'+annotation.c_walk_ranges.map(v=>v[0]+'–'+v[1]).join('，');const b=$('bBoundaryList');b.replaceChildren();for(const cut of annotation.b_boundary_after_segment_indices){const tag=document.createElement('span');tag.className='tag';tag.textContent='after '+cut;b.append(tag)}const c=$('cBoundaryList');c.replaceChildren();for(const cut of annotation.c_boundary_after_segment_indices){const tag=document.createElement('span');tag.className='tag';tag.textContent='after '+cut;c.append(tag)}}function updateSummary(){const item=currentCase(),box=$('summary');box.replaceChildren();addLine(box,'机械整窗',item.main_range[0]+'–'+item.main_range[1]+'（只读三走势）');addLine(box,'disputed red range',item.disputed_red_range[0]+'–'+item.disputed_red_range[1]);addLine(box,'机械长度',item.mechanical_walks.map(w=>w.range[1]-w.range[0]+1).join(' / '));addLine(box,'原冲突',item.conflict.first_rejection_gate+' · '+(item.conflict.violations||[]).join(', '));addLine(box,'重叠案例',(item.overlapping_case_ids||[]).join(', ')||'无');const hint=document.createElement('div');hint.className='hint';hint.textContent='report '+FROZEN_REPORT_SHA.slice(0,12)+'… · manifest '+FROZEN_MANIFEST_SHA.slice(0,12)+'…';box.append(hint)}function render(){const item=currentCase(),annotation=currentState();if(!item)return;$('casebar').textContent='第 '+(currentIndex+1)+'/'+cases.length+' 例 · '+item.case_id+' · 整窗 '+item.main_range[0]+'–'+item.main_range[1]+' · red '+item.disputed_red_range[0]+'–'+item.disputed_red_range[1];draw();renderCenters();renderBranches();updateSelection();updateRoleCounts();updateSummary();const done=Array.from(states.values()).filter(reviewed).length;$('progress').textContent='已完成 '+done+'/'+cases.length;$('annotationStatus').textContent=reviewed(annotation)?'本例已确认并计入进度':annotation.confirmed?'已确认但当前条件/红区标注未通过':'请选择A/B/C/D并完成需要的字段';$('annotationStatus').className='hint '+(reviewed(annotation)?'status-ok':'');$('confirmationStatus').textContent=annotation.confirmed?'当前已确认；编辑会自动取消确认':'当前未确认'}
function parseIntText(value){return /^-?\d+$/.test(value.trim())?Number.parseInt(value.trim(),10):null}function applyRole(role){const annotation=currentState();if(!selected.size){showError('请先选择红区seg');return}let centerId=null;if(CENTER_ROLES.has(role)){centerId=parseIntText($('centerSelect').value);if(centerId===null||!annotation.red_centers.some(c=>c.center_id===centerId)){showError('center角色必须先选择center');return}}for(const row of annotation.red_segment_roles)if(selected.has(row.global_idx)){row.role=role;row.center_id=centerId}syncCenters(annotation);touch(annotation);save();render()}function changeCondition(){const annotation=currentState();annotation.condition=$('condition').value;touch(annotation);save();render()}function addBoundary(branch){const annotation=currentState(),input=parseIntText($(branch==='B'?'bBoundaryInput':'cBoundaryInput').value);if(input===null){showError('请输入整数切点');return}if(branch==='B'){if(input<annotation.red_range[0]||input>=annotation.red_range[1]){showError('B切点必须在red range内部');return}annotation.b_boundary_after_segment_indices=Array.from(new Set(annotation.b_boundary_after_segment_indices.concat([input]))).sort((a,b)=>a-b);annotation.condition='B';try{annotation.b_walk_ranges=rangesFrom(annotation.red_range,annotation.b_boundary_after_segment_indices,'B')}catch(error){annotation.b_boundary_after_segment_indices=annotation.b_boundary_after_segment_indices.filter(v=>v!==input);showError(error.message);return}}else{const start=parseIntText($('cScopeStart').value),end=parseIntText($('cScopeEnd').value);if(start===null||end===null||start>end){showError('C scope无效');return}annotation.c_scope=[start,end];if(input<start||input>=end){showError('C切点必须在C scope内部');return}annotation.c_boundary_after_segment_indices=Array.from(new Set(annotation.c_boundary_after_segment_indices.concat([input]))).sort((a,b)=>a-b);annotation.condition='C';try{annotation.c_walk_ranges=rangesFrom(annotation.c_scope,annotation.c_boundary_after_segment_indices,'C')}catch(error){annotation.c_boundary_after_segment_indices=annotation.c_boundary_after_segment_indices.filter(v=>v!==input);showError(error.message);return}}touch(annotation);save();render()}function setCScope(){const annotation=currentState(),start=parseIntText($('cScopeStart').value),end=parseIntText($('cScopeEnd').value);if(start===null||end===null||start>end){showError('C scope无效');return}annotation.c_scope=[start,end];annotation.c_boundary_after_segment_indices=[];annotation.c_walk_ranges=[];annotation.condition='C';try{annotation.c_walk_ranges=rangesFrom(annotation.c_scope,[],'C')}catch(error){showError(error.message);return}touch(annotation);save();render()}function confirmCurrent(){const annotation=currentState();if(annotation.confirmed){annotation.confirmed=false;annotation.timestamp=new Date().toISOString();save();render();return}try{const candidate=clone(annotation);candidate.confirmed=true;validateConfirmedCase(candidate,currentCase())}catch(error){showError('确认失败：'+String(error&&error.message||error));return}annotation.confirmed=true;annotation.timestamp=new Date().toISOString();save();render()}function move(delta){currentIndex=(currentIndex+delta+cases.length)%cases.length;selected=new Set();render()}function fit(){const item=currentCase(),usable=Math.max(120,$('viewport').clientWidth-90);zoomPx=Math.max(8,Math.min(90,usable/Math.max(1,item.context_range[1]-item.context_range[0]+1)));$('zoom').value=Math.round(zoomPx);$('viewport').scrollLeft=0;draw()}function save(){try{const doc=makeDocument();validateDocument(doc);localStorage.setItem(storageKey,JSON.stringify(doc));$('saved').textContent='已保存 '+new Date().toLocaleTimeString();return true}catch(error){showError('保存失败：'+String(error&&error.message||error));return false}}function load(){try{const raw=localStorage.getItem(storageKey);if(raw){const doc=JSON.parse(raw);validateDocument(doc);states=new Map(doc.cases.map(a=>[a.case_id,clone(a)]))}}catch(error){showError('本地标注已拒绝：'+String(error&&error.message||error))}}function exportDispute(){try{const doc=makeDocument();validateDocument(doc);const blob=new Blob([JSON.stringify(doc,null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=DOWNLOAD_FILENAME;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(error){showError('导出失败：'+String(error&&error.message||error))}}async function importDispute(file){try{const doc=JSON.parse(await file.text());validateDocument(doc);states=new Map(doc.cases.map(a=>[a.case_id,clone(a)]));localStorage.setItem(storageKey,JSON.stringify(doc));render()}catch(error){showError('导入失败：'+String(error&&error.message||error))}}validatePayload();load();$('prevCase').addEventListener('click',()=>move(-1));$('nextCase').addEventListener('click',()=>move(1));$('jumpCase').addEventListener('click',()=>{const query=$('caseJump').value.trim(),target=cases.find(item=>item.case_id===query||String(item.main_range[0])+'-'+String(item.main_range[1])===query);if(target){currentIndex=cases.findIndex(item=>item.case_id===target.case_id);selected=new Set();render()}else showError('未找到case')});$('zoom').addEventListener('input',event=>{zoomPx=event.target.valueAsNumber;draw()});$('zoomIn').addEventListener('click',()=>{zoomPx=Math.min(90,zoomPx+3);$('zoom').value=Math.round(zoomPx);draw()});$('zoomOut').addEventListener('click',()=>{zoomPx=Math.max(8,zoomPx-3);$('zoom').value=Math.round(zoomPx);draw()});$('fit').addEventListener('click',fit);for(const id of ['prices','segIds'])$(id).addEventListener('change',draw);$('condition').addEventListener('change',changeCondition);document.querySelectorAll('[data-role]').forEach(button=>button.addEventListener('click',()=>applyRole(button.dataset.role)));$('addCenter').addEventListener('click',()=>{const annotation=currentState();const next=annotation.red_centers.length?Math.max(...annotation.red_centers.map(c=>c.center_id))+1:0;annotation.red_centers.push({center_id:next,member_global_indices:[],extension_global_indices:[]});touch(annotation);save();render();$('centerSelect').value=String(next)});$('deleteCenter').addEventListener('click',()=>{const annotation=currentState(),id=parseIntText($('centerSelect').value);if(id===null){showError('请选择center');return}annotation.red_centers=annotation.red_centers.filter(c=>c.center_id!==id);for(const row of annotation.red_segment_roles)if(row.center_id===id){row.role='unmarked';row.center_id=null}syncCenters(annotation);touch(annotation);save();render()});$('addBBoundary').addEventListener('click',()=>addBoundary('B'));$('addCBoundary').addEventListener('click',()=>addBoundary('C'));$('cScopeStart').addEventListener('change',setCScope);$('cScopeEnd').addEventListener('change',setCScope);$('explanation').addEventListener('input',()=>{const annotation=currentState();annotation.explanation=$('explanation').value.slice(0,4000);touch(annotation);save()});$('confirmCase').addEventListener('click',confirmCurrent);$('exportDispute').addEventListener('click',exportDispute);$('importDispute').addEventListener('change',event=>{const file=event.target.files&&event.target.files[0];if(file)importDispute(file);event.target.value=''});const viewport=$('viewport');viewport.addEventListener('mousedown',event=>{if(event.target&&event.target.dataset&&event.target.dataset.segIndex!==undefined)return;dragging=true;dragX=event.clientX;scrollStart=viewport.scrollLeft;viewport.classList.add('dragging')});window.addEventListener('mousemove',event=>{if(!dragging)return;viewport.scrollLeft=scrollStart-(event.clientX-dragX)});window.addEventListener('mouseup',()=>{dragging=false;viewport.classList.remove('dragging')});viewport.addEventListener('wheel',event=>{if(event.shiftKey){viewport.scrollLeft+=event.deltaY;event.preventDefault();return}event.preventDefault();const old=zoomPx,mouse=event.clientX-viewport.getBoundingClientRect().left,anchor=(viewport.scrollLeft+mouse)/old;zoomPx=Math.max(8,Math.min(90,zoomPx*(event.deltaY<0?1.14:.88)));$('zoom').value=Math.round(zoomPx);draw();viewport.scrollLeft=anchor*zoomPx-mouse});window.addEventListener('resize',draw);render();
</script></body></html>'''


def _v2_prepare_dispute_template(template: str) -> str:
    """Make the two embedded v2-only fragments single-use placeholders."""
    replacements = (
        (
            "const CASE_COUNT=__DISPUTE_CASE_COUNT__;",
            "const CASE_COUNT=__DISPUTE_JS_CASE_COUNT__;",
        ),
        (
            "else if(annotation.condition==='B'){if(emptyB||!emptyC||!same(annotation.b_walk_ranges,rangesFrom(red,annotation.b_boundary_after_segment_indices,'B')))throw new Error('B条件字段无效')}",
            "else if(annotation.condition==='B'){if(!annotation.b_boundary_after_segment_indices.length||emptyB||!emptyC||!same(annotation.b_walk_ranges,rangesFrom(red,annotation.b_boundary_after_segment_indices,'B')))throw new Error('B条件字段无效')}",
        ),
    )
    output = template
    for source, replacement in replacements:
        if output.count(source) != 1:
            raise ValueError(f"dispute template fragment expected once: {source[:60]!r}")
        output = output.replace(source, replacement, 1)

    role_loop_start = output.find("for(const row of rows)if(CENTER_ROLES.has(row.role)){")
    role_loop_end = output.find("for(const [centerId,center] of centerMap)", role_loop_start)
    if role_loop_start < 0 or role_loop_end < 0:
        raise ValueError("dispute template center-role loop not found")
    role_loop = (
        "for(const row of rows){"
        "if(CENTER_ROLES.has(row.role)){"
        "if(!strictInteger(row.center_id)||!centerMap.has(row.center_id))throw new Error('center role binding invalid');"
        "}else if(row.center_id!==null){"
        "throw new Error('non-center role cannot bind center');"
        "}}"
    )
    output = output[:role_loop_start] + role_loop + output[role_loop_end:]

    annotation_marker = "function validateAnnotation("
    if output.count(annotation_marker) != 1:
        raise ValueError("dispute template validateAnnotation marker not found once")
    center_helper = (
        "function validateCentersWithinWalks(centerMap,walks){"
        "for(const center of centerMap.values()){"
        "const indices=[...center.member_global_indices,...center.extension_global_indices];"
        "if(!indices.length)continue;"
        "const lower=Math.min(...indices),upper=Math.max(...indices);"
        "if(!walks.some(walk=>walk[0]<=lower&&upper<=walk[1]))"
        "throw new Error('center members must be contained in one editable walk');"
        "}}"
    )
    output = output.replace(annotation_marker, center_helper + annotation_marker, 1)

    b_start = output.find("else if(annotation.condition==='B'){")
    b_end = output.find("else{", b_start)
    if b_start < 0 or b_end < 0:
        raise ValueError("dispute template B branch not found")
    b_branch = (
        "else if(annotation.condition==='B'){"
        "const derivedB=rangesFrom(red,annotation.b_boundary_after_segment_indices,'B');"
        "if(!annotation.b_boundary_after_segment_indices.length||emptyB||!emptyC||!same(annotation.b_walk_ranges,derivedB))throw new Error('B condition invalid');"
        "validateCentersWithinWalks(centerMap,derivedB)}"
    )
    output = output[:b_start] + b_branch + output[b_end:]

    c_start = output.find("else{", b_start)
    c_end = output.find("if(typeof annotation.explanation", c_start)
    if c_start < 0 or c_end < 0:
        raise ValueError("dispute template C branch not found")
    c_branch = (
        "else{"
        "if(!emptyB||annotation.c_scope===null)throw new Error('C condition invalid');"
        "const scope=pair(annotation.c_scope,'C');"
        "if(scope[0]<item.context_range[0]||scope[1]>item.context_range[1])throw new Error('C scope invalid');"
        "const derivedC=rangesFrom(scope,annotation.c_boundary_after_segment_indices,'C');"
        "if(!same(annotation.c_walk_ranges,derivedC))throw new Error('C walk ranges invalid');"
        "validateCentersWithinWalks(centerMap,derivedC);"
        "if(scope[0]>red[1]||scope[1]<red[0]||same(scope,red)||same(annotation.c_walk_ranges,mechanicalRanges(item)))throw new Error('C must overlap red and differ from mechanical');"
        "}"
    )
    output = output[:c_start] + c_branch + output[c_end:]

    for source, replacement in (
        (
            '<button id="addBBoundary">',
            '<button id="removeBBoundary">删除末个B切点</button><button id="clearBBoundaries">清空B切点</button><button id="addBBoundary">',
        ),
        (
            '<button id="addCBoundary">',
            '<button id="removeCBoundary">删除末个C切点</button><button id="clearCBoundaries">清空C切点</button><button id="addCBoundary">',
        ),
    ):
        if output.count(source) != 1:
            raise ValueError(f"dispute template UI fragment expected once: {source!r}")
        output = output.replace(source, replacement, 1)

    function_start = output.find("function changeCondition(){")
    function_end = output.find("function confirmCurrent(){", function_start)
    if function_start < 0 or function_end < 0:
        raise ValueError("dispute template branch editing functions not found")
    branch_functions = r'''function clearBranch(annotation,branch){if(branch==='B'){annotation.b_boundary_after_segment_indices=[];annotation.b_walk_ranges=[]}else{annotation.c_scope=null;annotation.c_boundary_after_segment_indices=[];annotation.c_walk_ranges=[]}}function recomputeBranch(annotation,branch){const scope=branch==='B'?annotation.red_range:annotation.c_scope,boundaries=branch==='B'?annotation.b_boundary_after_segment_indices:annotation.c_boundary_after_segment_indices;if(!scope){if(branch==='B')annotation.b_walk_ranges=[];else annotation.c_walk_ranges=[];return false}try{const walks=rangesFrom(scope,boundaries,branch);if(branch==='B')annotation.b_walk_ranges=walks;else annotation.c_walk_ranges=walks;return true}catch(error){if(branch==='B')annotation.b_walk_ranges=[];else annotation.c_walk_ranges=[];showError('当前未形成合法拆分：'+error.message+'；继续添加');return false}}function changeCondition(){const annotation=currentState(),next=$('condition').value;if(next==='A'||next==='D'){clearBranch(annotation,'B');clearBranch(annotation,'C')}else if(next==='B'){clearBranch(annotation,'C')}else{clearBranch(annotation,'B')}annotation.condition=next;touch(annotation);save();render()}function addBoundary(branch){const annotation=currentState(),input=parseIntText($(branch==='B'?'bBoundaryInput':'cBoundaryInput').value);if(input===null){showError('请输入整数切点');return}if(branch==='B'){if(input<annotation.red_range[0]||input>=annotation.red_range[1]){showError('B切点必须在red range内部');return}clearBranch(annotation,'C');annotation.condition='B';annotation.b_boundary_after_segment_indices=Array.from(new Set(annotation.b_boundary_after_segment_indices.concat([input]))).sort((a,b)=>a-b);recomputeBranch(annotation,'B')}else{const start=parseIntText($('cScopeStart').value),end=parseIntText($('cScopeEnd').value);if(start===null||end===null||start>end){showError('C scope无效');return}if(input<start||input>=end){showError('C切点必须在C scope内部');return}clearBranch(annotation,'B');annotation.condition='C';annotation.c_scope=[start,end];annotation.c_boundary_after_segment_indices=Array.from(new Set(annotation.c_boundary_after_segment_indices.concat([input]))).sort((a,b)=>a-b);recomputeBranch(annotation,'C')}touch(annotation);save();render()}function setCScope(){const annotation=currentState(),start=parseIntText($('cScopeStart').value),end=parseIntText($('cScopeEnd').value);if(start===null||end===null||start>end){showError('C scope无效');return}clearBranch(annotation,'B');annotation.condition='C';annotation.c_scope=[start,end];annotation.c_boundary_after_segment_indices=[];annotation.c_walk_ranges=[];recomputeBranch(annotation,'C');touch(annotation);save();render()}function removeLastBoundary(branch){const annotation=currentState(),boundaries=branch==='B'?annotation.b_boundary_after_segment_indices:annotation.c_boundary_after_segment_indices;if(!boundaries.length){showError('没有可删除的切点');return}boundaries.pop();recomputeBranch(annotation,branch);touch(annotation);save();render()}function clearBoundaries(branch){const annotation=currentState();if(branch==='B'){annotation.b_boundary_after_segment_indices=[];annotation.b_walk_ranges=[]}else{annotation.c_boundary_after_segment_indices=[];annotation.c_walk_ranges=[]}touch(annotation);save();render()}'''
    output = output[:function_start] + branch_functions + output[function_end:]

    document_marker = "function validateDocument("
    document_start = output.find(document_marker)
    document_end = output.find("function showError(", document_start)
    if document_start < 0 or document_end < 0:
        raise ValueError("dispute template validateDocument marker not found")
    document_function = r'''function validateDocument(object){if(!isRecord(object)||!exactKeys(object,['schema_version','source','case_immutable_manifest','case_immutable_manifest_sha256','progress','exported_at','cases'])||object.schema_version!==EXPORT_SCHEMA||typeof object.exported_at!=='string'||!same(object.source,data.source)||!same(object.case_immutable_manifest,data.case_immutable_manifest)||object.case_immutable_manifest_sha256!==FROZEN_MANIFEST_SHA||!Array.isArray(object.cases)||object.cases.length!==cases.length)throw new Error('导入dispute JSON顶层或冻结源无效');const seen=new Set();for(const [position,annotation] of object.cases.entries()){if(!isRecord(annotation)||seen.has(annotation.case_id)||!caseById.has(annotation.case_id)||annotation.case_id!==cases[position].case_id)throw new Error('导入case集合不完整或顺序错误');seen.add(annotation.case_id);validateConfirmedCase(annotation,caseById.get(annotation.case_id))}if(seen.size!==cases.length)throw new Error('导入case集合不完整');const progress=object.progress,done=object.cases.filter(reviewed).length;if(!isRecord(progress)||!exactKeys(progress,['total_cases','reviewed_cases','unreviewed_cases','complete'])||progress.total_cases!==cases.length||progress.reviewed_cases!==done||progress.unreviewed_cases!==cases.length-done||progress.complete!==(done===cases.length))throw new Error('导入progress无效');return object}'''
    output = output[:document_start] + document_function + output[document_end:]

    listener_source = "$('addBBoundary').addEventListener('click',()=>addBoundary('B'));$('addCBoundary').addEventListener('click',()=>addBoundary('C'));"
    listener_replacement = listener_source + "$('removeBBoundary').addEventListener('click',()=>removeLastBoundary('B'));$('clearBBoundaries').addEventListener('click',()=>clearBoundaries('B'));$('removeCBoundary').addEventListener('click',()=>removeLastBoundary('C'));$('clearCBoundaries').addEventListener('click',()=>clearBoundaries('C'));"
    if output.count(listener_source) != 1:
        raise ValueError("dispute boundary listeners expected once")
    output = output.replace(listener_source, listener_replacement, 1)

    simple_script = r'''<script id="role-data" type="application/json">__DISPUTE_V2_PAYLOAD__</script><script>
const data=JSON.parse(document.getElementById('role-data').textContent);const PAYLOAD_SCHEMA='__DISPUTE_V2_SCHEMA__';const EXPORT_SCHEMA='__DISPUTE_V2_EXPORT_SCHEMA__';const FROZEN_REPORT_SHA='__DISPUTE_V2_REPORT_SHA__';const FROZEN_MANIFEST_SHA='__DISPUTE_V2_MANIFEST_SHA__';const STORAGE_NAMESPACE='__DISPUTE_V2_STORAGE_NAMESPACE__';const DOWNLOAD_FILENAME='__DISPUTE_V2_DOWNLOAD_FILENAME__';const CASE_COUNT=__DISPUTE_V2_JS_CASE_COUNT__;const CONDITIONS=new Set(__DISPUTE_V2_CONDITIONS__);const ROLE_VALUES=new Set(__DISPUTE_V2_ROLE_VALUES__);const CENTER_ROLES=new Set(['center_member','center_extension']);const ANNOTATION_KEYS=__DISPUTE_V2_ANNOTATION_KEYS__;const cases=data.cases||[];const caseById=new Map(cases.map(item=>[item.case_id,item]));const storageKey=STORAGE_NAMESPACE+data.storage_fingerprint;let currentIndex=0;let zoomPx=28;let dragging=false;let dragX=0;let scrollStart=0;let selected=new Set();
function $(id){return document.getElementById(id)}function isRecord(value){return value!==null&&typeof value==='object'&&!Array.isArray(value)}function strictInteger(value){return typeof value==='number'&&Number.isSafeInteger(value)}function clone(value){return JSON.parse(JSON.stringify(value))}function same(a,b){if(a===b)return true;if(typeof a!==typeof b||a===null||b===null)return false;if(Array.isArray(a))return Array.isArray(b)&&a.length===b.length&&a.every((v,i)=>same(v,b[i]));if(isRecord(a)&&isRecord(b)){const ak=Object.keys(a).sort(),bk=Object.keys(b).sort();return same(ak,bk)&&ak.every(key=>same(a[key],b[key]))}return false}function exactKeys(object,keys){return isRecord(object)&&same(Object.keys(object).sort(),keys.slice().sort())}function pair(value,name){if(!Array.isArray(value)||value.length!==2||!strictInteger(value[0])||!strictInteger(value[1])||value[0]>value[1])throw new Error(name+' range invalid');return [value[0],value[1]]}function rangesFrom(scope,boundaries,name){const s=pair(scope,name+' scope');if(!Array.isArray(boundaries)||!same(boundaries,[...boundaries].sort((a,b)=>a-b).filter((v,i,a)=>i===0||v!==a[i-1]))||boundaries.some(v=>!strictInteger(v)||v<s[0]||v>=s[1]))throw new Error(name+' split points invalid');const out=[];let cursor=s[0];for(const cut of boundaries){out.push([cursor,cut]);cursor=cut+1}out.push([cursor,s[1]]);for(const walk of out){const n=walk[1]-walk[0]+1;if(n<3||n%2===0)throw new Error(name+' ranges must be continuous odd lengths >=3');}return out}function segmentMap(item){return new Map((item.segments||[]).map(row=>[row.global_idx,row]))}function mechanicalRanges(item){if(!Array.isArray(item.mechanical_walks)||item.mechanical_walks.length!==3)throw new Error('mechanical window must contain exactly 3 walks');const out=item.mechanical_walks.map(w=>pair(w.range,'mechanical walk'));if(out[0][0]!==item.main_range[0]||out[2][1]!==item.main_range[1]||out[0][1]+1!==out[1][0]||out[1][1]+1!==out[2][0])throw new Error('mechanical walks must be adjacent');return out}function centerEnvelope(center,item){const indices=[...center.member_global_indices,...center.extension_global_indices];if(indices.length<3||indices.length>8)throw new Error('A center must contain 3..8 member+extension segments');const rows=indices.map(index=>segmentMap(item).get(index));if(rows.some(row=>!row))throw new Error('A center segment is outside the disputed range');const lows=rows.map(row=>Number(row.low)),highs=rows.map(row=>Number(row.high));if([...lows,...highs].some(value=>!Number.isFinite(value)))throw new Error('A center low/high is unavailable');return [Math.min(...lows),Math.max(...highs)]}function validateAnnotation(annotation,item){if(!isRecord(annotation)||!exactKeys(annotation,ANNOTATION_KEYS))throw new Error('annotation keys do not match v2');if(annotation.case_id!==item.case_id||!same(annotation.disputed_range,item.disputed_red_range))throw new Error('disputed_range does not match the frozen red range');const disputed=pair(item.disputed_red_range,'disputed'),context=pair(item.context_range,'context');if(disputed[0]<context[0]||disputed[1]>context[1])throw new Error('disputed range must be inside context');const ids=Array.from({length:disputed[1]-disputed[0]+1},(_,offset)=>disputed[0]+offset),rows=annotation.segment_roles;if(!Array.isArray(rows)||!same(rows.map(row=>row.global_idx),ids))throw new Error('segment_roles must cover disputed_range in order');const roleMap=new Map();for(const row of rows){if(!isRecord(row)||!exactKeys(row,['global_idx','role','center_id'])||!strictInteger(row.global_idx)||!ids.includes(row.global_idx)||roleMap.has(row.global_idx)||!ROLE_VALUES.has(row.role))throw new Error('segment role is invalid');roleMap.set(row.global_idx,row)}const centers=annotation.manual_centers;if(!Array.isArray(centers))throw new Error('manual_centers must be a list');const centerMap=new Map(),assigned=new Set();for(const center of centers){if(!isRecord(center)||!exactKeys(center,['center_id','member_global_indices','extension_global_indices'])||!strictInteger(center.center_id)||centerMap.has(center.center_id))throw new Error('manual center is invalid');for(const field of ['member_global_indices','extension_global_indices']){const values=center[field];if(!Array.isArray(values)||!values.every(strictInteger)||!same(values,[...values].sort((a,b)=>a-b).filter((v,i,a)=>i===0||v!==a[i-1]))||values.some(value=>!ids.includes(value)))throw new Error('manual center members are invalid')}const member=new Set(center.member_global_indices),extension=new Set(center.extension_global_indices),all=new Set([...member,...extension]);if(member.size+extension.size!==all.size||[...all].some(value=>assigned.has(value)))throw new Error('manual center members overlap');all.forEach(value=>assigned.add(value));centerMap.set(center.center_id,center)}for(const row of rows){if(CENTER_ROLES.has(row.role)){if(!strictInteger(row.center_id)||!centerMap.has(row.center_id))throw new Error('center role must bind a manual center')}else if(row.center_id!==null)throw new Error('non-center role cannot bind a manual center')}for(const [centerId,center] of centerMap){const members=rows.filter(row=>row.role==='center_member'&&row.center_id===centerId).map(row=>row.global_idx).sort((a,b)=>a-b),extensions=rows.filter(row=>row.role==='center_extension'&&row.center_id===centerId).map(row=>row.global_idx).sort((a,b)=>a-b);if(!same(center.member_global_indices,members)||!same(center.extension_global_indices,extensions))throw new Error('manual center does not match segment_roles')}if(typeof annotation.confirmed!=='boolean')throw new Error('confirmed must be boolean');if(annotation.timestamp!==null&&typeof annotation.timestamp!=='string')throw new Error('timestamp must be null or string');const decision=annotation.decision;if(!CONDITIONS.has(decision))throw new Error('decision must be A/B/C/D');const splitPoints=annotation.split_after_segment_indices,splitRanges=annotation.derived_split_ranges;if(!Array.isArray(splitPoints)||!splitPoints.every(strictInteger)||!same(splitPoints,[...splitPoints].sort((a,b)=>a-b).filter((v,i,a)=>i===0||v!==a[i-1]))||splitPoints.some(value=>value<disputed[0]||value>=disputed[1])||!Array.isArray(splitRanges))throw new Error('split fields are invalid');let expectedSplit=[];if(splitPoints.length){try{expectedSplit=rangesFrom(disputed,splitPoints,'B')}catch(error){if(annotation.confirmed||splitRanges.length)throw error}if(splitRanges.length&&!same(splitRanges,expectedSplit))throw new Error('derived_split_ranges do not match split points')}else if(splitRanges.length)throw new Error('derived_split_ranges requires split points');const corrected=annotation.corrected_range;if(corrected!==null){pair(corrected,'corrected');if(corrected[0]<context[0]||corrected[1]>context[1]||corrected[1]<disputed[0]||corrected[0]>disputed[1]||same(corrected,disputed))throw new Error('corrected_range must be inside context, overlap, and differ from disputed_range')}const confirmed=annotation.confirmed;if(decision==='A'){if(splitPoints.length||splitRanges.length||corrected!==null)throw new Error('A cannot contain B/C fields');if(confirmed){if(rows.some(row=>row.role==='unmarked'))throw new Error('A confirmation requires every disputed segment to be marked');if(!centerMap.size)throw new Error('A confirmation requires at least one manual center');const envelopes=[...centerMap.values()].map(center=>centerEnvelope(center,item));for(let i=0;i<envelopes.length;i++)for(let j=i+1;j<envelopes.length;j++)if(Math.max(envelopes[i][0],envelopes[j][0])<=Math.min(envelopes[i][1],envelopes[j][1]))throw new Error('A manual center DD/GG ranges overlap')}}else if(decision==='B'){if(corrected!==null||centers.length||rows.some(row=>row.role!=='unmarked'))throw new Error('B permits only split fields and unmarked roles');if(confirmed&&(!splitPoints.length||!splitRanges.length))throw new Error('B confirmation requires at least one valid split')}else if(decision==='C'){if(splitPoints.length||splitRanges.length||centers.length||rows.some(row=>row.role!=='unmarked'))throw new Error('C permits only corrected_range and unmarked roles');if(confirmed){if(corrected===null)throw new Error('C confirmation requires corrected_range');const length=corrected[1]-corrected[0]+1;if(length<3||length%2===0)throw new Error('C corrected_range must be odd and >=3')}}else if(splitPoints.length||splitRanges.length||corrected!==null||centers.length||rows.some(row=>row.role!=='unmarked'))throw new Error('D cannot contain A/B/C fields');if(typeof annotation.explanation!=='string'||annotation.explanation.length>4000)throw new Error('explanation is invalid')}function validateConfirmedCase(annotation,item){validateAnnotation(annotation,item)}function validatePayload(){if(data.schema_version!==PAYLOAD_SCHEMA||data.export_schema_version!==EXPORT_SCHEMA||!same(data.domain,[1,5020])||data.source.rephase_report_sha256!==FROZEN_REPORT_SHA||data.case_immutable_manifest_sha256!==FROZEN_MANIFEST_SHA||!Array.isArray(data.cases)||data.cases.length!==CASE_COUNT)throw new Error('frozen dispute payload is invalid');const ids=new Set();for(const item of data.cases){if(!isRecord(item)||ids.has(item.case_id)||!same(item.red_range,item.disputed_red_range)||!Array.isArray(item.blocked_walks)||item.blocked_walks.length!==1||!same(item.blocked_walks[0].range,item.disputed_red_range)||!item.mechanical_window||item.mechanical_window.read_only!==true)throw new Error('dispute case mechanical facts are invalid');ids.add(item.case_id);mechanicalRanges(item);validateConfirmedCase(item.default_annotation,item)}if(ids.size!==CASE_COUNT)throw new Error('dispute case count is invalid')}let states=new Map(cases.map(item=>[item.case_id,clone(item.default_annotation)]));function currentCase(){return cases[currentIndex]||null}function currentState(){const item=currentCase();return item?states.get(item.case_id):null}function reviewed(annotation){if(!annotation||annotation.confirmed!==true)return false;const item=caseById.get(annotation.case_id);if(!item)return false;try{validateConfirmedCase(annotation,item);return true}catch(error){return false}}function makeDocument(){const output=cases.map(item=>clone(states.get(item.case_id)));const done=output.filter(reviewed).length;return {schema_version:EXPORT_SCHEMA,source:clone(data.source),case_immutable_manifest:clone(data.case_immutable_manifest),case_immutable_manifest_sha256:data.case_immutable_manifest_sha256,progress:{total_cases:output.length,reviewed_cases:done,unreviewed_cases:output.length-done,complete:done===output.length},exported_at:new Date().toISOString(),cases:output}}function validateDocument(object){if(!isRecord(object)||!exactKeys(object,['schema_version','source','case_immutable_manifest','case_immutable_manifest_sha256','progress','exported_at','cases'])||object.schema_version!==EXPORT_SCHEMA||typeof object.exported_at!=='string'||!same(object.source,data.source)||!same(object.case_immutable_manifest,data.case_immutable_manifest)||object.case_immutable_manifest_sha256!==FROZEN_MANIFEST_SHA||!Array.isArray(object.cases)||object.cases.length!==cases.length)throw new Error('import document top-level or frozen source is invalid');const seen=new Set();for(const [position,annotation] of object.cases.entries()){if(!isRecord(annotation)||seen.has(annotation.case_id)||!caseById.has(annotation.case_id)||annotation.case_id!==cases[position].case_id)throw new Error('import case order or set is invalid');seen.add(annotation.case_id);validateConfirmedCase(annotation,caseById.get(annotation.case_id))}if(seen.size!==cases.length)throw new Error('import case set is incomplete');const progress=object.progress,done=object.cases.filter(reviewed).length;if(!isRecord(progress)||!exactKeys(progress,['total_cases','reviewed_cases','unreviewed_cases','complete'])||progress.total_cases!==cases.length||progress.reviewed_cases!==done||progress.unreviewed_cases!==cases.length-done||progress.complete!==(done===cases.length))throw new Error('import progress is invalid');return object}function showError(message){$('annotationStatus').textContent=message;$('saved').textContent='结果已拒绝';$('annotationStatus').className='hint status-bad'}function touch(annotation){annotation.confirmed=false;annotation.timestamp=new Date().toISOString()}function blankRoles(annotation){for(const row of annotation.segment_roles){row.role='unmarked';row.center_id=null}annotation.manual_centers=[]}function clearDecisionFields(annotation,next){if(next!=='A')blankRoles(annotation);if(next!=='B'){annotation.split_after_segment_indices=[];annotation.derived_split_ranges=[]}if(next!=='C')annotation.corrected_range=null}function roleOf(annotation,index){return annotation.segment_roles.find(row=>row.global_idx===index)||{role:'unmarked',center_id:null}}function roleColor(role){return ({center_member:'#68e8f9',center_extension:'#34d399',connector:'#f59e0b',leave:'#c084fc',other:'#8aa5bb',uncertain:'#fb7185',unmarked:'#526b7e'})[role]||'#8aa5bb'}function syncCenters(annotation){for(const center of annotation.manual_centers){center.member_global_indices=annotation.segment_roles.filter(row=>row.role==='center_member'&&row.center_id===center.center_id).map(row=>row.global_idx).sort((a,b)=>a-b);center.extension_global_indices=annotation.segment_roles.filter(row=>row.role==='center_extension'&&row.center_id===center.center_id).map(row=>row.global_idx).sort((a,b)=>a-b)}}function draw(){const item=currentCase(),annotation=currentState();if(!item||!annotation)return;const viewport=$('viewport'),svg=$('chart'),rows=item.segments||[],start=item.context_range[0],end=item.context_range[1],x0=60,width=Math.max(viewport.clientWidth-12,Math.round((end-start+1)*zoomPx+140)),height=Math.max(400,viewport.clientHeight||520),values=rows.flatMap(row=>[row.p1,row.p2,row.low,row.high]).filter(value=>typeof value==='number'&&Number.isFinite(value));let lo=Math.min(...values),hi=Math.max(...values);if(!Number.isFinite(lo)||!Number.isFinite(hi)){lo=0;hi=1}const pad=(hi-lo)*.08||1;lo-=pad;hi+=pad;const top=34,bottom=74,x=index=>x0+(index-start)*zoomPx,y=price=>top+(hi-price)/(hi-lo)*(height-top-bottom);svg.setAttribute('width',width);svg.setAttribute('height',height);svg.style.width=width+'px';svg.style.height=height+'px';svg.replaceChildren();const red=item.disputed_red_range;svg.append(svgEl('rect',{x:x(red[0]),y:top,width:Math.max(1,x(red[1]+1)-x(red[0])),height:height-top-bottom,fill:'#ef4444',opacity:.16}));for(const row of rows){const role=roleOf(annotation,row.global_idx),line=svgEl('line',{x1:x(row.global_idx),y1:y(row.p1),x2:x(row.global_idx+1),y2:y(row.p2),stroke:roleColor(role.role),'stroke-width':selected.has(row.global_idx)?6:role.role==='unmarked'?2.2:4,opacity:row.global_idx>=red[0]&&row.global_idx<=red[1]?1:.55});line.dataset.segIndex=String(row.global_idx);line.addEventListener('click',event=>{if(row.global_idx<red[0]||row.global_idx>red[1]){showError('只允许选择红色争议范围内的seg');return}if(event.shiftKey){if(selected.has(row.global_idx))selected.delete(row.global_idx);else selected.add(row.global_idx)}else selected=new Set([row.global_idx]);updateSelection();draw()});svg.append(line)}for(const walk of item.mechanical_walks){const bx=x(walk.range[1]+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#60a5fa','stroke-width':1.2,'stroke-dasharray':'4 4'}))}for(const cut of annotation.split_after_segment_indices){const bx=x(cut+1);svg.append(svgEl('line',{x1:bx,y1:top,x2:bx,y2:height-bottom,stroke:'#67e8a4','stroke-width':2,'stroke-dasharray':'7 3'}))}if(annotation.corrected_range){const corrected=annotation.corrected_range;svg.append(svgEl('rect',{x:x(corrected[0]),y:top,width:Math.max(1,x(corrected[1]+1)-x(corrected[0])),height:height-top-bottom,fill:'#f472b6',opacity:.12}))}const labels=document.createElementNS('http://www.w3.org/2000/svg','g');if($('segIds').checked)for(const row of rows)labels.append(svgEl('text',{x:x(row.global_idx+.5),y:height-20,fill:'#e5f1fb','font-size':zoomPx>=20?11:9,'text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},row.global_idx));if($('prices').checked&&rows.length){labels.append(svgEl('text',{x:x(rows[0].global_idx),y:y(rows[0].p1)-8,fill:'#ffe0a3','font-size':10,'text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(rows[0].p1).toFixed(2)));for(const row of rows)labels.append(svgEl('text',{x:x(row.global_idx+1),y:y(row.p2)+(row.p2>=row.p1?-8:16),fill:row.p2>=row.p1?'#baf8d3':'#ffc7cf','font-size':10,'text-anchor':'middle','paint-order':'stroke','stroke':'#06131f','stroke-width':3},Number(row.p2).toFixed(2)))}svg.append(labels)}function svgEl(name,attrs,text){const node=document.createElementNS('http://www.w3.org/2000/svg',name);for(const [key,value] of Object.entries(attrs||{}))node.setAttribute(key,String(value));if(text!==undefined)node.textContent=String(text);return node}function updateSelection(){const values=Array.from(selected).sort((a,b)=>a-b);$('selectionInfo').textContent=values.length?'已选择红区seg：'+values.join(', '):'尚未选择红区seg；点击线段，Shift+点击多选'}function renderCenters(){const annotation=currentState(),item=currentCase(),select=$('centerSelect');select.replaceChildren();const empty=document.createElement('option');empty.value='';empty.textContent='请选择center';select.append(empty);for(const center of annotation.manual_centers){const option=document.createElement('option');option.value=String(center.center_id);option.textContent='C'+center.center_id+'（成员 '+center.member_global_indices.length+' / 延伸 '+center.extension_global_indices.length+'）';select.append(option)}const list=$('centerList');list.replaceChildren();for(const center of annotation.manual_centers){const tag=document.createElement('span');tag.className='tag';let envelope='';try{const box=centerEnvelope(center,item);envelope=' DD/GG ['+box[0]+', '+box[1]+']'}catch(error){}tag.textContent='C'+center.center_id+' member['+center.member_global_indices.join(',')+'] extension['+center.extension_global_indices.join(',')+']'+envelope;list.append(tag)}}function renderBranches(){const annotation=currentState();$('condition').value=annotation.decision;$('bWalkRanges').textContent=annotation.derived_split_ranges.length?'B 派生 ranges：'+annotation.derived_split_ranges.map(v=>v[0]+'–'+v[1]).join('，'):'B 尚未形成合法拆分；可继续添加切点';$('cCorrectedStart').value=annotation.corrected_range?annotation.corrected_range[0]:'';$('cCorrectedEnd').value=annotation.corrected_range?annotation.corrected_range[1]:'';const b=$('bBoundaryList');b.replaceChildren();for(const cut of annotation.split_after_segment_indices){const tag=document.createElement('span');tag.className='tag';tag.textContent='after '+cut;b.append(tag)}updateConditionHint()}function updateConditionHint(){const decision=currentState().decision;const text={A:'A：红区本身是一个完整合法L0；确认需全标、至少一个center、每center含3..8个member+extension且DD/GG互不重叠。',B:'B：红区内部需要重新拆分；只记录切点，派生走势必须连续、奇数且不少于3段。',C:'C：红区边界需要修正；只填一个context内、与红区交叠且不同的奇数范围。',D:'D：暂不确定，可只写说明。'}[decision]||'';$('conditionHint').textContent=text}function setDecisionUi(){const decision=currentState().decision;document.querySelector('.rolebar').style.display=decision==='A'?'flex':'none';$('bPanel').style.display=decision==='B'?'block':'none';$('cPanel').style.display=decision==='C'?'block':'none'}function updateSummary(){const item=currentCase(),box=$('summary');box.replaceChildren();addLine(box,'整图',item.context_range[0]+'–'+item.context_range[1]+'（包含3个相邻候选走势，只读）');addLine(box,'本例红区',item.disputed_red_range[0]+'–'+item.disputed_red_range[1]);addLine(box,'机械三走势',item.mechanical_walks.map(w=>w.range[1]-w.range[0]+1).join(' / '));addLine(box,'原冲突',item.conflict.first_rejection_gate+' · '+(item.conflict.violations||[]).join(', '));addLine(box,'重叠案例',(item.overlapping_case_ids||[]).join(', ')||'无')}function addLine(parent,label,value){const line=document.createElement('div'),b=document.createElement('b'),span=document.createElement('span');b.textContent=label+'：';span.textContent=String(value);line.append(b,span);parent.append(line)}function render(){const item=currentCase(),annotation=currentState();if(!item)return;$('casebar').textContent='第 '+(currentIndex+1)+'/'+cases.length+' 例 · '+item.case_id+' · 整图 '+item.main_range[0]+'–'+item.main_range[1]+' · red '+item.disputed_red_range[0]+'–'+item.disputed_red_range[1];setDecisionUi();draw();renderCenters();renderBranches();updateSelection();updateSummary();const done=Array.from(states.values()).filter(reviewed).length;$('progress').textContent='已完成 '+done+'/'+cases.length;$('annotationStatus').textContent=reviewed(annotation)?'本例已确认并计入进度':annotation.confirmed?'已确认但当前条件/字段未通过':'请选择A/B/C/D并完成对应字段';$('annotationStatus').className='hint '+(reviewed(annotation)?'status-ok':'');$('confirmationStatus').textContent=annotation.confirmed?'当前已确认；编辑会自动取消确认':'当前未确认'}function parseIntText(value){return /^-?\d+$/.test(value.trim())?Number.parseInt(value.trim(),10):null}function applyRole(role){const annotation=currentState();if(annotation.decision!=='A'){showError('只有A允许标注角色与center');return}if(!selected.size){showError('请先选择红区seg');return}let centerId=null;if(CENTER_ROLES.has(role)){centerId=parseIntText($('centerSelect').value);if(centerId===null||!annotation.manual_centers.some(center=>center.center_id===centerId)){showError('center角色必须先选择center');return}}for(const row of annotation.segment_roles)if(selected.has(row.global_idx)){row.role=role;row.center_id=centerId}syncCenters(annotation);touch(annotation);save();render()}function changeDecision(){const annotation=currentState(),next=$('condition').value;clearDecisionFields(annotation,next);annotation.decision=next;touch(annotation);save();render()}function recomputeB(annotation){try{annotation.derived_split_ranges=rangesFrom(annotation.disputed_range,annotation.split_after_segment_indices,'B');return true}catch(error){annotation.derived_split_ranges=[];showError('继续添加/当前未形成合法拆分：'+error.message);return false}}function addSplit(){const annotation=currentState(),input=parseIntText($('bBoundaryInput').value);if(input===null){showError('请输入整数切点');return}if(input<annotation.disputed_range[0]||input>=annotation.disputed_range[1]){showError('B切点必须在红区内部');return}clearDecisionFields(annotation,'B');annotation.decision='B';annotation.split_after_segment_indices=Array.from(new Set(annotation.split_after_segment_indices.concat([input]))).sort((a,b)=>a-b);recomputeB(annotation);touch(annotation);save();render()}function removeLastSplit(){const annotation=currentState();if(!annotation.split_after_segment_indices.length){showError('没有可删除的切点');return}annotation.split_after_segment_indices.pop();recomputeB(annotation);touch(annotation);save();render()}function clearSplits(){const annotation=currentState();annotation.split_after_segment_indices=[];annotation.derived_split_ranges=[];touch(annotation);save();render()}function setCorrectedRange(){const annotation=currentState(),start=parseIntText($('cCorrectedStart').value),end=parseIntText($('cCorrectedEnd').value);if(start===null||end===null||start>end){showError('请输入有效的corrected_range');return}clearDecisionFields(annotation,'C');annotation.decision='C';annotation.corrected_range=[start,end];touch(annotation);save();render()}function confirmCurrent(){const annotation=currentState();if(annotation.confirmed){annotation.confirmed=false;annotation.timestamp=new Date().toISOString();save();render();return}try{const candidate=clone(annotation);candidate.confirmed=true;validateConfirmedCase(candidate,currentCase())}catch(error){showError('确认失败：'+String(error&&error.message||error));return}annotation.confirmed=true;annotation.timestamp=new Date().toISOString();save();render()}function move(delta){currentIndex=(currentIndex+delta+cases.length)%cases.length;selected=new Set();render()}function fit(){const item=currentCase(),usable=Math.max(120,$('viewport').clientWidth-90);zoomPx=Math.max(8,Math.min(90,usable/Math.max(1,item.context_range[1]-item.context_range[0]+1)));$('zoom').value=Math.round(zoomPx);$('viewport').scrollLeft=0;draw()}function save(){try{const doc=makeDocument();validateDocument(doc);localStorage.setItem(storageKey,JSON.stringify(doc));$('saved').textContent='已保存 '+new Date().toLocaleTimeString();return true}catch(error){showError('保存失败：'+String(error&&error.message||error));return false}}function load(){try{const raw=localStorage.getItem(storageKey);if(raw){const doc=JSON.parse(raw);validateDocument(doc);states=new Map(doc.cases.map(annotation=>[annotation.case_id,clone(annotation)]))}}catch(error){showError('本地标注已拒绝：'+String(error&&error.message||error))}}function exportDispute(){try{const doc=makeDocument();validateDocument(doc);const blob=new Blob([JSON.stringify(doc,null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=DOWNLOAD_FILENAME;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch(error){showError('导出失败：'+String(error&&error.message||error))}}async function importDispute(file){try{const doc=JSON.parse(await file.text());validateDocument(doc);states=new Map(doc.cases.map(annotation=>[annotation.case_id,clone(annotation)]));localStorage.setItem(storageKey,JSON.stringify(doc));render()}catch(error){showError('导入失败：'+String(error&&error.message||error))}}validatePayload();load();$('prevCase').addEventListener('click',()=>move(-1));$('nextCase').addEventListener('click',()=>move(1));$('condition').addEventListener('change',changeDecision);document.querySelectorAll('[data-role]').forEach(button=>button.addEventListener('click',()=>applyRole(button.dataset.role)));$('addCenter').addEventListener('click',()=>{const annotation=currentState();if(annotation.decision!=='A'){showError('只有A允许center');return}const next=annotation.manual_centers.length?Math.max(...annotation.manual_centers.map(center=>center.center_id))+1:0;annotation.manual_centers.push({center_id:next,member_global_indices:[],extension_global_indices:[]});touch(annotation);save();render();$('centerSelect').value=String(next)});$('deleteCenter').addEventListener('click',()=>{const annotation=currentState(),id=parseIntText($('centerSelect').value);if(id===null){showError('请选择center');return}annotation.manual_centers=annotation.manual_centers.filter(center=>center.center_id!==id);for(const row of annotation.segment_roles)if(row.center_id===id){row.role='unmarked';row.center_id=null}touch(annotation);save();render()});$('addBBoundary').addEventListener('click',addSplit);$('removeBBoundary').addEventListener('click',removeLastSplit);$('clearBBoundaries').addEventListener('click',clearSplits);$('setCorrectedRange').addEventListener('click',setCorrectedRange);$('prices').addEventListener('change',draw);$('segIds').addEventListener('change',draw);$('zoom').addEventListener('input',event=>{zoomPx=event.target.valueAsNumber;draw()});$('zoomIn').addEventListener('click',()=>{zoomPx=Math.min(90,zoomPx+3);$('zoom').value=Math.round(zoomPx);draw()});$('zoomOut').addEventListener('click',()=>{zoomPx=Math.max(8,zoomPx-3);$('zoom').value=Math.round(zoomPx);draw()});$('fit').addEventListener('click',fit);$('confirmCase').addEventListener('click',confirmCurrent);$('exportDispute').addEventListener('click',exportDispute);$('importDispute').addEventListener('change',event=>{const file=event.target.files&&event.target.files[0];if(file)importDispute(file);event.target.value=''});$('jumpCase').addEventListener('click',()=>{const query=$('caseJump').value.trim(),target=cases.find(item=>item.case_id===query||String(item.main_range[0])+'-'+String(item.main_range[1])===query);if(target){currentIndex=cases.findIndex(item=>item.case_id===target.case_id);selected=new Set();render()}else showError('未找到case')});const viewport=$('viewport');viewport.addEventListener('mousedown',event=>{if(event.target&&event.target.dataset&&event.target.dataset.segIndex!==undefined)return;dragging=true;dragX=event.clientX;scrollStart=viewport.scrollLeft;viewport.classList.add('dragging')});window.addEventListener('mousemove',event=>{if(!dragging)return;viewport.scrollLeft=scrollStart-(event.clientX-dragX)});window.addEventListener('mouseup',()=>{dragging=false;viewport.classList.remove('dragging')});viewport.addEventListener('wheel',event=>{if(event.shiftKey){viewport.scrollLeft+=event.deltaY;event.preventDefault();return}event.preventDefault();const old=zoomPx,mouse=event.clientX-viewport.getBoundingClientRect().left,anchor=(viewport.scrollLeft+mouse)/old;zoomPx=Math.max(8,Math.min(90,zoomPx*(event.deltaY<0?1.14:.88)));$('zoom').value=Math.round(zoomPx);draw();viewport.scrollLeft=anchor*zoomPx-mouse});window.addEventListener('resize',draw);render();
</script>'''
    simple_script = _v2_replace_once(
        simple_script,
        "const item=currentCase(),annotation=currentState();if(!item)return;",
        "const item=currentCase(),annotation=currentState();if(!item)return;$('explanation').value=annotation.explanation||'';",
    )
    simple_script = _v2_replace_once(
        simple_script,
        "$('setCorrectedRange').addEventListener('click',setCorrectedRange);",
        "$('setCorrectedRange').addEventListener('click',setCorrectedRange);$('explanation').addEventListener('input',()=>{const annotation=currentState();annotation.explanation=$('explanation').value.slice(0,4000);touch(annotation);save()});",
    )
    script_start = output.find('<script id="role-data" type="application/json">')
    script_end = output.find('</script></body></html>', script_start)
    if script_start < 0 or script_end < 0:
        raise ValueError("dispute template script block not found")
    output = output[:script_start] + simple_script + output[script_end + len('</script>'):]

    viewport_end = output.find('</div><div class="hint">', output.find('<div id="viewport">'))
    if viewport_end < 0:
        raise ValueError("dispute template viewport hint not found")
    first_hint_start = viewport_end + len('</div>')
    first_hint_end = output.find('</div>', first_hint_start)
    if first_hint_end < 0:
        raise ValueError("dispute template first hint not found")
    output = output[:first_hint_start] + '<div class="hint">整图显示3个相邻候选走势，不是一个走势；本例只判断红区。蓝色虚线是三走势只读边界，红色半透明区是唯一 disputed range。</div>' + output[first_hint_end + len('</div>'):]
    second_hint_start = output.find('<div class="hint">', first_hint_start + 1)
    second_hint_end = output.find('</div>', second_hint_start)
    if second_hint_start < 0 or second_hint_end < 0:
        raise ValueError("dispute template second hint not found")
    output = output[:second_hint_start] + '<div class="hint">A：红区本身完整合法；B：红区内部重新拆分；C：只填写一个修正范围；D：暂不确定。其他两走势始终只读。</div>' + output[second_hint_end + len('</div>'):]

    for value, label in (
        ("A", "红区本身是一个完整合法L0"),
        ("B", "红区内部需要重新拆分"),
        ("C", "红区边界需要修正"),
        ("D", "暂不确定"),
    ):
        option_start = output.find(f'<option value="{value}">')
        option_end = output.find('</option>', option_start)
        if option_start < 0 or option_end < 0:
            raise ValueError(f"dispute condition option {value} not found")
        output = output[:option_start] + f'<option value="{value}">{value} · {label}' + output[option_end:]

    rolebar_source = '<div class="rolebar">'
    if output.count(rolebar_source) != 1:
        raise ValueError("dispute rolebar expected once")
    output = output.replace(rolebar_source, '<div id="roleEditor" class="rolebar">', 1)
    b_panel_source = '<section class="bottom"><div class="panel">'
    if output.count(b_panel_source) != 1:
        raise ValueError("dispute B panel expected once")
    output = output.replace(b_panel_source, '<section class="bottom"><div id="bPanel" class="panel">', 1)
    c_start = output.find('<div class="branchbar"><b>C')
    c_end = output.find('</div><div class="panel"><div id="summary"', c_start)
    if c_start < 0 or c_end < 0:
        raise ValueError("dispute C panel not found")
    c_panel = '<div id="cPanel" class="branchbar"><b>C 修正范围</b><label>起 <input id="cCorrectedStart" inputmode="numeric"></label><label>止 <input id="cCorrectedEnd" inputmode="numeric"></label><button id="setCorrectedRange">设置 corrected_range</button></div>'
    # The source template groups B/C controls in one panel.  Split them into
    # sibling panels so the decision-specific UI can hide B without hiding C.
    output = output[:c_start] + '</div>' + c_panel + output[c_end + len('</div>'):]
    if output.count('id="condition"') != 1:
        raise ValueError("dispute decision control expected once")
    output = output.replace('id="condition"', 'id="decision"', 1)
    condition_marker = "$('condition')"
    if output.count(condition_marker) != 3:
        raise ValueError("dispute decision script references expected three times")
    output = output.replace(condition_marker, "$('decision')")
    return output


DISPUTE_HTML_TEMPLATE = _v2_prepare_dispute_template(DISPUTE_HTML_TEMPLATE)


def render_role_annotation_html(payload: Mapping[str, Any]) -> str:
    _v2_validate_payload(payload)
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    source = payload["source"]
    replacements = {
        "__DISPUTE_TITLE__": "XAUUSD L0 红色争议走势裁决（6例）",
        "__DISPUTE_HEADING__": "XAUUSD L0 红色争议走势裁决（6例）",
        "__DISPUTE_CASE_COUNT__": str(len(EXPECTED_CANDIDATE_IDS)),
        "__DISPUTE_V2_PAYLOAD__": encoded,
        "__DISPUTE_V2_SCHEMA__": SCHEMA_VERSION,
        "__DISPUTE_V2_EXPORT_SCHEMA__": EXPORT_SCHEMA,
        "__DISPUTE_V2_REPORT_SHA__": str(source.get("rephase_report_sha256") or ""),
        "__DISPUTE_V2_MANIFEST_SHA__": str(payload.get("case_immutable_manifest_sha256") or ""),
        "__DISPUTE_V2_STORAGE_NAMESPACE__": DISPUTE_STORAGE_NAMESPACE,
        "__DISPUTE_V2_DOWNLOAD_FILENAME__": DISPUTE_DOWNLOAD_FILENAME,
        "__DISPUTE_V2_JS_CASE_COUNT__": str(len(EXPECTED_CANDIDATE_IDS)),
        "__DISPUTE_V2_CONDITIONS__": json.dumps(list(DISPUTE_CONDITIONS), ensure_ascii=False, separators=(",", ":")),
        "__DISPUTE_V2_ROLE_VALUES__": json.dumps(sorted(_DISPUTE_ROLE_VALUES), ensure_ascii=False, separators=(",", ":")),
        "__DISPUTE_V2_ANNOTATION_KEYS__": json.dumps(list(_DISPUTE_ANNOTATION_KEYS), ensure_ascii=False, separators=(",", ":")),
    }
    html = DISPUTE_HTML_TEMPLATE
    for target, replacement in replacements.items():
        html = _v2_replace_once(html, target, replacement)
    if "__DISPUTE_" in html:
        raise ValueError("dispute HTML存在未绑定placeholder")
    return html


def make_role_annotation_document(
    payload: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    return _v2_make_document(payload, rows)


def validate_role_annotation_document(
    document: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    return _v2_validate_document(document, payload)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-json", type=Path, default=INPUT_PATH)
    parser.add_argument("--rephase-report", type=Path, default=REPHASE_REPORT_PATH)
    parser.add_argument("--manual", type=Path, default=MANUAL_SEED_PATH)
    parser.add_argument("--html-out", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args(argv)
    payload = _build_payload(
        input_path=args.input_json,
        rephase_report_path=args.rephase_report,
        manual_path=args.manual,
    )
    args.html_out.parent.mkdir(parents=True, exist_ok=True)
    args.html_out.write_text(render_role_annotation_html(payload), encoding="utf-8")
    print(
        f"output={args.html_out} schema={payload['schema_version']} cases={len(payload['cases'])} "
        f"manifest={payload['case_immutable_manifest_sha256']} bytes={args.html_out.stat().st_size}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
